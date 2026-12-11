# ChacoFlood: cierre técnico de procesamiento

Informe de la etapa nativa. Las menciones a Compose y dominio completo pendientes describen el estado de esa etapa; ambas comprobaciones se documentan después en [Despliegue final](DESPLIEGUE_FINAL.md).

## Resumen ejecutivo

El motor final rechaza contratos viales con pares duplicados antes de distribuir la red y ejecutar el primer paso. La matriz sintética de cuatro escenarios por cuatro modalidades pasó en `ubuntu22`. En un recorte vial de 400 × 500 celdas que conserva los 6.002 controles archivados, los campos comparados coincidieron entre modalidades. La nueva instrumentación distingue el envío superficial, las descargas por infraestructura entre ranks y el tiempo dedicado a comunicación. El comparador conserva el rechazo de las ejecuciones viales históricas con fuentes diferentes.

La prueba de un atajo para controles secos no mostró una mejora repetible y se descartó. Se mantiene la partición uniforme por filas. Docker Compose tiene configuración validada, pero falta reconstruir y ejecutar las imágenes finales. La prueba en tres VM independientes requiere dos VM adicionales autorizadas.

## Hallazgos H01–H09

| ID | Estado | Archivos y evidencia | Limitación |
|---|---|---|---|
| H01 | Resuelto | `engine/include/urban.hpp`, `scripts/prepare_urban.py`, `edge_contract.py`. 48 rechazos antes del primer frame, más piloto y recorte. | El contrato válido es un grafo simple; las multiaristas no se admiten. |
| H02 | Resuelto para ejecuciones nativas nuevas | `engine/Makefile`, `simulate.cpp`, `backend/{deployment,simulations,performance}.py`. `integration.py` verificó fuente común, binarios por modalidad distintos, diferencias de fuente y bibliotecas, y referencia inválida. | Lo no registrado en resultados antiguos no se reconstruye. La misma familia todavía no está ejecutada en Compose. |
| H03 | Optimización descartada por falta de beneficio | `validation/parallel_final/benchmark.py`, `benchmark.json`. Candidato de secos con diferencias de campos iguales a cero, sin mejora consistente. | Los barridos principales y la organización OpenMP siguen siendo candidatos para una campaña de perfilado posterior. |
| H04 | Pendiente de despliegue | `backend/deployment.py`, `docker/compute.Dockerfile`, `docs/despliegue.md`. `docker compose config --quiet` pasó. La consulta de Master devolvió `service "master" is not running`. | Reconstrucción no iniciada; no hay tres VM accesibles. |
| H05 | Mejorado | `backend/{simulations,performance}.py`, `benchmark-affinity.json`, `integration.py`. Cortes, afinidad observada y bloques efectivos quedan registrados. Se probó el corte explícito 1/2. | No hay evidencia para adoptar otra partición por defecto. |
| H06 | Mejorado | `simulate.cpp`, `urban.hpp`, `stormwater.hpp` y `controlled.json`. Desglose local versionado, oráculos de transferencia y validación de fases. | El reporte no cubre cada operación, ni mide bytes o espera del sistema operativo. |
| H07 | Mejorado y comprobado en navegador | `frontend/src/{simulation,performance}.tsx`, `browser-*.txt`. Histórico territorial y vial, drenaje, alcantarillado, tiempos, RSS, reducción negativa y comparabilidad. | No se recorrieron de nuevo todos los flujos del visor ni todos los estados legados posibles. |
| H08 | Resuelto para resultados nuevos | `backend/{simulations,performance}.py`, `integration.py`. Nombres auxiliares distintos con el mismo contrato y cuatro modalidades comparables; política de cortes explícitos orientativa. | Los cortes no identificados históricamente siguen sin atestación. |
| H09 | Resuelto | `backend/simulations.py`, `frontend/src/results.tsx`, `browser-almacenamiento.txt`. El catálogo real conserva seis corridas y `.urban` se informa por separado. | Se verificó el inventario, sin intentar un borrado sobre el catálogo del usuario. |

## Correctitud y decisión sobre duplicados

`CHACO-URBAN-1` tiene un enlace por par de controles viales sin orientación, un contacto por par tipado control vial–celda y una apertura por cara residual. El generador ya usa una asignación de fragmentos por celda y control; las caras se indexan por par canónico. La red archivada utilizada contiene 17.304 contactos y 6.813 enlaces sin pares repetidos. No se identificó una necesidad científica de representar dos coeficientes para el mismo par. Por eso se valida la topología completa en rank 0 antes del primer reparto de la red. Las filas repetidas se rechazan con el tipo y los extremos del par, aunque los coeficientes u orientación sean distintos. No se fusionan conductancias ni se cambian tolerancias.

