# Arquitectura

```mermaid
flowchart TB
    B[React y Leaflet en el navegador] <-->|HTTP: interfaz y API| N[Nginx: frontend y proxy /api]
    subgraph M[master]
        A[FastAPI: parámetros y trabajos] --> C[Motor C++: rank 0 o cálculo local]
    end
    N <-->|HTTP interno| A
    D[(ANADEM, red vial y configuración)] --> A
    A <-->|Estado y publicación| R[(Resultados persistentes)]
    C -->|Campos y balances| R
    C <-->|MPI| W1[worker1: motor C++]
    C <-->|MPI| W2[worker2: motor C++]
    W1 <-->|MPI| W2
```

El navegador carga el visor compilado en Nginx. React mantiene la configuración y el seguimiento de trabajos; Leaflet representa capas de diagnóstico y resultados. Nginx reenvía `/api` al backend sin exponer el puerto interno. En nativo, Vite sustituye a Nginx. Archivos del visor: [`main.tsx`](../frontend/src/main.tsx), [`simulation.tsx`](../frontend/src/simulation.tsx), [`performance.tsx`](../frontend/src/performance.tsx) y [`stormwater.tsx`](../frontend/src/stormwater.tsx).

```mermaid
sequenceDiagram
    actor U as Usuario
    participant F as React / Leaflet
    participant N as Nginx
    participant A as FastAPI en Master
    participant E as Motor C++ / rank 0
    participant W as Workers MPI
    participant R as Catálogo local
    U->>F: Configura la simulación
    F->>N: POST /api/simulations
    N->>A: Reenvía la solicitud
    A->>A: Valida parámetros, recursos y espacio
    A->>R: Registra trabajo e ID
    A-->>F: HTTP 202 e ID, por Nginx
    A->>A: Prepara entradas y selecciona modalidad
    A->>E: Ejecuta binario o lanza mpirun
    opt Más de un rank
        E->>W: Reparte entradas
        E->>W: Estados y transferencias confirmadas por MPI
        W->>E: Intercambios MPI cuando corresponde
        W->>E: Envía campos e indicadores para consolidación
    end
    E->>R: Escribe resultados del motor
    A->>R: Procesa productos y publica estado completo
    F->>N: Consulta estado, resultado y capas
    N->>A: Reenvía consultas
    A-->>F: Datos publicados, por Nginx
    F-->>U: Representa mapas, balances y métricas
```

- [`backend/simulations.py`](../backend/simulations.py): `launch` recibe `Scenario`; `validate_run` y `validate_resources` comprueban contrato y presupuesto. `start_run` registra un trabajo con identificador y evita otro cálculo concurrente en el mismo backend. `execute` prepara DEM, máscaras y contratos, selecciona el ejecutable con `program`, inicia el subproceso y registra errores o tiempos de espera. El estado pasa a `processing` antes de `finish`; solo después de publicar se marca `complete`.
- [`backend/deployment.py`](../backend/deployment.py): `check_allocation` verifica participantes y compatibilidad; `launch_flags` prepara el transporte interno. [`backend/performance.py`](../backend/performance.py) contrasta identidad de trabajo, entorno, asignación y alcance temporal antes de calcular métricas relativas.
- [`engine/src/simulate.cpp`](../engine/src/simulate.cpp): CLI y coordinación de pasos, reparto, indicadores y consolidación. [`runoff.hpp`](../engine/include/runoff.hpp), [`urban.hpp`](../engine/include/urban.hpp) y [`stormwater.hpp`](../engine/include/stormwater.hpp) contienen el cálculo territorial, vial y del colector. El proceso local o rank 0 escribe campos y balances. `finish` y las rutinas de evaluación de FastAPI convierten esos productos en metadatos y recursos que el visor consulta por ID. El catálogo conserva insumos de referencia y comparte redes archivadas por huella en `.urban`.

El frontend usa un contrato HTTP y no invoca ejecutables. FastAPI se comunica con el motor por argumentos y archivos, no requiere integrarlo como biblioteca. El motor puede ejecutarse con entradas CLI sin navegador ni API. Para red, montajes y SSH, véase [despliegue](despliegue.md); para el reparto y las colectivas, [procesamiento paralelo](procesamiento-paralelo.md).
