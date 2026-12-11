# Rendimiento y huella de memoria

## Dominio completo en Compose

Ocho ejecuciones en serie, una por configuración y modelo, no promedios ni medianas. VM de 4 vCPU y 7,76 GiB. Dominio Yacuiba de 1.226 × 1.452 celdas de 30 m; lluvia urbana de 60 mm/h por 10 min, evento de 30 min, pérdidas del 20 %, inicio seco, borde libre, paso solicitado de 15 s y perfil `performance`. Se guardó el estado final sin las capas temporales y de procedencia del perfil completo. Las cifras se contrastaron con [`campaign.json`](../validation/deploy_final/campaign.json) y [el informe de despliegue](../DESPLIEGUE_FINAL.md#campaña-de-dominio-completo).

### Modelo territorial

| Modalidad | Núcleo (s) | Motor (s) | Speedup | Eficiencia | Reducción | RSS (KiB) |
|---|---:|---:|---:|---:|---:|---:|
| Secuencial 1×1 | 6,980 | 8,272 | 1,000× | 100,00 % | 0,00 % | 215.716 |
| OpenMP 1×2 | 4,216 | 4,376 | 1,656× | 82,78 % | 39,60 % | 239.364 |
| OpenMPI 3×1 | 6,354 | 7,604 | 1,098× | 36,62 % | 8,97 % | 114.872 |
| Híbrida 2×2 | 5,670 | 5,806 | 1,231× | 30,78 % | 18,77 % | 142.368 |

### Modelo vial

| Modalidad | Núcleo (s) | Motor (s) | Speedup | Eficiencia | Reducción | RSS (KiB) |
|---|---:|---:|---:|---:|---:|---:|
| Secuencial 1×1 | 203,520 | 205,324 | 1,000× | 100,00 % | 0,00 % | 555.060 |
| OpenMP 1×2 | 108,201 | 109,027 | 1,881× | 94,05 % | 46,83 % | 555.344 |
| OpenMPI 3×1 | 108,332 | 109,095 | 1,879× | 62,62 % | 46,77 % | 235.916 |
| Híbrida 2×2 | 113,594 | 114,966 | 1,792× | 44,79 % | 44,19 % | 321.016 |

`Speedup = T_secuencial / T_paralelo`; `Eficiencia = Speedup / recursos × 100`; `Reducción = (1 − T_paralelo / T_secuencial) × 100`. Los recursos son ranks por hilos; las métricas de las tablas usan tiempos de núcleo sin redondear, con referencia del mismo modelo. El comparador rechaza perfiles, versiones científicas o escenarios incompatibles; la etiqueta «Controlada» no implica exclusividad de CPU ni variabilidad caracterizada.

El núcleo incluye integración, indicadores y comunicación asociada, sin instantáneas. `windows-max-v1` suma máximos de ventanas de cálculo coordinadas, no tiempos de ranks concurrentes. El total del motor incluye carga, reparto, preparación y consolidación/escritura científica, hasta antes de la publicación final de la instrumentación y `MPI_Finalize`. FastAPI mide además preparación del trabajo, lanzamiento, espera y posprocesamiento. El tiempo medido en una operación de comunicación puede incluir espera.

OpenMP dio el menor tiempo observado en ambos modelos; en vial, OpenMP y OpenMPI quedaron casi empatados en esta muestra. El vial realizó 1.845 subpasos frente a 120 pasos territoriales. Comunicación, barreras y competencia entre procesos e hilos por las 4 vCPU afectan la ejecución, pero estas muestras no aíslan la contribución de cada costo ni demuestran una ventaja estadística. Híbrida no es necesariamente más rápida.

## Recorte y resultados previos

El recorte nativo de 400 × 500 celdas del cierre conservó los 6.002 controles viales y simuló 90 s con borde cerrado, análisis activos y salida final CLI. Con afinidad local se midieron tres repeticiones por configuración: medianas de núcleo de 2,228 / 1,351 / 1,615 / 2,323 s para secuencial, OpenMP, OpenMPI e híbrida. El [registro del recorte](../validation/parallel_final/benchmark-affinity.json) y el [informe nativo](../CIERRE_TECNICO_PROCESAMIENTO.md#rendimiento-balance-y-comunicación) incluyen rangos y otros experimentos. No se mezclan con el perfil y la campaña final de dominio completo.

## Memoria y disco

El motor toma `getrusage(RUSAGE_SELF).ru_maxrss` por rank en Linux después de las fases principales; 1 KiB son 1.024 bytes. Incluye memoria residente del proceso y sus hilos, no FastAPI, el navegador ni el lanzador. Cada cifra de RSS de las tablas es el **mayor pico individual** de la corrida; el JSON conserva valores por rank. Sumar picos de procesos distintos no produce el pico simultáneo real.

El [inventario inicial](../AUDITORIA_FINAL_PROCESAMIENTO.md#19-huella-de-memoria) de guardados `complete` anotó estos valores en KiB:

| Modelo | Secuencial | OpenMP | OpenMPI: ranks 0 / 1 / 2 |
|---|---:|---:|---:|
| Territorial | 446.884 | 447.168 | 196.352 / 145.812 / 145.280 |
| Vial | 778.428 | 778.580 | 323.072 / 266.528 / 259.764 |

En el cierre del recorte, los mayores picos individuales fueron 98.024 / 98.180 / 57.244 / 72.468 KiB en el orden de modalidades anterior. No se extrapolan al dominio completo. Entre el inventario inicial y la campaña final cambian compilación y perfil; conservar menos cuadros y análisis cambia memoria y archivos. Las diferencias no se atribuyen a una sola optimización.

`docker stats` muestra memoria del contenedor en cada muestra, incluidos procesos auxiliares, no el RSS individual. `free -h` o `htop` muestran la memoria instantánea de la VM, que incluye otros servicios y caché. Los bytes de resultados en disco son otra cuenta. El [informe final](../DESPLIEGUE_FINAL.md#construcción-y-reproducción) registró 3.327.265.002 bytes de uso lógico sobre cuota de 8 GiB e inventario de 13 corridas en aquella fecha; no describe qué corridas hay en otro catálogo o instalación. Véase [la monitorización de terminal](despliegue.md#monitorización-desde-el-host).
