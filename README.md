# ChacoFlood

ChacoFlood es una plataforma académica para simular inundaciones territoriales y urbanas en Yacuiba, Tarija, Bolivia. La escorrentía conecta laderas, zonas bajas y calles; el simulador permite estudiar dónde se acumularía el agua bajo una lluvia hipotética y qué efectos tendría redistribuirla mediante drenaje. El mismo motor C++ puede ejecutar el cálculo en secuencial, OpenMP, OpenMPI o en modalidad híbrida.

## Funcionalidades

| Apartado | Alcance |
|---|---|
| Diagnóstico territorial | Elevación, pendiente, dirección D8 y acumulación topográfica. D8 no mide agua simulada. |
| Simulación de inundaciones | Configuración del evento, condiciones iniciales y de borde, visualización de profundidad, corrientes e indicadores según el perfil. |
| Modelo territorial | Intercambio superficial entre celdas de 30 m en todo el dominio. |
| Modelo de calles urbanas | Segmentos e intersecciones acoplados a la superficie residual del terreno. |
| Evaluación de drenaje | Comparación con una referencia; el drenaje territorial capta y descarga dentro o fuera del dominio. |
| Alcantarillado pluvial | Planificador y editor manual de sumideros y un colector hipotético; evaluación de capacidad y receptor. |
| Procesamiento | Asignación por ranks e hilos, bloques, tiempos, RSS y comparación de rendimiento entre corridas compatibles. |

## Arquitectura

```mermaid
flowchart LR
    B[Navegador: React y Leaflet] <-->|HTTP| F[Frontend Nginx]
    F -->|Proxy /api| A
    subgraph M[Master]
        A[Backend FastAPI] --> E[Motor C++: proceso local o rank 0]
    end
    E <-->|MPI| W1[Worker 1: motor C++ rank 1]
    E <-->|Colectivas MPI| W2[Worker 2: motor C++ rank 2]
    W1 <-->|MPI entre vecinos| W2
    A <--> R[(Almacenamiento de resultados)]
    E --> R
```

Los tres nodos de cómputo comparten una VM. Rank 0 también calcula. MPI 3×1 usa los tres nodos; híbrida 2×2 usa Master y Worker 1; secuencial y OpenMP calculan en Master.

## Tecnologías y requisitos

- C++17, GCC/G++ 12.2.0, OpenMP (`_OPENMP=201511`) y OpenMPI 4.1.4 en la imagen validada. Python 3.12.12 y FastAPI 0.116.1 en la API.
- React 19.1.1, TypeScript 5.9.2, Vite 7.3.6, Leaflet 1.9.4 y Nginx 1.28.0. Consulte [las dependencias de Python](requirements.txt), [el lockfile](frontend/pnpm-lock.yaml) y [los Dockerfiles](docker/).
- Se recomienda Linux x86-64 con Docker Engine y Compose v2 con soporte de `--wait`. La VM Ubuntu 22 de validación tiene 4 vCPU y 7,76 GiB de RAM; se verificó Engine 29.1.3 y Compose 2.40.3. Son recursos de referencia, no mínimos certificados. Prevea espacio para la construcción y los resultados, además de la reserva de 2 GiB.
- ANADEM v1.0 aporta el terreno de Yacuiba (1.226 × 1.452 celdas, UTM 20S). OpenStreetMap aporta los datos de la red vial y el mapa base opcional. El clon no incluye los rásteres ni el extracto vial; obtención, rutas, hashes y licencias en [Datos geográficos](docs/datos.md).

## Instalación con Docker Compose

### 1. Obtener el código

```bash
git clone https://github.com/joj31690-spec/ChacoFlood.git
cd ChacoFlood
cp .env.example .env
mkdir -p results/simulations
```

En instalaciones existentes conserve su `.env`. Revise `CHACO_UID` y `CHACO_GID` si difieren de 1000: Master escribe en `config/` y `results/simulations/`. Use un único backend por catálogo.

### 2. Preparar los datos

