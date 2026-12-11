# Procesamiento paralelo

| Modalidad validada | Procesos × hilos | Contenedores de cálculo |
|---|---:|---|
| Secuencial | 1×1 | Master |
| OpenMP | 1×2 | Master |
| OpenMPI | 3×1 | Master, Worker 1 y Worker 2 |
| Híbrida | 2×2 | Master y Worker 1 |

## Secuencial y memoria compartida

`simulate` recorre el dominio con un proceso y un hilo. Evalúa lluvia y disponibilidad, calcula y limita las salidas por donante y actualiza el estado a partir de transferencias confirmadas. El modo vial recorre también los controles de calle y los contactos. Esta modalidad es la referencia de campos, balances y tiempos para el mismo trabajo.

`simulate-omp` compila el mismo árbol con `-fopenmp`. [`runoff.hpp`](../engine/include/runoff.hpp) distribuye disponibilidad y lluvia, cálculo limitado, confirmación y observación. [`urban.hpp`](../engine/include/urban.hpp) distribuye la preparación de estados y mezcla, el cálculo de arcos de salida y la actualización por control. El índice de cada bucle y sus temporales locales son privados; los arreglos de estado, flujos y geometría son compartidos por los hilos del rank. Cada iteración escribe en su propio control o arco saliente. La confirmación lee salidas ya calculadas; no suma concurrentemente sobre el estado de un vecino. La barrera implícita de cada `parallel for` completa la fase y sus reducciones antes de pasar a la siguiente.

Directivas del motor territorial (lluvia y confirmación con procedencia):

```cpp
#pragma omp parallel for schedule(static) reduction(+:gross[:3],losses[:3])
#pragma omp parallel for schedule(static) reduction(+:escaped[:4]) reduction(max:error,relative,invalid)
```

`schedule(static)` reparte índices, no carga medida. Las reducciones crean acumuladores privados y combinan sumas o máximos, en lugar de actualizar un mismo escalar desde todos los hilos. El motor vial reduce, entre otros, volúmenes transferidos y longitud mojada; el colector paraleliza por grupo independiente cuando hay al menos cuatro grupos locales. El drenaje territorial recorre sus donantes locales en serie. `omp_set_dynamic(0)` y `omp_set_num_threads` fijan el equipo solicitado; `parallel` y `single` registran los hilos observados.

## OpenMPI y descomposición del dominio

Cada rank es un proceso con espacio de memoria independiente. Rank 0 lee el terreno y contratos, reparte entradas, calcula su propio bloque y consolida salidas. Los bloques contiguos de la partición uniforme se calculan por cociente y resto: con `F` filas y `P` ranks, cada uno recibe `F/P` filas enteras y los primeros `F mod P` reciben una más. Para 1.226 filas, 1.452 columnas y 1.780.152 celdas de 30 m:

| Participante | Índices de fila (base cero) | Filas | Celdas |
|---|---|---:|---:|
| Master | 0–408 | 409 | 593.868 |
| Worker 1 | 409–817 | 409 | 593.868 |
| Worker 2 | 818–1.225 | 408 | 592.416 |

```text
Master [0..408] <-- halos 408 / 409 --> Worker 1 [409..817] <-- halos 817 / 818 --> Worker 2 [818..1225]
```