El caso antiguo de 90 y 45 m² queda rechazado en las cuatro modalidades. El contacto válido de 90 m² sigue transfiriendo 0,05 m³. Los scripts probaron pares locales y remotos, orden invertido, NoData, área residual nula, mezcla, capacidad compartida y recaptación. `check_urban.py --pilot` comparó 100 segmentos con un error máximo de 8,743 × 10⁻¹⁵ m. El recorte usó la red archivada con las caras residuales interiores al recorte. El residuo máximo global o por fuente registrado en el benchmark final con afinidad fue 6,44 × 10⁻⁹ m³. No hubo diferencias en los campos matriciales comparados del recorte.

| Escenario | Secuencial 1×1 | OpenMP 1×2 | OpenMPI 3×1 | Híbrida 2×2 | Oráculo sintético |
|---|---|---|---|---|---|
| Inundación territorial | Pasa | Pasa | Pasa | Pasa | 0,25 m³ superficiales; lluvia de serranía y seco |
| Inundación vial | Pasa | Pasa | Pasa | Pasa | 0,125 m³ vía–vía y 0,05 m³ terreno–calle |
| Drenaje territorial | Pasa | Pasa | Pasa | Pasa | 0,25 m³, descarga interna o externa; cuatro fuentes |
| Alcantarillado pluvial | Pasa | Pasa | Pasa | Pasa | 0,20 m³ captados y depositados; retorno y recaptación |

Estas pruebas fueron nativas. `controlled.json` contiene nueve casos por modalidad con balances y comparaciones matriciales. `integration.json` registra además las publicaciones pequeñas de FastAPI para las dos intervenciones. Se ejecutaron `make -C engine check`, `check_urban.py --pilot`, `check_drainage.py` y la parte hidráulica de `check_stormwater.py`. Esta última ahora usa 2×2 en híbrida y conserva MPI 3×1 para el caso con tres propietarios.

## Identidad científica, construcción y experimento

- La fuente toma el SHA-256 del inventario ordenado de `src/simulate.cpp`, `include/runoff.hpp`, `include/urban.hpp` e `include/stormwater.hpp`. Se registran también los cuatro digests individuales. El motor probado se identifica como `1edc10a857dd4882f70ab4922ade219739de6de37cdc55779fd07eafacc915ef`. El único identificador científico no es el commit.
- `--build-info` informa fuente, compilador, flags comunes, flags de variante, revisión OpenMP y versión MPI de compilación cuando corresponden. FastAPI añade ejecutable, hash binario y digests de bibliotecas enlazadas. Rechaza el ejecutable seleccionado si su fuente no coincide con la instalada. Verifica la identidad emitida en `timing.csv`. Para una comparación controlada comprueba el inventario común, sin exigir que secuencial, OpenMP y MPI tengan los mismos bytes. Los participantes del mismo lanzamiento distribuido sí deben coincidir en binario MPI y bibliotecas.
- La firma de trabajo separa modelo, terreno, red, máscaras, geometría, opciones y perfil, contrato temporal e intervención. El contrato de intervención se identifica con el hash de los tokens del archivo enviado al motor. Cambiar el nombre del plan no cambia esos tokens. El orden de los tokens se conserva: no se presume equivalente otro orden numérico. El hash de la red vial archivada se verifica antes del lanzamiento.
- El registro experimental identifica política de partición, `urban_blocks`, bloques observados, política de afinidad, recursos, inventario de hosts y arranque, perfil y alcance de cronometraje. Los cortes pueden cambiar con la cantidad de ranks. Una política distinta con el mismo trabajo produce una comparación orientativa; una fuente, perfil, modelo o intervención diferente produce incompatibilidad. No se migraron metadatos históricos.
- Se mantienen `Tseq/Tpar`, `100 × speedup/P` y `100 × (1−Tpar/Tseq)`. Las pruebas incluyen tiempos inválidos y referencias inválidas, reducción negativa y eficiencia superior al 100 %. Los escenarios territorial, vial, drenaje y alcantarillado necesitan referencias equivalentes propias. El comparador sigue rechazando `0021a7` frente a `81e55c` y `5f0c3b` por su fuente.

## Instrumentación y Procesamiento

`windows-max-v1` conserva las ventanas: el núcleo es la suma de los máximos de cada ventana coordinada, sin snapshots; el total instrumentado es el máximo del lapso del motor antes de la publicación final de métricas y `MPI_Finalize`. El tiempo de FastAPI incluye preparación, lanzamiento, espera y publicación. Los tiempos locales `rank-phases-v2` no se suman entre ranks.

