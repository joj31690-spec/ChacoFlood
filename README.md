# ChacoFlood

**Simulación de inundaciones y evaluación de drenaje pluvial mediante computación paralela y distribuida.**

ChacoFlood es una plataforma académica para estudiar la escorrentía superficial en Yacuiba, Tarija, Bolivia. En una zona donde el relieve conecta laderas, áreas bajas y sectores urbanos, interesa saber por dónde podría circular el agua, dónde se acumularía y qué efectos tendría trasladarla mediante un drenaje. El visor muestra el terreno; el simulador calcula cómo evoluciona el agua bajo una lluvia hipotética y permite comparar el escenario sin intervención con alternativas sobre la misma grilla.

Los mapas representan resultados del modelo, no registros de inundaciones. El estudio no presupone que toda crecida provenga de la serranía. La plataforma apoya el análisis exploratorio y la enseñanza; no ofrece predicción operativa ni alertas.

## Funcionalidades

| Apartado | Qué permite hacer |
| --- | --- |
| **Diagnóstico territorial** | Explorar elevación, pendiente, dirección D8 y acumulación topográfica. Consultar puntos, fuente y resolución. La acumulación D8 cuenta celdas contribuyentes, no agua simulada. |
| **Simulación de inundaciones** | Definir intensidad, duración, pérdidas y región de lluvia. Explorar profundidad por instante, corrientes, flujo acumulado, procedencia, tiempo de llegada, pico y duración según el perfil elegido. |
| **Evaluación de drenaje** | Dibujar un recorrido manual o generar candidatos para una zona objetivo. Revisar captación, conducción, capacidad sugerida y perfil longitudinal. Comparar protección, áreas nuevas o agravadas y efectos en la descarga mediante indicadores y mapas de diferencias. |
| **Procesamiento** | Ejecutar en modo secuencial, OpenMP, MPI o híbrido. Revisar hosts, ranks, hilos, bloques, tiempos, halos y agua transferida. Comparar rendimiento con una referencia secuencial equivalente. |

## Capturas de la plataforma

| Diagnóstico territorial | Simulación de inundaciones |
| --- | --- |
| ![Mapa de elevación de Yacuiba en el diagnóstico territorial](docs/images/diagnostico.png) | ![Profundidad y corrientes de una simulación hipotética](docs/images/inundacion.png) |

| Evaluación de drenaje | Procesamiento |
| --- | --- |
| ![Plan de búsqueda automática de recorridos de drenaje](docs/images/drenaje.png) | ![Comparación de ejecuciones en Procesamiento](docs/images/procesamiento.png) |

![Mapa de diferencias y comparación de una intervención con la referencia](docs/images/comparacion-drenaje.png)

## Arquitectura y procesamiento

![Arquitectura Compose: navegador, frontend, Master con rank 0, dos Workers MPI y almacenamiento de Master](docs/images/arquitectura.svg)

<details>
<summary>Diagrama en Mermaid</summary>

```mermaid
flowchart LR
    B["Navegador"] --> F["Frontend React y Leaflet · Nginx"]
    F -->|"/api"| A
    subgraph M["Master"]
        A["FastAPI"] --> E["Motor C++ · secuencial, OpenMP o rank 0"]
    end
    subgraph W1["Worker 1"]
        R1["Motor C++ · rank MPI · OpenMP en híbrido"]
    end
    subgraph W2["Worker 2"]
        R2["Motor C++ · rank MPI · OpenMP en híbrido"]
    end
    E <-->|"MPI · halos y resultados"| R1
    E <-->|"MPI · reparto y consolidación"| R2
    R1 <-->|"MPI · halos si son vecinos"| R2
    D[("Datos geográficos · solo lectura")] --> A
    A <--> P[("Configuración y resultados persistentes")]
```

</details>

El modo **secuencial** usa un proceso y un hilo como referencia. **OpenMP** reparte trabajo entre hilos que comparten memoria. **OpenMPI** ejecuta ranks con memoria independiente y un hilo de cálculo por rank. El modo **híbrido** combina ranks MPI e hilos OpenMP. En MPI, rank 0 lee las entradas, reparte bloques de filas contiguas, calcula su propio bloque y consolida las salidas. Los ranks intercambian filas de borde o halos para calcular y aplicar las mismas transferencias entre bloques.

