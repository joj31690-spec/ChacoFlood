# ChacoFlood

Simulador académico de escorrentía superficial sobre el terreno real de Yacuiba, Tarija. La lluvia es hipotética y el modelo no está calibrado. Consulte [SIMULADOR.md](SIMULADOR.md) para el dominio, el modelo y las comprobaciones de esta etapa, y [VALIDACION_TECNICA.md](VALIDACION_TECNICA.md) para la validación inicial.

## Arrancar

```bash
cd ~/ChacoFlood
./scripts/dev.sh
```

Abra la URL que imprime el script. En **Diagnóstico territorial** puede ver el relieve y la tendencia del drenaje topográfico. En **Simulación de inundaciones**, elija la región de lluvia y el perfil de ejecución. En **Evaluación de drenaje**, seleccione una referencia y dibuje un recorrido o use **Automática → Buscar alternativas**. El plan indica cuántas corridas se harán y estima el espacio antes de iniciar el lote. En **Procesamiento** puede cambiar la modalidad y consultar los datos de cada rank. OpenStreetMap y el relieve son opcionales en los mapas de resultados. Ctrl+C cierra los procesos propios del script.

El arranque compila el motor si hace falta y no descarga terreno. `FRONTEND_PORT` y `BACKEND_PORT` fijan los puertos preferidos (5173 y 8000). `CHACOFLOOD_PYTHON`, `CHACOFLOOD_DATA`, `CHACOFLOOD_RESULTS`, `CHACOFLOOD_ENGINE` y `CHACOFLOOD_SIM_CONFIG` permiten cambiar el intérprete, los datos, los resultados, la carpeta de binarios y la configuración. FastAPI expone `/docs`; el frontend usa `/api` mediante Vite. Use un solo proceso de FastAPI por carpeta de resultados.

## Resultados y almacenamiento

Abra **Gestionar resultados** junto al selector en Inundaciones, Drenaje o Procesamiento. Puede renombrar, filtrar y revisar una eliminación individual o por lote. El nombre conserva el identificador y los vínculos. La eliminación requiere confirmación; si selecciona una referencia de drenaje, deberá incluir también sus intervenciones. El servicio protege las corridas activas y sus entradas. Los archivos sin resultado verificable se muestran para revisión manual y no se purgan. Si una eliminación falla y deja una carpeta `.deletion-*`, el panel la informa sin afirmar que se liberó espacio.

La cuota lógica inicial es de **8 GiB**. La reserva configurable `disk_reserve_bytes` empieza en **2 GiB**. El espacio utilizable es el menor entre el margen de cuota y el espacio libre tras descontar la reserva. En **Gestionar resultados → Configurar cuota**, el visor local puede cambiar la cuota entre los límites de `config/simulation.json` en ausencia de trabajos incompatibles. Reducirla conserva los resultados y puede bloquear nuevas corridas. Pulse **Estimar almacenamiento** antes de ejecutar. La estimación depende de la grilla, el calendario y los análisis. El espacio físico cuenta cada inodo compartido una vez; la cuota lógica de `output/` sigue contando cada archivo enlazado por separado.

## Comparación de rendimiento

En **Procesamiento**, seleccione una ejecución secuencial y una o más corridas guardadas. **Reproducir un resultado** usa la configuración, el terreno, la máscara y, si corresponde, el trazado guardados. Cambie solo la modalidad, los ranks o los hilos. Los resultados con metadatos incompletos conservan su visualización, pero no se reconstruyen condiciones ni tiempos que no se registraron.

- **Núcleo**: pasos numéricos y sus comunicaciones. Se excluye la exportación de instantáneas. En MPI se toma el máximo por ventana coordinada entre escrituras. La suma corresponde a ventanas sucesivas, no a ranks concurrentes.
- **Total instrumentado del motor**: carga, preparación, cálculo, comunicación y salidas del motor, desde la fase posterior a `MPI_Init_thread` hasta las salidas científicas. Excluye el lanzador, `MPI_Finalize` y los archivos de instrumentación. El tiempo de FastAPI incluye además preparación, lanzamiento y generación del resultado para el visor.
- El comparador verifica por separado el escenario y el entorno. Si no puede comprobarlos, muestra solo mediciones absolutas disponibles. El RSS registrado es por proceso. No se registra tráfico MPI en bytes ni memoria máxima simultánea de todos los ranks.