Las celdas residuales pertenecen al dueño de su fila; cada segmento o intersección pertenece al rank de su fila de ancla. Un fantasma guarda información necesaria de un control remoto, sin autoridad para actualizarlo. La red archivada tiene 6.002 controles viales; en el reparto uniforme 3×1 sus anclas están en el bloque central. Las filas explican el tamaño territorial, no el costo de arcos, humedad, mezcla, escritura o espera. En el recorte, equilibrar solo controles viales por cuantiles empeoró la mediana MPI de 0,773 a 1,573 s con los campos iguales. El corte explícito sirvió para validación; no se demostró beneficio para sustituir la partición uniforme. Véanse el [experimento](../AUDITORIA_FINAL_PROCESAMIENTO.md#16-balance-de-carga) y la [medición del despliegue](../DESPLIEGUE_FINAL.md#correctitud-y-trabajo-distribuido).

### Canales de comunicación

| Canal | Función real |
|---|---|
| HTTP | Navegador, Nginx y FastAPI para configurar trabajos, consultar estado y recuperar productos. |
| SSH | Lanzamiento e inventario remotos en la red interna. No transporta los halos computacionales. |
| MPI | Reparto, intercambios entre vecinos, reducciones de indicadores/intervenciones y reunión de campos. |
| Archivos | Master monta insumos y catálogo. Rank 0 lee y escribe archivos; los Workers no montan los resultados. |

- Territorio: `MpiHalos::exchange` usa dos `MPI_Sendrecv` por intercambio de filas superior/inferior. La elevación se intercambia en preparación. Por paso se comparte disponibilidad y luego los volúmenes que el donante confirmó, con fracciones de procedencia si están activas. Un borde físico o NoData no equivale a un halo.
- Vial: [`urban.hpp`](../engine/include/urban.hpp) negocia pares de arcos remotos con `MPI_Sendrecv`; un contacto puede enlazar ranks no contiguos. Por subpaso hay un intercambio disperso de estados/carga y mezcla, y otro de flujos confirmados. Usa `MPI_Irecv`, `MPI_Isend` y `MPI_Waitall` para completar los buffers antes de consumirlos. Solo el dueño limita y debita cada salida; el dueño del receptor acredita el flujo confirmado una vez. No se reenvía lo recién recibido durante el mismo paso superficial. El contrato de grafo simple evita pares hidráulicos ambiguos.
- Colectivas de [`simulate.cpp`](../engine/src/simulate.cpp) y el motor vial: `MPI_Scatterv` reparte bloques desiguales; `MPI_Bcast` difunde contratos/topología; `MPI_Allreduce` comparte mínimos (paso vial) o sumas necesarias para decisiones comunes. `MPI_Reduce` consolida sumas y máximos, por ejemplo indicadores y tiempos de pared de cada ventana; `MPI_Gatherv` reúne grillas y `MPI_Gather` reúne registros de ranks y afinidad. `MPI_Barrier` sincroniza el inicio de ventanas instrumentadas. No todas las colectivas ocurren en todos los pasos o perfiles.

Un mensaje es una operación de intercambio, los bytes describen datos de comunicación y los m³ describen agua del modelo. Hay halos activos aunque el contador superficial registre 0 m³. Los contadores de agua son brutos y un retorno posterior puede volver a cruzar. La red general observada por Docker no discrimina MPI, SSH y HTTP; no mide ancho de banda MPI.

## Drenaje y alcantarillado entre ranks

El drenaje territorial difunde su contrato. Cada dueño suma el agua disponible de sus celdas donantes después del paso superficial. `MPI_Allreduce` da la disponibilidad común y, si hay agua, combina los débitos ya limitados y sus fuentes. Solo el dueño acredita la descarga interna; una descarga exterior se contabiliza como salida.

En el colector, cada sumidero activo solicita hasta su capacidad individual y la disponibilidad del control. Todos los sumideros del mismo control se agrupan en su rank propietario: su demanda conjunta se acota al volumen disponible. Una `MPI_Allreduce` suma las demandas acotadas y todos aplican el mismo factor de capacidad compartida. Se debita una vez por control y el paquete de volumen más cuatro componentes de procedencia se combina con `MPI_Reduce` hacia el dueño receptor. Solo este rank deposita el paquete. Los fantasmas no debitan ni acreditan, y los indicadores observan el estado posterior; puede haber recaptación en un subpaso posterior.

```text
Master: donantes ────┐   Allreduce de demanda: los tres ranks
Worker 1: donantes ──┼── Reduce de volumen y fuentes ──> Worker 2: receptor
Worker 2: 0 demanda ─┘                                 0,20 m³ depositados una vez
```

En el [caso F de Compose](../validation/deploy_final/controlled.json), el subpaso de 0,25 s y la capacidad de 0,8 m³/s limitaron la captación global a 0,20 m³. Se captó y depositó ese volumen, con procedencia conservada. Es una prueba sintética del protocolo, no una medición de infraestructura construida.

## Modalidad híbrida

`simulate-mpi` también usa OpenMP. En híbrida cada rank comparte su bloque entre hilos y retiene su memoria separada de los demás. `MPI_Init_thread` exige al menos `MPI_THREAD_FUNNELED`; el hilo que inicializa hace las llamadas MPI fuera de regiones paralelas. Los equipos completan sus barridos y reducciones antes de intercambiar. El backend valida ranks, hilos y presupuesto compartido, y lanza con `--nooversubscribe`. Con cuatro vCPU, 2×2 cabe y 3×2 solicitaría seis hilos. Los contenedores no reservan núcleos en exclusiva y más hilos no garantizan menor tiempo: compiten por recursos y siguen sujetos a sincronización e intercambios.