El desglose separa carga del terreno, preparación con reparto, cálculo local, comunicación superficial, colectivas de indicadores por paso, captación y descarga local, colectivas de infraestructura, reunión de resultados y escritura. La comunicación de flujos confirmados forma parte de la comunicación superficial; no se suma otra vez. `compute_s` se calcula descontando la comunicación superficial, la fase de intervención y las colectivas de indicadores. Conserva los indicadores locales. Las salidas viales ahora aportan a reunión y escritura, que aún incluyen trabajo auxiliar de preparación y estadísticas según la fase. El desglose no es una partición exhaustiva del tiempo del motor. `collector-apply-v2` acota ambos máximos del colector a `apply` y deja las colectivas de `observe` en indicadores. Un temporizador en un intercambio o colectiva puede incluir espera; no es una medida de transmisión pura.

Las transferencias se cuentan en el donante. El contador superficial es bruto y puede volver a contar un retorno. El de infraestructura sólo acumula volumen descargado a un receptor interno de otro propietario; no incluye captación local o salida exterior. En el caso F, MPI registró 0,20 m³ remotos y 2×2 registró 0,11087 m³ remotos de 0,20 m³ captados; el resto lo captó el propietario del receptor. En F-return los 0,0000625 m³ de retorno superficial y 0,1000625 m³ de descarga distribuida son medidas distintas. El cero histórico de `8cdd44` sigue siendo cero. El tráfico computacional en bytes figura como «No medido».

En navegador se comprobó la tabla con roles, ranks, hosts, bloques, controles, hilos, pasos, comunicación y las dos transferencias. Se comprobó `No aplica` en casos sin intercambio, el cero de MPI y tiempos pequeños en notación científica. El cuadro de comparación mostró alcantarillado y la reducción negativa sintética, así como 2,1707× para el MPI territorial histórico. El administrador del catálogo aislado mostró «Datos compartidos de la red vial». La consulta directa al catálogo del usuario confirmó 5.672.960 bytes compartidos y ninguna entrada desconocida. No se cambiaron las reglas de eliminación, cuota o reserva. RSS se informa en KiB por proceso, con rank 0 identificado como principal. No hay un pico agregado simultáneo.

## Rendimiento, balance y comunicación

Se midieron tres repeticiones por configuración con GCC 11.4.0 y OpenMPI 4.1.2, sin corridas simultáneas. El recorte de 90 s usó 400 × 500 celdas, 60 mm/h, terreno inicialmente seco, borde cerrado, 93 subpasos y salida CLI final-only con fuente, indicadores temporales, tránsito y vectores. No equivale al dominio operativo ni a un perfil productivo de igual nombre.

El experimento pareado `benchmark.json` comparó el motor corregido con un candidato que limpia de forma contigua los flujos salientes secos después de lluvia y evita observar controles con volumen anterior y actualizado iguales a cero. La confirmación de entradas seguía activa, incluidas las remotas. No hubo diferencias de campos, pero las medianas del núcleo fueron 1,336→2,293 s en secuencial, 1,353→1,590 s en OpenMP, 0,882→0,811 s en MPI y 2,427→1,859 s en híbrida. Los rangos y la variación no respaldan un beneficio general ni atribuyen el cambio a la caché. El candidato no entró en producción. No se incorporaron una frontera activa dispersa, región OpenMP persistente ni cambios de protocolo: no se demostró su beneficio ni se justificó su riesgo para los estados de los vecinos.

Medición preliminar aparte, con la **familia final** y la política de afinidad local del servicio (`benchmark-affinity.json`). Núcleo: mediana y rango en s; motor: mediana en s. El RSS es el mayor pico individual observado entre repeticiones y ranks.

| Modo | Núcleo | Motor | Speedup núcleo | Eficiencia | Reducción | RSS KiB |
|---|---:|---:|---:|---:|---:|---:|
| Secuencial 1×1 | 2,228 (1,745–2,833) | 2,442 | 1,000× | 100,00 % | 0,00 % | 98.024 |
| OpenMP 1×2 | 1,351 (1,344–1,732) | 1,843 | 1,649× | 82,47 % | 39,37 % | 98.180 |
| OpenMPI 3×1 | 1,615 (1,483–2,351) | 1,890 | 1,380× | 46,00 % | 27,53 % | 57.244 |
| Híbrida 2×2 | 2,323 (1,861–2,365) | 2,544 | 0,959× | 23,98 % | −4,24 % | 72.468 |

MPI observó CPU `0`, `1` y `2` por rank; híbrida, `0;1` y `2;3`. La afinidad inicial no implica exclusividad de las vCPU. El JSON contiene trabajo y tiempos locales por rank, incluidos intercambio, colectivas y fases de salida. No se atribuye la diferencia entre campañas con/sin afinidad a una única causa. Se mantuvieron los buffers y las comunicaciones necesarias. No se cambió la frecuencia de los indicadores. Se conserva la partición uniforme por filas: el experimento anterior por cuantiles de calles fue peor y no se promovió a valor predeterminado. El corte explícito de integración verificó el registro, no una mejora. No se ensayaron todas las configuraciones opcionales.