Compose levanta tres contenedores computacionales, además del frontend. La configuración predeterminada usa `master`, `worker1` y `worker2` en MPI `3 × 1`; el ejemplo híbrido `2 × 2` usa Master y Worker 1. Un rank es un proceso, un hilo es una unidad de ejecución dentro de él, y los contenedores comparten los recursos de la misma máquina. En modo nativo Vite sustituye a Nginx y, por defecto, los ranks se ejecutan localmente. Véase [Despliegue](docs/despliegue.md) para el transporte SSH, los volúmenes y la configuración de hosts independientes.

## Modelo matemático

Cada celda de lado $d=30\,\mathrm{m}$ tiene área $A=d^2=900\,\mathrm{m^2}$, cota de terreno $z_i$ en metros y volumen $V_i$ en m³. La profundidad es $h_i=V_i/A$ y la superficie del agua es $H_i=z_i+h_i$. En las celdas que reciben lluvia, el volumen bruto en un paso es $R_i=(I/3\,600\,000)A\Delta t$, donde $I$ se expresa en mm/h. Se añade $(1-p)R_i$, con $p$ la fracción de pérdidas; no se resta agua almacenada durante la fase seca.

Para cada cara, el caudal potencial es $Q_{ij}=k\max(0,H_i-H_j)$, con la superficie calculada después de añadir la lluvia efectiva. La conductancia $k$ en m²/s es experimental; $Q$ está en m³/s. El motor multiplica por $\Delta t$ y reduce proporcionalmente las salidas del donante si superan el volumen disponible. Cada celda resta sus salidas definitivas y suma las entradas de sus vecinos. NoData y el borde cerrado actúan como paredes. El borde libre usa como cota exterior el lecho local. Una cota explícita $z_{\mathrm{ext}}$ usa $\max(z_i,z_{\mathrm{ext}})$ como nivel exterior y admite solo salida. El paso se limita a $A/(4k)$ para $k>0$.

Después del intercambio superficial, un drenaje de capacidad $Q_d$ retira como máximo $\min(V_{\mathrm{capt}},Q_d\Delta t)$, repartido según el agua disponible en cada celda de captación. Una descarga interna añade ese volumen al receptor; la externa lo retira del dominio. El balance coteja agua inicial más lluvia bruta con pérdidas, salida natural, descarga externa del drenaje y almacenamiento final. El motor comprueba también el balance por fuente cuando se activa la procedencia. Los drenajes son transferencias simplificadas de capacidad limitada; no son diseños constructivos certificados.

Consulte el [modelo y los formatos](SIMULADOR.md) y la [evaluación de drenaje](DRENAJE.md) para los detalles.

## Datos del dominio

El terreno es **ANADEM v1.0**, en una grilla de **1.226 filas × 1.452 columnas**, con **1.780.152 celdas válidas** de 30 m, **1.602,14 km²** y CRS **EPSG:32720** (WGS 84 / UTM 20S). La cota se expresa en metros respecto de EGM2008. El dominio computacional es toda la grilla. El área de interés es una máscara urbana y periurbana para consultar indicadores; no recorta el cálculo. La región de lluvia determina qué celdas reciben agua y puede ser el dominio, la serranía o el área urbana. La región de lluvia urbana y el área de interés no son la misma máscara.

La modalidad **Calles urbanas** requiere preparar la red local una vez. Consulta [preparación, modelo y pruebas](IMPLEMENTACION_ESCORRENTIA_URBANA.md). La máscara vial es independiente de la lluvia seleccionada.

Los rásteres no viajan con Git. La [guía de datos](docs/datos.md) indica cómo obtener el recorte oficial, reconstruir los derivados y comprobar la grilla.

## Instalación con Docker Compose

### Requisitos

- Linux con Docker Engine y Docker Compose v2. Se ha utilizado Engine **29.1.3** y Compose **2.40.3** en una VM Linux x86-64. Se recomienda Buildx para el constructor actual. Para preparar los datos en el host se necesita Python **3.10+** con `venv` y pip.
- Acceso a Docker Hub, Debian, PyPI y npm para las imágenes y dependencias, y a OpenTopography para el recorte. El mapa base OpenStreetMap es opcional y usa la conexión del navegador.
- Como referencia, se ha trabajado con **4 CPU lógicas y 7,8 GiB de RAM**. Cuatro CPU elegibles permiten probar `3 × 1` y `2 × 2`. No son mínimos oficiales. Reserve varios GiB para construir imágenes y espacio adicional para las simulaciones. La configuración inicial reserva **2 GiB libres** y aplica una cuota lógica de resultados de **8 GiB**.