El lanzador de FastAPI es local y rechaza la sobresuscripción. Aplica los límites de afinidad, presupuesto de CPU y slots MPI detectables, la descomposición por filas y un máximo de 128 por campo. Los ranks MPI locales se fijan a conjuntos disjuntos de CPU lógicas. El motor independiente sigue admitiendo la configuración de hosts y afinidad del lanzador MPI.

## Preparar una copia nueva

Requiere Python 3.10+, Node.js 20.19+/22.12+ (probado con 24), pnpm 11, Bash y curl. Para las pruebas del motor use G++ con C++17, GNU Make, OpenMP y OpenMPI.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
pnpm --dir frontend install --frozen-lockfile
.venv/bin/python scripts/prepare_terrain.py --download
```

Si no tiene `ensurepip`, cree el entorno con `python3 -m venv --without-pip .venv` y ejecute el [bootstrap oficial de pip](https://bootstrap.pypa.io/get-pip.py) con `.venv/bin/python`. No se necesitan binarios GDAL del sistema. Si ya existe el GeoTIFF nativo con su JSON auxiliar, omita `--download` para reprocesarlo sin red. Si amplía el dominio más allá de la cobertura del recorte guardado, use `--download`. No publique `data/` sin revisar licencia y atribución.

Git no incluye los rásteres de `data/raw/` y `data/processed/` ni los archivos generados en `results/`.

## Motor independiente y pruebas

```bash
make -C engine simulators check check-mpi check-simulation
.venv/bin/python -m unittest -v scripts.check_results scripts.check_alternatives
.venv/bin/python -m scripts.check_analysis --full
.venv/bin/python scripts/check_simulation.py --full
.venv/bin/python -m scripts.check_drainage --full
.venv/bin/python scripts/review_domain.py

# Preparar la grilla una vez. Los destinos de las ejecuciones deben ser nuevos.
mkdir -p results
.venv/bin/python scripts/export_simulation_dem.py data/processed/elevation.tif results/terrain.f32
engine/build/simulate results/terrain.f32 results/seq-01 1226 1452 30 60 600 900 20 0 1 15 120 free 1
engine/build/simulate-omp results/terrain.f32 results/omp-01 1226 1452 30 60 600 900 20 0 1 15 120 free 2
mpirun -np 3 engine/build/simulate-mpi results/terrain.f32 results/mpi-01 1226 1452 30 60 600 900 20 0 1 15 120 free 1
mpirun -np 2 --bind-to none engine/build/simulate-mpi results/terrain.f32 results/hybrid-01 1226 1452 30 60 600 900 20 0 1 15 120 free 2
```

Uso del motor: `simulate terreno salida filas columnas celda_m lluvia_mm_h lluvia_s total_s pérdidas_pct inicial_m k_m2_s dt_s guardar_s borde hilos [filas_por_rank]`. Use `guardar_s=0` para guardar solo el resultado final. El borde puede ser `closed`, `free`, una cota en metros o una lista para norte, este, sur y oeste. Si indica filas por rank, use una lista separada por comas que cubra toda la grilla. OpenMPI admite `--hostfile`, `--map-by` y `--bind-to`; los binarios deben estar instalados en todos los hosts. Solo rank 0 requiere acceso al terreno y al directorio de salida.

Opciones después de los argumentos posicionales: `--vectors --transit --temporal --sources`. Use `--mask regiones.u8 --region all|highlands|urban` para seleccionar la lluvia. La máscara debe estar alineada con el terreno y contener un byte por celda: 0 serranía, 1 urbana, 2 resto. Sin máscara, la lluvia uniforme se atribuye al resto del dominio si se activa la procedencia. El visor construye la máscara a partir de `config/simulation.json`. En parámetros avanzados puede desactivar cada análisis, las imágenes bajo demanda o los guardados intermedios. El motor independiente no genera PNG.

`check-mpi` reproduce la prueba de transporte inicial; `check-simulation` ejecuta el modelo distribuido y coteja estados completos de las cuatro modalidades. `--full` agrega el dominio territorial y una lectura inicial de memoria con `/usr/bin/time`.

El motor acepta `--drainage archivo.txt` para una intervención y `--aoi-mask archivo.u8` para el máximo de área inundada simultáneamente. Consulte [DRENAJE.md](DRENAJE.md) para los formatos, el modelo y los resultados de comprobación.
