# Despliegue y persistencia

Siga la [instalación del README](../README.md#instalación-con-docker-compose). Solo Nginx publica un puerto, en `127.0.0.1:8080` por defecto. Nginx sirve el frontend compilado y reenvía `/api` a FastAPI en `master:8000`. No exponga esta instancia académica directamente a Internet; el visor local no implementa autenticación de usuarios.

## Nodos y transporte

`master`, `worker1` y `worker2` usan la misma imagen, el mismo binario y OpenMPI 4. Los Workers ejecutan SSH en el puerto interno `2222`, sin puerto publicado. Master genera su clave cliente al arrancar, y cada Worker genera su clave de host. Los volúmenes de claves privadas son independientes; se comparten las claves públicas necesarias para autenticar y verificar hosts. No copie claves privadas al repositorio ni a la imagen.

`CHACOFLOOD_MPI_HOSTS` fija el orden y los slots, con el nombre real de Master primero. El valor por defecto es `master:1 worker1:1 worker2:1`. El lanzador comprueba los binarios, su ruta, OpenMPI, afinidad, cuota y CPU disponibles. `CHACO_SHARED_CPUS` permite reducir el presupuesto compartido en Compose. Las CPU no se reservan en exclusiva para cada contenedor; una VM con tres contenedores sigue siendo una VM.

Solo Master lee el DEM, las máscaras, el contrato de drenaje y el catálogo. Rank 0 reparte las matrices por filas, calcula su bloque y recoge las salidas. El intercambio durante el cálculo usa MPI, no copias de archivos por SSH. La comunicación y la consolidación se describen en [Simulador](../SIMULADOR.md#cálculo-y-resultados).

## Montajes

| Variable de Compose | Predeterminado | Contenido |
| --- | --- | --- |
| `CHACO_DATA_DIR` | `./data` | Metadatos y rásteres, en solo lectura. |
| `CHACO_CONFIG_DIR` | `./config` | Configuración. Monte un directorio escribible con los JSON, no solo un archivo. |
| `CHACO_RESULTS_DIR` | `./results/simulations` | Entradas de cada corrida, temporales, salidas y catálogo. |

Los directorios deben existir antes de arrancar y `CHACO_UID` y `CHACO_GID` deben coincidir con los permisos de escritura. Para ensayar sin tocar el catálogo, use otro puerto, `docker compose -p chacoflood-prueba`, rutas de resultados independientes y una copia de los JSON de configuración. Red y volúmenes SSH se aíslan por nombre de proyecto; los montajes enlazados se aíslan por ruta. `docker compose down` y la reconstrucción conservan los montajes y los volúmenes de claves. No use `down -v` si necesita conservar esas claves.

La cuota lógica se comprueba junto con el espacio físico libre, menos la reserva. Las variantes pueden compartir inodos para entradas inmutables; eso reduce espacio físico, no necesariamente la cuota lógica. El panel **Gestionar resultados** permite ajustar la cuota local y revisar eliminaciones. No purga archivos no reconocidos. Archive o copie resultados fuera del catálogo solo con las corridas detenidas.

El [arranque nativo](../README.md#ejecución-nativa) admite `CHACOFLOOD_PYTHON`, `CHACOFLOOD_DATA`, `CHACOFLOOD_RESULTS`, `CHACOFLOOD_ENGINE` y `CHACOFLOOD_SIM_CONFIG`. En ese modo FastAPI expone `/docs` en su propio puerto. Use un solo proceso FastAPI por catálogo.

## Hosts independientes: preparación pendiente de validación

Para probar tres VM, distribuya la misma imagen computacional por digest. La red bridge y los volúmenes de Compose no cruzan máquinas. Configure una red privada con resolución de nombres, rutas entre todos los participantes y reglas para SSH y los puertos de comunicación de OpenMPI 4. Provisione un usuario de cálculo no privilegiado, la clave pública de cliente autorizada en los Workers y claves de host distintas. No comparta las claves privadas de host.

En Master establezca `CHACOFLOOD_DEPLOYMENT=multi-vm`, `CHACOFLOOD_SHARED_CPUS` con el presupuesto total y `CHACOFLOOD_MPI_HOSTS` o `CHACOFLOOD_MPI_HOSTFILE` con líneas `host slots=N`. El primer host debe coincidir con el hostname real de Master. Monte una ruta `CHACOFLOOD_SSH_CONFIG` con usuario, puerto, identidad de cliente y `known_hosts` comprobado; mantenga el binario en la misma ruta absoluta y un directorio de trabajo equivalente en los tres nodos. El diagnóstico requiere un runtime OpenMPI 4 coherente y comprueba la identidad del motor. Verifique primero hosts y transporte con un caso sintético. La evidencia de tres contenedores no acredita el despliegue en tres VM.