## Despliegue, almacenamiento y pendientes académicos

`docker compose config --quiet` pasó. Master y frontend estaban detenidos; los dos Workers antiguos estaban sanos. Las imágenes históricas reportan 161.353.702 bytes de cómputo y 21.313.512 bytes de frontend; el inventario global mostró 10,18 GB de imágenes y 5,161 GB de caché. Los tamaños finales no incluyen capas de compilación, descargas, temporales o coexistencia. No se pudo certificar una reconstrucción dentro del margen. Para planificar, reservar al menos 2 GiB adicionales **sobre** la reserva de seguridad como margen inicial, no como mínimo medido; el requisito real de una compilación en frío debe comprobarse en el volumen de BuildKit. Los comandos coordinados y comprobaciones están en [despliegue](docs/despliegue.md#imágenes-y-actualización-coordinada-del-motor). No hubo reconstrucción, sustitución de contenedores ni limpieza Docker.

La VM accesible es `ubuntu22`, con cuatro vCPU. No había destinos independientes autorizados para probar SSH y MPI entre VM. El lanzamiento `multi-vm` ahora verifica huellas de arranque distintas; falta ejecutar los oráculos C y F entre tres VM con red privada, hostnames, transporte, datos de Rank 0 y ejecutables compatibles. Compose histórico acredita trabajo distribuido entre contenedores de un solo invitado, no tres VM.

El almacenamiento se consultó antes de las pruebas: 2.704.375.808 bytes libres en la consulta de plataforma, 2.147.483.648 de reserva y 556.892.160 utilizables. La última consulta física tras retirar temporales propios dio 2.696.572.928 bytes libres, aproximadamente 524 MiB sobre la reserva. Cuota: 8.589.934.592 bytes; uso lógico: 5.849.852.320. Se conservaron `d627b6`, `099286`, `8cdd44`, `0021a7`, `81e55c` y `5f0c3b` con sus metadatos. No hubo nuevas corridas de dominio completo ni cambios en la cuota.

Se satisfacen la equivalencia y la conservación en la matriz nativa sintética, la prueba con red real recortada, la huella por rank, la instrumentación y la comprobación de arranque con `scripts/dev.sh` en catálogo separado. Falta medir el dominio completo final y desplegar las imágenes finales. Para la campaña completa, estime en la UI el perfil `performance` para un par vial final secuencial/paralelo con las mismas entradas. Para comprobar el alcantarillado sobre terreno real use `alternatives` y estime el espacio de referencia e intervención antes de generar la evaluación; compare sólo corridas con el mismo contrato y perfil. Ejecutar una corrida por vez, sin sobresuscripción. Los tiempos publicados aquí no se extrapolan a Yacuiba completo.

## Reproducción

Desde la raíz del repositorio. Los scripts CLI usan temporales pequeños y conservan únicamente la evidencia JSON si se redirige su salida.

```bash
make -C engine -j3 simulators
make -C engine check
export OPENBLAS_NUM_THREADS=1 TMPDIR=/tmp/opencode PYTHONPATH=.
.venv/bin/python -B validation/parallel_audit/edge_contract.py
.venv/bin/python -B validation/parallel_audit/controlled.py
.venv/bin/python -B scripts/check_urban.py --pilot
.venv/bin/python -B scripts/check_drainage.py
PYTHONPATH=scripts:. .venv/bin/python -B -c 'from pathlib import Path; from tempfile import TemporaryDirectory; from check_stormwater import hydraulic; t=TemporaryDirectory(); hydraulic(Path(t.name)); t.cleanup()'
.venv/bin/python -B validation/parallel_final/benchmark.py --dry-experiment
CHACOFLOOD_LOCAL_CPUS=0,1,2,3 .venv/bin/python -B validation/parallel_final/benchmark.py
stage=$(mktemp -d /tmp/opencode/chaco-final-XXXXXX)
.venv/bin/python -B validation/parallel_final/integration.py "$stage"
CHACOFLOOD_RESULTS="$stage/catalog" BACKEND_PORT=8391 FRONTEND_PORT=8392 ./scripts/dev.sh
```

En el último paso, abrir Procesamiento en `http://127.0.0.1:8392` y seleccionar las corridas de prueba por nombre. Para los guardados, usar sólo el catálogo nativo existente. El directorio temporal nuevo se puede retirar después de cerrar la instancia aislada. Evidencias: [`validation/parallel_final/`](validation/parallel_final/). Los JSON y logs originales de la auditoría permanecen disponibles para distinguir línea base histórica y motor final.