### 1. Clonar el código y configurar el entorno

```bash
git clone https://github.com/joj31690-spec/ChacoFlood.git
cd ChacoFlood
cp .env.example .env
mkdir -p results/simulations
```

Si `id -u` o `id -g` no devuelve `1000`, revise `CHACO_UID` y `CHACO_GID` en `.env`. El usuario de Master necesita escribir en `config/` y `results/simulations/`. Use identificadores no privilegiados y disponibles en la imagen base. Para una instancia aislada, use rutas separadas para configuración y resultados.

### 2. Preparar los datos

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/prepare_terrain.py --download
```

En Debian o Ubuntu instale `python3-venv` si falta `ensurepip`. Si ya tiene el recorte nativo y su JSON auxiliar, omita `--download`. El script obtiene solo la ventana necesaria del COG. No descargue el mosaico continental. Véase [Datos](docs/datos.md) para la comprobación del resultado y el arranque a partir de datos ya preparados.

### 3. Construir las imágenes

```bash
docker compose config --quiet
docker compose build
```

Si su instalación carece de Buildx y Engine todavía admite el constructor clásico, pruebe `DOCKER_BUILDKIT=0 COMPOSE_BAKE=false docker compose build`. Es una alternativa para ese entorno, no un requisito general.

### 4. Arrancar y verificar

```bash
docker compose up -d --wait
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
```

Espere `"status":"ok"` y `"terrain_ready":true`. Abra **http://127.0.0.1:8080**. Para diagnosticar el arranque, use `docker compose logs -f`. Puede cambiar `CHACO_HTTP_PORT` en `.env` si 8080 está ocupado. Para comprobar MPI, abra **Procesamiento → Recursos y modalidades → Comprobar nodos MPI**.

`docker compose down` detiene la plataforma. Para reconstruir, repita `docker compose build` y `docker compose up -d --wait`, con los mismos montajes. Los datos, la configuración y el catálogo se conservan. No comparta un catálogo entre dos instancias activas.

## Ejecución nativa

Además de preparar Python y los datos como en el paso 2, instale Bash, curl, Node.js 24, pnpm 11.24.0, GNU Make, G++ con C++17 y OpenMP, y OpenMPI con cabeceras de desarrollo (`libopenmpi-dev`, `openmpi-bin` en Debian/Ubuntu). `/usr/bin/time` se usa para algunas comprobaciones de recursos. Ejecute desde la raíz:

```bash
pnpm --dir frontend install --frozen-lockfile
./scripts/dev.sh
```

Abra la URL impresa. El script lanza Vite y FastAPI y compila el motor; prefiere los puertos 5173 y 8000 pero busca alternativas si están ocupados. Puede fijar `FRONTEND_PORT` y `BACKEND_PORT`. Salga con Ctrl+C. Si Docker y el entorno nativo apuntan al mismo catálogo, detenga uno antes de arrancar el otro. Consulte [Despliegue](docs/despliegue.md) para las rutas opcionales.

## Guía rápida de uso

1. En **Diagnóstico territorial**, consulte un punto y cambie entre elevación, pendiente y acumulación.
2. En **Simulación de inundaciones**, defina una lluvia hipotética y elija **Simulación completa**. Estime el almacenamiento y ejecute.
3. Avance entre instantes. Consulte profundidad y active corrientes; las flechas indican flujo superficial calculado, no velocidad.
4. En **Evaluación de drenaje**, seleccione esa corrida como referencia, marque la zona objetivo y use **Automática → Buscar alternativas**. Revise el plan antes de ejecutar el lote.
5. Compare una intervención con la referencia. Revise el mapa de diferencias y las áreas nuevas o agravadas cerca de la descarga y en el dominio.
6. En **Procesamiento**, consulte la asignación de bloques, hosts y hilos. Para comparar rendimiento, reproduzca un resultado cambiando solo modalidad, ranks o hilos. Use el mismo perfil en todas las corridas que vaya a comparar.

**Simulación completa** conserva los cuadros y análisis cartográficos. **Rendimiento** conserva el final, el balance y la instrumentación, sin las capas de evolución. **Evaluación de alternativas** conserva el final e indicadores temporales con menos archivos. **Personalizado** permite elegir guardados y análisis. Use **Gestionar resultados** para renombrar, filtrar y borrar corridas confirmadas; al eliminar una referencia debe incluir sus intervenciones. Consulte el espacio estimado antes de generar cuadros o lotes.

## Comprobaciones y rendimiento

La [guía de comprobaciones](docs/verificacion.md) reúne los comandos para casos sintéticos, conservación de masa y por fuente, drenajes, halos, transferencias entre ranks y equivalencia entre modalidades. Los informes nativos incluyen ensayos ANADEM con sus parámetros. Estas pruebas verifican la implementación numérica; no constituyen una calibración ni una validación frente a crecidas observadas.

El visor separa tiempo del núcleo y tiempo total instrumentado del motor. Si la carga y el entorno son equivalentes, calcula speedup $S=T_1/T_p$, eficiencia $100S/p$ y reducción de tiempo $100(1-T_p/T_1)$, con $p$ igual a ranks por hilos. Registra RSS máximo por proceso, distribución de trabajo y tiempos de comunicación. El RSS máximo por rank no mide la memoria máxima simultánea de toda la corrida. Las mediciones históricas son preliminares; no sustituyen una evaluación académica de escalabilidad. Está documentada la ejecución nativa y se ha comprobado MPI e híbrida en Compose; queda pendiente la validación en tres máquinas virtuales independientes.

## Tecnologías y repositorio

Motor **C++17** con GCC/G++, GNU Make, OpenMP y OpenMPI 4 en Debian Bookworm. API en **Python** y **FastAPI 0.116.1**; visor en **React 19.1.1**, **TypeScript 5.9.2**, **Vite 7.3.6** y **Leaflet 1.9.4**. Las imágenes usan Python **3.12.12**, Node.js **24.13.0**, pnpm **11.24.0** y **Nginx 1.28.0**. Consulte [requirements.txt](requirements.txt), [el bloqueo del frontend](frontend/pnpm-lock.yaml) y los [Dockerfiles](docker/) para el detalle.

```text
ChacoFlood/
├── backend/        API, catálogo y lanzamiento del motor
├── engine/         Motor C++ y Makefile
├── frontend/       Visor React y dependencias bloqueadas
├── docker/         Imágenes, Nginx y lanzadores SSH
├── scripts/        Preparación, arranque y comprobaciones
├── config/         Contratos del dominio y la simulación
├── data/           Metadatos; recortes y derivados generados localmente
├── results/        Catálogo y resultados locales; no se versionan
├── docs/           Datos, despliegue, comprobaciones y capturas
└── compose.yaml   Servicios, redes y montajes
```

## Limitaciones

Las lluvias son hipotéticas y no hay calibración hidráulica completa. El modelo superficial simplificado y la conductancia experimental no representan hidráulica de alcantarillas, velocidades ni infiltración medida. El DEM de 30 m no resuelve calles estrechas, bordillos, predios o redes subterráneas y no se dispone de información catastral detallada. Las fronteras no incorporan entradas externas y no permiten estimar impactos fuera del dominio. Los drenajes no son obras certificadas. La búsqueda automática clasifica las alternativas que ensaya según los criterios configurados; no garantiza un óptimo hidráulico global. La cuota, el espacio disponible y el perfil de guardado limitan el número de corridas e instantes.

## Fuentes, créditos y licencia

- **ANADEM v1.0**: Laipelt et al., UFRGS y Agência Nacional de Águas e Saneamento Básico (ANA), vía [OpenTopography](https://portal.opentopography.org/raster?opentopoID=OTSDEM.082025.4674.1). [Artículo](https://doi.org/10.3390/rs16132321) y [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Los productos de ChacoFlood están recortados, reproyectados y derivados de ANADEM.
- Mapa base opcional: © [colaboradores de OpenStreetMap](https://www.openstreetmap.org/copyright). Los datos de OSM se rigen por ODbL; las teselas tienen sus propias condiciones de servicio.
- El repositorio no declara una licencia para el código. Las licencias de las fuentes externas no se aplican al software de ChacoFlood.

La [validación técnica inicial](VALIDACION_TECNICA.md) y el [contexto de mejoras de drenaje](CONTEXTO_MEJORAS_DRENAJE.md) se conservan como informes históricos.
