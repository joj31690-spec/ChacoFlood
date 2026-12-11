# ChacoFlood: despliegue final

Este informe conserva el inventario y la campaña del despliegue final. Para operar las imágenes instaladas, use [la guía de arranque](docs/despliegue.md#arranque-y-salud). El cierre verificó el catálogo montado en ese momento (tres corridas históricas) y [registró `docker stats`](validation/deploy_final/docker-stats.txt); no repitió esta campaña.

## Plataforma

Docker Compose quedó activo en `http://127.0.0.1:8080` sobre `ubuntu22`. Los cuatro servicios pasaron sus comprobaciones de salud: Nginx sirve el frontend y reenvía la API a FastAPI en `master`; `master`, `worker1` y `worker2` son tres nodos de cómputo en contenedores de **una sola VM**. Los Workers se comunican con Master mediante OpenMPI y el transporte SSH interno; Rank 0 lee las entradas y reúne las salidas. La VM tiene 4 vCPU y 7,76 GiB de RAM. Los contenedores ven CPU 0–3 y comparten el presupuesto de cuatro hilos de cálculo. No se solicitó sobresuscripción ni se midió exclusividad de CPU.

Los tres nodos usan la imagen de cómputo `sha256:f2a242907b8c87fc8a4adfbd64855251c115c5d84ff63be80d07cae39cfb599a`. La imagen de frontend es `sha256:4717833bac2017634c6dc98353902bd43683303e8e55724a6d7d756306e6ea14`. El compilador es GCC 12.2.0; el runtime es OpenMPI 4.1.4; `_OPENMP=201511` en los ejecutables paralelos. Las tres variantes tienen digest científico `1edc10a857dd4882f70ab4922ade219739de6de37cdc55779fd07eafacc915ef`. Sus SHA-256 son:

| Ejecutable | SHA-256 |
|---|---|
| `simulate` | `680f582a17c6218645db28331cf2ed7aa4074cf1551ca3799d8e8ba633a6fe73` |
| `simulate-omp` | `66c946fa7b0d45a19178532c40c484f3f3e030d59801252b77889c1189e7d692` |
| `simulate-mpi` | `7c1c74d3a8b14188acff5b5b80c335edb0f0c2f5de2ee058638b3bc8cd7286e5` |

La ruta MPI y los digests de bibliotecas enlazadas coinciden entre participantes. El mismo identificador de arranque confirma que comparten la VM. Véanse [`nodes.jsonl`](validation/deploy_final/nodes.jsonl), [`build.txt`](validation/deploy_final/build.txt) y [`containers.txt`](validation/deploy_final/containers.txt). No se modificaron los modelos hidráulicos. La opción `multi-vm` sigue descrita en [despliegue](docs/despliegue.md#hosts-independientes-preparación-pendiente-de-validación) como ampliación futura, fuera del alcance de esta defensa.

## Correctitud y trabajo distribuido

Los casos C, D, E, F y drenaje de la auditoría se ejecutaron con las imágenes finales. C y F se probaron también con OpenMP e híbrida; los cinco casos compararon los campos con su referencia secuencial. No se repitió la campaña de duplicados. El mayor residuo absoluto de masa global o por fuente de estos casos fue `8,88 × 10⁻¹⁶ m³`.

| Caso | Transferencia superficial MPI 3×1 | Transferencia por infraestructura MPI 3×1 |
|---|---:|---:|
| C: terreno | 0,25 m³ | 0 |
| D: vía–vía | 0,125 m³ | 0 |
| E: terreno–calle | 0,05 m³ | 0 |
| F: colector | 0 | 0,20 m³ |
| Drenaje territorial interno | 0 | 0,25 m³ |

En F, donantes en `master` y `worker1` descargaron al receptor de `worker2` y conservaron la procedencia. En híbrida 2×2 el colector depositó los mismos 0,20 m³, de los que 0,11087 m³ cruzaron de rank; el resto se captó en el rank del receptor. Los volúmenes en m³ no representan tráfico MPI. Los detalles y oráculos están en [`controlled.json`](validation/deploy_final/controlled.json).

En dominio completo, OpenMPI 3×1 asignó los bloques de 409, 409 y 408 filas a `master`, `worker1` y `worker2` con un hilo por proceso. Los tres completaron 120 pasos territoriales y 1.845 subpasos viales. El cálculo local por rank fue 4,429 / 3,787 / 3,848 s en territorial y 86,403 / 90,651 / 83,781 s en vial. Híbrida usó `master` y `worker1`, 613 filas y 2 hilos por rank. MPI 3×1 midió envío superficial cero en ambos escenarios operativos; el corte de híbrida sí cruzó la zona húmeda: 5.518,85 m³ en territorial y 5.778,94 m³ en vial. Son volúmenes brutos dependientes de la partición. Los campos finales coincidieron exactamente en las comparaciones efectuadas y el residuo global máximo fue `6,71 × 10⁻⁸ m³` ([`fields.json`](validation/deploy_final/fields.json)).

## Campaña de dominio completo

Ocho ejecuciones en serie, perfil `performance`, dominio Yacuiba 1.226 × 1.452 celdas de 30 m. Lluvia de 60 mm/h sobre el área urbana durante 10 min, evento de 30 min, pérdidas del 20 %, inicio seco, borde libre, paso solicitado de 15 s. Los escenarios se comparan dentro de cada modelo y con el mismo contrato físico. Se guardó una salida final por corrida, sin las capas temporales y de procedencia del perfil completo. Cada fila es una ejecución, no una mediana. RSS es el mayor pico individual observado, no la suma de ranks.

| Modelo | Modalidad | Núcleo s | Motor s | Speedup núcleo | Eficiencia | Reducción | RSS KiB |
|---|---|---:|---:|---:|---:|---:|---:|
| Territorial | Secuencial 1×1 | 6,980 | 8,272 | 1,000× | 100,00 % | 0,00 % | 215.716 |
| Territorial | OpenMP 1×2 | 4,216 | 4,376 | 1,656× | 82,78 % | 39,60 % | 239.364 |
| Territorial | OpenMPI 3×1 | 6,354 | 7,604 | 1,098× | 36,62 % | 8,97 % | 114.872 |
| Territorial | Híbrida 2×2 | 5,670 | 5,806 | 1,231× | 30,78 % | 18,77 % | 142.368 |
| Vial | Secuencial 1×1 | 203,520 | 205,324 | 1,000× | 100,00 % | 0,00 % | 555.060 |
| Vial | OpenMP 1×2 | 108,201 | 109,027 | 1,881× | 94,05 % | 46,83 % | 555.344 |
| Vial | OpenMPI 3×1 | 108,332 | 109,095 | 1,879× | 62,62 % | 46,77 % | 235.916 |
| Vial | Híbrida 2×2 | 113,594 | 114,966 | 1,792× | 44,79 % | 44,19 % | 321.016 |

El comparador API devolvió «Controlada» para ambos alcances en las ocho corridas dentro de sus grupos. La referencia histórica de perfil completo rechazó la comparación con el territorial final de perfil `performance`. Los tiempos de aplicación, RSS de cada rank, fases, entorno y métricas relativas del motor están en [`campaign.json`](validation/deploy_final/campaign.json). Estos tiempos no proceden del recorte de la etapa anterior.

## Intervenciones

La API de drenaje territorial previsualizó una geometría sobre `d627b6`, con una celda de captación y un receptor distintos. La ejecución hidráulica de drenaje se verificó con el caso controlado, sin lanzar otra corrida territorial de dominio completo.

La referencia vial `585e5a` y un ensayo de alcantarillado `23d3e3` se ejecutaron en dominio completo con perfil `alternatives`, MPI 3×1 y procedencia activa. El planificador devolvió propuestas, pero un solo cuadro no basta para sugerir capacidad. Se eligió una propuesta con perfil enterrado compatible y un receptor en revisión, con capacidad de prueba introducida manualmente de 0,8 m³/s. No es una recomendación de dimensionamiento. Se captaron y depositaron **101,2931 m³**, sin diferencia en la transferencia por fuente. Donante y receptor pertenecían a `worker1`, de modo que el volumen de infraestructura entre ranks fue **0 m³**; la descarga remota ya quedó probada en el caso F. El residuo global del ensayo fue −6,71 × 10⁻⁸ m³ y el mayor residuo absoluto por fuente fue 6,74 × 10⁻⁸ m³. Núcleo: 172,598 s; motor: 173,803 s. Véanse [`intervention.json`](validation/deploy_final/intervention.json) y [`drain-preview.json`](validation/deploy_final/drain-preview.json).

## Comprobaciones del visor

En el frontend de Compose se abrió el diagnóstico y se activó la red vial. Con el histórico `8cdd44` se verificaron profundidad, intensidad, flechas, animación y cambios de instante; los recursos de profundidad, intensidad y vectores devolvieron HTTP 200. Con el resultado vial final `423ee7` se cargaron geometría, cuadro de profundidad vial e indicadores disponibles para su perfil. También se abrió el panel de drenaje territorial, el administrador con el catálogo compartido y Procesamiento con los ranks y el speedup vial 1,8787×. Se comprobó la carga del catálogo de receptores en modo automático, el acceso a la selección manual de sumideros y el resultado publicado del ensayo. No se completó un segundo recorrido desde el editor manual. Los registros de navegador están en `validation/deploy_final/browser-*.txt`. Se comprobó también el arranque nativo con `./scripts/dev.sh` en puertos alternativos y un catálogo temporal independiente.

## Construcción y reproducción

Antes de construir había 4.711.456.768 bytes libres, de los que 2.563.973.120 superaban la reserva de 2 GiB. La construcción de frontend usó `docker compose build frontend` y el lockfile congelado. La construcción en frío de cómputo quedó esperando descargas de Debian y se interrumpió. El método alternativo reutilizó dos capas locales de dependencias, con `requirements.txt` idéntico y `pip check` satisfactorio, y recompiló todo el motor sin red. La imagen de cómputo se aplicó a los tres servicios a la vez. Tras la actualización había 4.473.221.120 bytes libres. No se purgaron recursos de Docker. Se conservan el catálogo vial, los insumos y los tres resultados territoriales; sus SHA de metadatos se verifican con `sha256sum -c validation/deploy_final/historicos.sha256`.

La consulta final registró 4.035.289.088 bytes libres, 1.887.805.440 bytes utilizables por encima de la reserva y 3.327.265.002 bytes de uso lógico sobre la cuota de 8 GiB. Quedaron 13 corridas completas: tres históricas, ocho ligeras de rendimiento y dos del ensayo de alcantarillado. El catálogo compartido ocupa 5.672.960 bytes. No quedaron temporales de corridas según el inventario de la API.

```bash
# Arranque de las imágenes ya instaladas. Use un único servicio por catálogo.
docker compose up -d --no-build --wait
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
curl -fsS http://127.0.0.1:8080/api/simulations/nodes

# Aceptación de transferencias; temporales confinados al contenedor.
docker compose exec -T master /opt/venv/bin/python -B - < validation/deploy_final/controlled_compose.py

# Opcional: añade ocho corridas ligeras al catálogo, una por vez, previa estimación.
.venv/bin/python -B validation/deploy_final/campaign.py /tmp/opencode/chaco-campaign.json
.venv/bin/python -B validation/deploy_final/compare_fields.py /tmp/opencode/chaco-campaign.json
# Opcional: una referencia y un ensayo vial de intervención.
.venv/bin/python -B validation/deploy_final/intervention.py /tmp/opencode/chaco-intervention.json
```

Para reproducir la construcción en otra máquina, use `docker compose build master frontend` y, con el catálogo libre, `docker compose up -d --no-build --force-recreate --wait master worker1 worker2 frontend`. La alternativa local, documentada por [`compute.cached.Dockerfile`](validation/deploy_final/compute.cached.Dockerfile), usa las capas `f5193df2e404` y `8fd10a224797` disponibles en esta VM:

```bash
DOCKER_BUILDKIT=0 docker build --network none \
  -f validation/deploy_final/compute.cached.Dockerfile \
  --build-arg BUILD_BASE=chacoflood-build-deps:cached \
  --build-arg RUNTIME_BASE=chacoflood-runtime-deps:cached \
  -t chacoflood-compute:local .
```

El alcance validado es una VM con Compose. No se midieron latencia, rendimiento o aislamiento en máquinas independientes. Las cifras corresponden al perfil y a los recursos descritos; no establecen un objetivo de escalado.
