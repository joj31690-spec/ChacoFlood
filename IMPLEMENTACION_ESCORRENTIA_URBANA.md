# Escorrentía urbana: implementación y comprobaciones

Este informe conserva las pruebas de incorporación del modo vial. La [campaña final en Compose](DESPLIEGUE_FINAL.md) sustituye los pendientes de validación en contenedores descritos aquí. Para una instalación nueva, use la [guía de datos](docs/datos.md#calles-urbanas-y-alcantarillado).

## Uso y archivos

En **Diagnóstico territorial**, activa **Red vial urbana**. En **Simulación de inundaciones**, selecciona **Calles urbanas**. La región de lluvia se elige por separado. El modelo territorial ofrece **Exposición vial sobre ráster**, una profundidad territorial ponderada por longitud de eje, sin simulación de transferencias viales. La evaluación de drenaje usa referencias territoriales.

Preparación única con el snapshot OSM ya validado y ANADEM preparado:

```sh
.venv/bin/python -m pip install --no-deps --target /tmp/chaco-geo shapely==2.1.2
PYTHONPATH=/tmp/chaco-geo .venv/bin/python scripts/prepare_urban.py
./scripts/dev.sh
```

`data/urban/generated/` contiene las tres variantes, el contrato del motor, geometría WGS84 y manifiesto con huellas, CRS, afín, parámetros y procedencia. `CHACOFLOOD_URBAN` permite otra ruta. Compose usa el montaje existente de `data/`. Solo rank 0 abre los archivos de entrada; los workers reciben la topología al preparar el cálculo y necesitan binarios de la misma versión. Los datos generados siguen ignorados por Git y Shapely solo se necesita en la preparación.

| Archivos | Responsabilidad |
|---|---|
| `scripts/prepare_urban.py`, `.gitignore` | Promoción de red, huellas, caras, contactos y manifiesto. |
| `engine/include/urban.hpp`, `engine/src/simulate.cpp`, `engine/Makefile` | Núcleo acoplado opcional, paso sincronizado, OpenMP, MPI, balances y salida. |
| `backend/urban.py`, `backend/simulations.py`, `backend/performance.py` | Orquestación, cuota, geometría compartida, exposición vial, API y comparación por identidad de trabajo. |
| `frontend/src/{urban,main,simulation,performance,drainage}.tsx`, manifiesto pnpm | Diagnóstico y fichas locales, selector, resultados en cm, flechas, ordenamiento y filtro de referencias. |
| `scripts/check_urban.py`, `scripts/check_urban_real.py` | Pruebas analíticas, recortes, sensibilidad y ensayo completo. |

## Red y modelo

Se conservaron los **4.773 segmentos, 3.962 nodos, 1.229 intersecciones, 6.002 controles, 6.813 enlaces y 218,735 km de ejes** en **22,98 km²**. Se mantuvieron nueve exclusiones por nivel o cobertura y cuatro geometrías no simples. No se fusionó el solape de 4,50 m entre `155613817` y `800530418`; se cuenta su huella una vez. Se mantienen dobles calzadas, extremos y componentes desconectadas conforme a la topología, sin inferir uniones o salidas. Ver [validación, datos y atribución](VALIDACION_ESCORRENTIA_URBANA.md).

| Fracción efectiva hipotética | Área vial efectiva | Contactos | Contactos restringidos por edificios registrados | Caras modificadas |
|---:|---:|---:|---:|---:|
| 0,50 | 626.219 m² | 16.697 | 538 | 9.712 |
| 0,70 | 871.805 m² | 17.304 | 557 | 10.149 |
| 0,90 | 1.114.613 m² | 17.872 | 573 | 10.562 |

Cada ancho recalcula áreas, contactos, caras, conductancias y límite temporal. El área vial base reemplaza la suma nominal de 889.042 m². Para cada celda, `900 − ΣAᵢc` y los fragmentos `Aᵢc` forman el soporte común de lluvia, pérdidas e inicialización. Las caras no intervenidas conservan cuatro vecinos y su conductancia. En una cara intervenida se usa su fracción lineal libre de huella vial y edificios registrados. La opción conservadora omite contactos en celdas con edificaciones registradas. No resuelve barreras ausentes, rasantes, medianas o conectividad subcelda. La máscara no impone una salida exterior.

El motor usa `h=V/A`, `H=z+h`, `q=K(Hᵢ−Hⱼ)`. `K=Dv·W/d` en enlaces viales (`Dv=0,5 m²/s`, piso de 12 m), y `K=Dx·Aᵢc/900` en intercambios (`Dx=2 m²/s`). El signo depende de la carga. Cada donante limita en conjunto sus salidas de terreno, red, intercambio y borde. Los receptores reúnen las transferencias confirmadas y la fracción por origen sin reexportarlas en el mismo paso. El paso común es `min(dt solicitado, 0,8 min(A/ΣK))`, incluyendo fronteras y reducción global MPI. Los cambios de lluvia y fin del evento delimitan pasos; el guardado no cambia el cálculo.

OpenMP trabaja por control con buffers persistentes y fases separadas. MPI asigna controles por fila geográfica y usa un plan disperso de vecinos de grafo, entre cualquier par de ranks pertinente. Tras intercambiar cargas y mezcla, confirma los volúmenes limitados del donante. Se publican tiempo agrupado de comunicación, celdas, controles, arcos y cruces por rank. No se estiman tiempos separados de terreno y red a partir de pesos. Se conserva la partición regular; `urban_blocks` opcional en `config/simulation.json`, indexado por cantidad de ranks, admite cortes de prueba. No se implementó balance dinámico.

Las corridas viales guardan `urban.json`, `road-frames.csv`, campos `road-*.f64` indexados y `residual-area.f64`. No se guardan todas las transferencias por paso. La API conserva geometría y red inmutables bajo `RESULTS/.urban`, compartidas por huella; esos bytes cuentan para la cuota. Los indicadores viales usan un umbral de 5 cm y longitud de ejes, sin sumar intersecciones. Las categorías de color no indican transitabilidad. El comparador exige el mismo modelo, configuración, red, máscara, terreno, paso efectivo y cantidad de pasos.

## Pruebas y resultados

- **Sintéticos y piloto.** `check_urban.py --pilot` verifica lluvia e inicialización particionadas, sequedad, equilibrio, ida y retorno, captación desde terreno, fuentes, borde abierto, área residual baja o nula, calendario, perfiles y equivalencia entre las cuatro modalidades. El piloto de 100 segmentos se reprodujo sin caras laterales y con el mismo forzamiento efectivo: diferencia máxima final **8,75×10⁻¹⁵ m** frente al prototipo. El prototipo conserva los diez casos de investigación.
- **Recorte ANADEM.** En 51×52 celdas, filas `[518,569)`, columnas `[927,979)`, 488 segmentos base, lluvia de 60 mm/h durante 90 s, total 120 s, pérdidas 20%, borde cerrado: **231,85 m³** pasaron a calles y **298,06 m³** retornaron; **2.864,16 m³** finales. El mayor residuo absoluto de las cuatro modalidades fue **2,87×10⁻¹¹ m³**. Campos FP64 comparados con tolerancia absoluta y relativa `10⁻¹²`; también pasaron los balances por fuente. MPI repartió `[17,17,17]` filas; híbrido, `[25,26]` con dos hilos por rank. Ambas particiones atravesaron la red. Pasó la regresión territorial en los cuatro modos, incluido el recorte ANADEM habitual.
- **Serranía.** En los recortes de 225×320 y 285×360 celdas, lluvia exclusiva de 100 mm/h durante 450 s, 20% pérdidas y total de 600 y 5.400 s, **no llegó agua a las calles**. La prueba larga almacenó **275.562 m³** en terreno, 0 m³ en calles y residuo **−4,39×10⁻⁸ m³**. La prueba sintética sí transportó la contribución de serranía sin cambiar su etiqueta. Los ensayos reales no acreditan un recorrido cerro–calle bajo el forzamiento probado.

### Sensibilidad

Mismo recorte de 51×52 y 486 tramos comunes, 120 mm/h durante 90 s, total 120 s, pérdidas 20% y paso 0,25 s salvo refinamiento. El pico excluye intersecciones:

| Configuración | Pico vial | Longitud que alcanzó 5 cm | Terreno → calles |
|---|---:|---:|---:|
| Base 0,70 | 6,19 cm | 8,45 m | 444,45 m³ |
| Ancho 0,50 / 0,90 | 6,02 / 7,13 cm | 8,45 / 8,45 m | 309,90 / 585,92 m³ |
| Cota bilineal | 2,82 cm | 0 | 435,83 m³ |
| `Dv=0,25` | 3,65 cm | 0 | 449,32 m³ |
| `Dx=1` | 6,25 cm | 8,45 m | 227,71 m³ |
| Abrir contactos inciertos | 4,22 cm | 0 | 473,51 m³ |
| Pérdidas 40% | 4,73 cm | 0 | 358,19 m³ |
| Paso 0,125 / 0,0625 s | 6,199 / 6,201 cm | 8,45 / 8,45 m | 445,27 / 445,68 m³ |

El refinamiento movió la mayor duración conjunta de 103,28 a 104,03 s. Ancho y cota bilineal cambiaron el número de enlaces con signo neto positivo. Estos ensayos comparan supuestos; no constituyen calibración.

### Dominio, costos y plataforma

Caso de dominio completo: OpenMP con dos hilos, 1.780.152 celdas y toda la red, lluvia urbana de 60 mm/h durante 15 s, total 30 s, 20% pérdidas, seco, borde cerrado y solo final. Paso base **0,97629 s**, límite 1,22036 s, **32 subpasos** y residuo **−8,92×10⁻¹⁰ m³**. Medición preliminar: **5,74 s** de pared, **555.288 KiB** RSS y **30.360.078 B** de salida, frente a **0,63 s, 216.268 KiB y 16.022.415 B** del caso territorial equivalente, de dos pasos. Es el costo adicional observado, no una comparación de speedup entre modelos. No se midió toda una campaña de larga duración sobre el dominio operativo; el barrido sincronizado domina el costo.

La prueba Chromium usó el arranque habitual y un catálogo aislado. Abrió la red con teselas OSM desactivadas, cambió modelo y ancho, lanzó un caso, abrió el listado y la ficha con procedencia, mostró flechas, reprodujo cuadros con terreno residual y abrió el administrador. Ese caso de 30 s, ancho 0,90 y lámina inicial hipotética de 12 cm guardó tres cuadros, usó 40 subpasos y ocupó **238.291.197 B**. Su repetición OpenMP desde la API conservó identidad de trabajo y profundidades viales finales. El comparador omitió el speedup al cruzar modelos, y el resultado territorial anterior `d627b66ca55d4a58801703ddad84b455` siguió disponible con un diagnóstico de exposición de 4.773 tramos.

`docker compose config --quiet` pasó. Se verificó OpenMPI sobre `master`, `worker1` y `worker2` del Compose existente con el binario nuevo en una ruta temporal y las entradas solo en el Master. En el recorte de 51×52 los tres ranks calcularon (200, 231 y 180 controles viales); cinco archivos FP64, incluidos campos de profundidad, procedencia y caudal, coincidieron byte a byte con MPI nativo. La reconstrucción integral de las imágenes no se completó por el tiempo de descarga de dependencias Debian. Queda pendiente certificar una imagen reconstruida y el despliegue en tres máquinas virtuales independientes; los contenedores verificados comparten un host.

## Comandos de comprobación

```sh
make -C engine -j3 simulators check
.venv/bin/python scripts/check_simulation.py
.venv/bin/python scripts/check_urban.py --pilot
PYTHONPATH=. .venv/bin/python scripts/check_urban_real.py /tmp/chaco-recorte crop
PYTHONPATH=. .venv/bin/python scripts/check_urban_real.py /tmp/chaco-sensibilidad sensitivity
PYTHONPATH=. .venv/bin/python scripts/check_urban_real.py /tmp/chaco-serrania serrania-long
PYTHONPATH=. .venv/bin/python scripts/check_urban_real.py /tmp/chaco-completo full
pnpm --dir frontend build
docker compose config --quiet
```
