# Despliegue y persistencia

Siga la [instalación del README](../README.md#instalación-con-docker-compose). [`compose.yaml`](../compose.yaml) orquesta el frontend y tres nodos de cómputo. Los cuatro servicios usan la red interna `chaco`; solo el frontend se conecta además a `ingress` y publica un puerto. Nginx sirve el frontend compilado en `127.0.0.1:8080` por defecto y reenvía `/api` a FastAPI en `master:8000`. El visor local no implementa autenticación de usuarios.

## Arranque y salud

```bash
./scripts/cluster.sh
# Comando oficial de Compose para imágenes instaladas:
docker compose up -d --no-build --wait
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
curl -fsS http://127.0.0.1:8080/api/simulations/nodes
```

Son dos alternativas de arranque. El script resuelve la raíz, comprueba Docker, Compose y las imágenes locales, espera salud hasta 90 s, muestra el estado y consulta el puerto publicado. Master comprueba API, terreno, ejecutables locales y permisos de escritura; cada Worker comprueba la clave pública autorizada, el binario y que SSH responde; el frontend comprueba `/api/health` a través de Nginx. Confirme `terrain_ready: true` y que los tres nodos aparezcan `ready`: estas comprobaciones no sustituyen un caso MPI. Para detener, espere a que terminen los trabajos y use `docker compose stop`.

Se comprobó el comando oficial, el script con el clúster activo y el arranque con el script después de detener los cuatro servicios, sin reconstrucción ni eliminación. Los cuatro quedaron saludables; se verificaron HTTP 200 en la raíz, la API y los tres nodos. Los metadatos de las tres corridas presentes coincidieron con [`historicos.sha256`](../validation/deploy_final/historicos.sha256).

## Nodos y transporte

`master`, `worker1` y `worker2` usan la misma imagen, el mismo binario y OpenMPI 4. Los Workers ejecutan SSH en el puerto interno `2222`, sin puerto publicado. Master genera su clave cliente al arrancar, y cada Worker genera su clave de host. Los volúmenes de claves privadas son independientes; se comparten las claves públicas necesarias para autenticar y verificar hosts. No copie claves privadas al repositorio ni a la imagen.

`CHACOFLOOD_MPI_HOSTS` fija el orden y los slots, con el nombre real de Master primero. El valor por defecto es `master:1 worker1:1 worker2:1`; `launch_flags` convierte esa asignación en argumentos de `mpirun`. El lanzador comprueba binarios, ruta, OpenMPI, afinidad, cuota y CPU disponibles. `CHACO_SHARED_CPUS` configura el presupuesto compartido en Compose. Las CPU y la memoria pertenecen a una sola VM y no se reservan en exclusiva por contenedor.

Solo Master monta el DEM, los contratos y el catálogo. Rank 0 reparte matrices por filas, calcula su bloque y recoge las salidas. Véanse [los canales de comunicación](procesamiento-paralelo.md#canales-de-comunicación).

## Montajes

| Variable de Compose | Predeterminado | Contenido |
| --- | --- | --- |
| `CHACO_DATA_DIR` | `./data` | Metadatos y rásteres, en solo lectura. |
| `CHACO_CONFIG_DIR` | `./config` | Configuración. Monte un directorio escribible con los JSON, no solo un archivo. |
| `CHACO_RESULTS_DIR` | `./results/simulations` | Entradas de cada corrida, temporales, salidas y catálogo. |

Los directorios deben existir antes de arrancar y `CHACO_UID` y `CHACO_GID` deben coincidir con los permisos de escritura. Para ensayar sin tocar el catálogo, use otro puerto, `docker compose -p chacoflood-prueba`, rutas de resultados independientes y una copia de los JSON de configuración. Red y volúmenes SSH se aíslan por nombre de proyecto; los montajes enlazados se aíslan por ruta. `docker compose down` y la reconstrucción conservan los montajes y los volúmenes de claves. No use `down -v` si necesita conservar esas claves.

Consulte [`.env.example`](../.env.example) para los valores de puerto, interfaz (`CHACO_HTTP_BIND`, `CHACO_HTTP_PORT`), destino interno del proxy (`CHACO_API_UPSTREAM`) y rutas. El backend recibe `CHACOFLOOD_DEPLOYMENT=compose` y rutas internas a datos, configuración y resultados. Solo Master monta estos directorios.

La cuota lógica se comprueba junto con el espacio físico libre, menos la reserva. Las variantes pueden compartir inodos para entradas inmutables; eso reduce espacio físico, no necesariamente la cuota lógica. El panel **Gestionar resultados** permite ajustar la cuota local y revisar eliminaciones. No purga archivos no reconocidos. Archive o copie resultados fuera del catálogo solo con las corridas detenidas.

El [arranque nativo](../README.md#ejecución-nativa) admite `CHACOFLOOD_PYTHON`, `CHACOFLOOD_DATA`, `CHACOFLOOD_RESULTS`, `CHACOFLOOD_ENGINE` y `CHACOFLOOD_SIM_CONFIG`. En ese modo FastAPI expone `/docs` en su propio puerto. Use un solo proceso FastAPI por catálogo.

## Hosts independientes: preparación pendiente de validación

Para probar tres VM, distribuya la misma imagen computacional por digest. La red bridge y los volúmenes de Compose no cruzan máquinas. Configure una red privada con resolución de nombres, rutas entre todos los participantes y reglas para SSH y los puertos de comunicación de OpenMPI 4. Provisione un usuario de cálculo no privilegiado, la clave pública de cliente autorizada en los Workers y claves de host distintas. No comparta las claves privadas de host.

En Master establezca `CHACOFLOOD_DEPLOYMENT=multi-vm`, `CHACOFLOOD_SHARED_CPUS` con el presupuesto total y `CHACOFLOOD_MPI_HOSTS` o `CHACOFLOOD_MPI_HOSTFILE` con líneas `host slots=N`. El primer host debe coincidir con el hostname real de Master. Monte una ruta `CHACOFLOOD_SSH_CONFIG` con usuario, puerto, identidad de cliente y `known_hosts` comprobado; mantenga el binario en la misma ruta absoluta y un directorio de trabajo equivalente en los tres nodos. El diagnóstico requiere un runtime OpenMPI 4 coherente y comprueba la identidad del motor. Verifique primero hosts y transporte con un caso sintético. La evidencia de tres contenedores no acredita el despliegue en tres VM.

## Imágenes y actualización coordinada del motor

[`docker/compute.Dockerfile`](../docker/compute.Dockerfile) compila `simulate`, `simulate-omp` y `simulate-mpi` en Debian Bookworm con G++, Make y OpenMPI; prepara el entorno Python con `requirements.txt`. La etapa de ejecución copia binarios, fuentes relevantes y entorno Python, e instala OpenMPI, `libgomp` y SSH. Master inicia FastAPI; Workers inician `sshd`. Los tres usan `chacoflood-compute:local`, por lo que la distribución y bibliotecas base coinciden. [`docker/frontend.Dockerfile`](../docker/frontend.Dockerfile) usa Node y pnpm con lockfile congelado para compilar Vite; solo copia el resultado a la imagen Nginx `chacoflood-frontend:local`.

Cada variante responde a `--build-info` sin inicializar MPI. El servicio contrasta el digest del ejecutable seleccionado con las fuentes científicas presentes en la imagen. Antes de lanzar un trabajo distribuido verifica ruta absoluta, hash del binario MPI, construcción, bibliotecas enlazadas y versión del lanzador en los participantes. En `multi-vm` exige huellas de arranque distintas. Rank 0 lee, valida y distribuye las entradas hidráulicas; los Workers no necesitan montar el catálogo.

Con espacio confirmado para BuildKit y una ventana sin escrituras en el catálogo, reconstruya una sola imagen de cómputo y actualice juntos los tres servicios. No ejecute esta secuencia mientras el servicio nativo use el mismo catálogo o puerto.

```bash
df -h .
docker system df
docker compose config --quiet
docker compose build master frontend
docker compose up -d --no-build --force-recreate --wait master worker1 worker2 frontend
docker compose ps
for node in master worker1 worker2; do
  docker compose exec -T "$node" /opt/chaco/engine/build/simulate-mpi --build-info
  docker compose exec -T "$node" /opt/venv/bin/python -m backend.deployment probe --infrastructure
done
```

La construcción normal no depende de identificadores locales. En la validación final se construyó el frontend; la construcción en frío de cómputo quedó esperando descargas de Debian y se interrumpió. Se recompiló todo el motor sin red sobre capas locales de dependencias, con requisitos coincidentes y `pip check` satisfactorio. El [registro original](../DESPLIEGUE_FINAL.md#construcción-y-reproducción) documenta esa alternativa específica de la VM, no un procedimiento universal. Esta etapa de cierre verificó la operación de las imágenes instaladas, no otra construcción en frío.

## Monitorización desde el host

```bash
docker stats
docker stats --no-stream
# Solo ChacoFlood cuando sus cuatro servicios están activos:
docker stats chacoflood-frontend-1 chacoflood-master-1 chacoflood-worker1-1 chacoflood-worker2-1
docker stats --no-stream $(docker compose ps -q frontend master worker1 worker2)
```

`docker stats` se actualiza hasta Ctrl+C. `--no-stream` toma una muestra puntual. Los nombres corresponden al proyecto predeterminado; si cambió el nombre, use los identificadores que imprime `docker compose ps -q`, verificando primero que haya servicios en ejecución. Sin identificadores Docker puede mostrar otros proyectos.

| Columna | Interpretación |
|---|---|
| `NAME` | Nombre del contenedor. |
| `CPU %` | Uso de CPU en la ventana de muestreo. En Linux puede superar el 100 % si se usa más de un núcleo o hilo lógico. |
| `MEM USAGE / LIMIT` | Memoria atribuida al contenedor por Docker y límite aplicable. En Linux la CLI descuenta parte de la caché. Sin un límite más bajo puede mostrar la memoria de la VM; no indica memoria reservada por contenedor. |
| `MEM %` | Memoria del contenedor respecto del límite mostrado. |
| `NET I/O` | Bytes acumulados recibidos y enviados, incluidos otros protocolos además de MPI. |
| `BLOCK I/O` | Bytes acumulados leídos y escritos en dispositivos de bloques, no tamaño de archivos. |
| `PIDS` | Tareas del contenedor, incluidos hilos; no es número de ranks. |

La [muestra registrada](../validation/deploy_final/docker-stats.txt) identifica Master y ambos Workers durante un cálculo sintético 3×1. Para repetirla, abra `docker stats` filtrado en una terminal, y desde la raíz ejecute en otra, sin otros trabajos activos:

```bash
docker compose exec -T master python -B - < validation/deploy_final/stats_probe.py
```

La prueba usa una grilla de 3 × 2 con 100.000 pasos de 0,25 s para dar tiempo al refresco de terminal; los temporales se crean en Master y no se publica una corrida. No es un benchmark. `NET I/O` no mide ancho de banda MPI. `docker stats` no registra el RSS máximo por rank.

`free -h` muestra RAM instantánea de la VM. Si está instalado, ejecute `htop` en el host para observar procesos e hilos y ordenar por `CPU%` o `RES`. No estaba instalado en la VM de cierre. Para disco use `df -h .` y el inventario/estimador del catálogo. Véase [memoria y disco](validacion-rendimiento.md#memoria-y-disco).
