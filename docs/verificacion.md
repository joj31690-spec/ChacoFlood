# Comprobaciones y rendimiento

## Pruebas reproducibles

Con los [requisitos nativos](../README.md#ejecución-nativa) y desde la raíz:

```bash
make -C engine simulators check check-mpi check-simulation
.venv/bin/python -m unittest -v scripts.check_results scripts.check_alternatives
.venv/bin/python -m scripts.check_analysis
.venv/bin/python -m scripts.check_drainage
```

`check` compara secuencial y OpenMP en casos pequeños; `check-mpi` comprueba el transporte nativo; `check-simulation` compara estados entre modalidades. Los scripts de análisis y drenaje comprueban balances, procedencia, drenaje limitado y transferencias con donantes o receptores en distintos bloques. Los scripts también permiten pruebas sobre ANADEM con `--full`; prepare los datos antes y ejecute solo la comprobación requerida:

```bash
.venv/bin/python -m scripts.check_simulation --full
.venv/bin/python -m scripts.check_analysis --full
.venv/bin/python -m scripts.check_drainage --full
.venv/bin/python scripts/review_domain.py
```

En Compose, con Master y ambos Workers sanos y cuatro CPU elegibles:

```bash
docker compose exec master python -m scripts.check_docker
```

El script comprueba `3 × 1` en Master y ambos Workers y `2 × 2` en Master y Worker 1. Ejecuta casos sintéticos acotados de hidráulica, análisis y drenaje frente a secuencial y OpenMP; no necesita un catálogo previo. Para verificar el arranque de una copia nueva, use un proyecto Compose y directorios aislados, compruebe `/api/health` y genere y recupere un resultado de prueba después de `down` y `up`. No mezcle ese catálogo con uno existente.

El [informe inicial](../VALIDACION_TECNICA.md), [Simulador](../SIMULADOR.md#comprobaciones-de-la-ampliación) y [Drenaje](../DRENAJE.md#comprobaciones) registran los ensayos nativos históricos con parámetros y tolerancias. Comprueban conservación y concordancia numérica, no predicción de un evento real.

## Alcance de la verificación de publicación anterior

En una copia aislada se compiló el motor nativo y se construyó la imagen del frontend sin caché de pasos. Se regeneró la grilla desde el recorte oficial conservado: los metadatos y el GeoTIFF de elevación coincidieron byte a byte con la referencia local. OpenTopography respondió a una petición por rango, pero la descarga completa de la ventana no se acreditó en esta pasada.

En Compose se usó un proyecto separado, con frontend recién construido, fuentes de FastAPI de la copia e imagen computacional ya disponible. Arrancaron los cuatro servicios con el catálogo vacío. FastAPI ejecutó un caso ANADEM de dos minutos con un rank en cada nodo y recuperó el resultado tras detener y recrear los servicios. Pasaron `scripts.check_docker` y las 17 pruebas de catálogo y alternativas con la configuración versionada. Para la corrida de persistencia, se redujo la reserva de disco solo en la configuración de prueba. La construcción de cómputo sin caché no se completó durante la comprobación; el registro de esta pasada no acredita una instalación íntegra desde cero.

## Interpretación de tiempos y memoria

- **Núcleo**: pasos de integración y comunicación asociada, sin exportación de instantáneas. En MPI el máximo de los ranks por ventana se suma sobre ventanas sucesivas; sumar tiempos de ranks concurrentes no da tiempo de pared.
- **Total instrumentado**: carga, preparación, cálculo, comunicación y escritura científica, medidos desde después de `MPI_Init_thread` y antes de `MPI_Finalize` en MPI. No incluye el lanzador ni la escritura de metadatos de instrumentación. El tiempo de FastAPI incluye además preparación, lanzamiento y construcción del resultado para el visor.
- **Speedup y eficiencia**: con tiempo secuencial $T_1$, tiempo comparable $T_p$ y $p$ recursos efectivos, $S=T_1/T_p$, eficiencia $100S/p$ y reducción $100(1-T_p/T_1)$. Compare el mismo alcance y verifique terreno, escenario, análisis, guardados y entorno. El visor mantiene tiempos absolutos si no puede verificar la comparabilidad.
- **Distribución y memoria**: `ranks.csv` registra host, bloque de filas, hilos, fases, halos y transferencias de agua, además de RSS máximo por proceso. La transferencia en m³ no mide tráfico de red en bytes. Ni el máximo ni la suma de máximos por rank representan el pico simultáneo de memoria MPI.

Como referencias preliminares de la etapa nativa, un ensayo secuencial ANADEM sin guardados intermedios registró 212.076 KiB de RSS y 4,93 s de pared. Otro, con todos los análisis y cuatro instantes, registró 445.220 KiB y 22,32 s. [Simulador](../SIMULADOR.md) identifica los escenarios y el alcance. No son corridas comparables entre sí. Consulte la [campaña final de dominio completo](validacion-rendimiento.md) y la [correctitud matemática](correctitud-matematica.md). No se ensayaron máquinas independientes.