En el host instale Python 3.10+ con `venv`, pip y curl. Para el modelo territorial:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/prepare_terrain.py --download
```

Si ya tiene el recorte nativo y su JSON auxiliar, omita `--download`. Para calles y alcantarillado siga la [preparación vial y comprobación de compatibilidad del catálogo](docs/datos.md#calles-urbanas-y-alcantarillado).

### 3. Construir las imágenes

En una instalación nueva, con acceso a los repositorios de dependencias y espacio suficiente:

```bash
docker compose config --quiet
docker compose build master frontend
```

Los Workers reutilizan la imagen de Master. Si ya dispone de ambas imágenes compatibles, omita la construcción. Véase el [alcance comprobado de la construcción](docs/despliegue.md#imágenes-y-actualización-coordinada-del-motor).

### 4. Arrancar y verificar

```bash
./scripts/cluster.sh
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
docker stats
```

Abra **http://127.0.0.1:8080**. La API debe devolver `status: ok` y `terrain_ready: true`. El comando oficial de Compose es `docker compose up -d --no-build --wait`. Salga de `docker stats` con Ctrl+C. Tras terminar las corridas activas, `docker compose stop` detiene la plataforma y conserva el catálogo y los volúmenes. [Monitorización y evidencia](docs/despliegue.md#monitorización-desde-el-host).

### Ejecución nativa

Para desarrollo use Bash, curl, Python y los datos anteriores, Node.js 24, pnpm 11.24.0, GNU Make, G++ con C++17 y OpenMP, y OpenMPI con cabeceras (`libopenmpi-dev`, `openmpi-bin` en Debian/Ubuntu).

```bash
pnpm --dir frontend install --frozen-lockfile
./scripts/dev.sh
```

El script compila el motor y ejecuta Vite y FastAPI en el host, con MPI local por defecto. Abra la URL impresa. Prefiere 5173 y 8000 y busca puertos alternativos si están ocupados. Ctrl+C detiene esta sesión. No use simultáneamente el mismo catálogo en nativo y en Compose.

## Resultados principales

Dominio completo, lluvia urbana de 60 mm/h durante 10 min, evento de 30 min, pérdidas del 20 %, inicio seco, borde libre, paso solicitado de 15 s y perfil `performance`. Una ejecución por configuración. Tiempos del núcleo y speedup respecto de la referencia secuencial de cada modelo:

| Modalidad | Territorial (s) | Speedup | Vial (s) | Speedup |
|---|---:|---:|---:|---:|
| Secuencial 1×1 | 6,980 | 1,000× | 203,520 | 1,000× |
| OpenMP 1×2 | 4,216 | 1,656× | 108,201 | 1,881× |
| OpenMPI 3×1 | 6,354 | 1,098× | 108,332 | 1,879× |
| Híbrida 2×2 | 5,670 | 1,231× | 113,594 | 1,792× |

## Documentación técnica

- [Arquitectura](docs/arquitectura.md) y [procesamiento paralelo](docs/procesamiento-paralelo.md).
- [Modelo hidráulico](docs/modelo-hidraulico.md) y [correctitud matemática](docs/correctitud-matematica.md).
- [Despliegue y monitorización](docs/despliegue.md), [datos geográficos](docs/datos.md) y [comprobaciones](docs/verificacion.md).
- [Rendimiento y memoria](docs/validacion-rendimiento.md), [informe final de despliegue](DESPLIEGUE_FINAL.md) y [evidencias](validation/deploy_final/).
- Historial técnico: [auditoría](AUDITORIA_FINAL_PROCESAMIENTO.md), [cierre nativo](CIERRE_TECNICO_PROCESAMIENTO.md), [escorrentía urbana](IMPLEMENTACION_ESCORRENTIA_URBANA.md) y [alcantarillado](IMPLEMENTACION_ALCANTARILLADO_PLUVIAL.md).

El código se organiza en `engine/`, `backend/`, `frontend/`, `docker/` y `scripts/`. `config/` y `data/metadata/` fijan contratos y procedencia. `docs/` contiene las guías y `validation/` las pruebas y evidencias pequeñas. `results/` es local. El repositorio no declara una licencia para el código; las licencias de los datos se detallan en la [guía de datos](docs/datos.md#fuente-y-condiciones-de-uso).

## Limitaciones

Las lluvias, pérdidas, conductancias y capacidades de drenaje son hipótesis de estudio. La grilla no resuelve bordillos, rasantes ni redes enterradas; el modelo no está calibrado frente a eventos históricos ni certifica pronósticos, transitabilidad o diseños de obra. La operación con tres VM independientes queda como ampliación futura.
