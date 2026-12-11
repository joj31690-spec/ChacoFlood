# Alcantarillado pluvial urbano en Yacuiba

En **Evaluación de drenaje**, selecciona **Alcantarillado pluvial urbano** y una referencia vial sin intervención con indicadores del evento. Usa toda la red urbana permitida, dibuja un rectángulo o selecciona calles. Busca alternativas o marca sumideros y pasos del colector en el mapa. Confirma la calle y su nivel cuando el ajuste encuentre varias opciones. El perfil está disponible antes de estimar espacio y evaluar. El drenaje territorial conserva su editor, sus resultados y su modelo.

## Catálogo y restricciones

`config/stormwater-yacuiba-v1.json` (`YACUIBA-STORMWATER-1`) usa 46 vías hidrográficas OSM y conserva geometrías, etiquetas, identificadores y relaciones. La extracción local OSM API 0.6 es del 10 de diciembre de 2026, 04:48 UTC. Datos © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright). El catálogo registra la fuente, el SHA-256 del extracto y los hashes de los productos de validación, del DEM y de la red para sus tres anchos. Los tramos pertenecientes al mismo curso no se cuentan como cauces independientes.

La criba usa las geometrías completas en UTM 20S, el norte de la frontera OSM y la cobertura de contraste local. Aplica el margen académico de 60 m respecto de ambos trazados. Reproduce **3.668 aristas permitidas y 1.105 excluidas** de 4.773. El archivo productivo contiene distancias por arista y conector, no la geometría IGN. Conserva la grilla binacional. Una reducción del margen no crea nuevos receptores: el catálogo de conectores se cribó a 60 m. Ajustar el margen o el máximo del conector puede reducir el conjunto utilizable.

El catálogo reproduce los **113 pares** originales e identifica los **19 representativos**. Hay **49 vetos cartográficos**, 3 de los 19 representativos. Los otros **64 requieren revisión**, 16 representativos: todos tienen continuidad cartográfica por nodos o relaciones OSM con tramos transfronterizos o al sur. No se habilitó ningún receptor para evaluación automática sin revisión. Los 64 se pueden previsualizar; cada ensayo exige aceptar expresamente el receptor concreto. El catálogo excluye obstáculos detectados, cruces viales fuera del anclaje y receptores residuales incompatibles. Los tramos etiquetados como alcantarillas enterradas se conservan en el inventario, no como puntos de descarga. El inventario no cubre todos los edificios, multipolígonos, servicios enterrados, obstáculos ni derechos de paso.

Reproducción sin descargas. Shapely es una dependencia del generador, no del servicio:

```sh
.venv/bin/python -m pip install shapely==2.1.2
.venv/bin/python -B scripts/prepare_stormwater.py
```

Requiere los insumos locales enumerados en [la validación espacial](validation/stormwater_drainage/README.md). Usa el IGN como contraste local; no distribuir su recorte sin verificar las condiciones de la capa. ANADEM v1.0, CC BY 4.0, aporta únicamente cota superficial.

## Planificador, perfil y modelo

- Dijkstra bidireccional sobre la adyacencia productiva `a/b`, con longitud métrica como costo y límite. No crea uniones por cercanía, no aplica el sentido vehicular y no usa los enlaces hidráulicos como aristas de planificación. Prueba ambas orientaciones de una arista inicial y distintos destinos. El filtro de diversidad combina proporción de aristas compartidas, sumideros comunes e identidad del tramo receptor. El editor manual ajusta a un control vial existente y calcula las conexiones entre anclajes. La captación de segmento se representa en el punto medio de su eje; el control se asocia al segmento completo.
- Las semillas priorizan almacenamiento aproximado, persistencia y llegada a partir de pico, área, duración y tiempo de llegada. La actividad de corriente no se usa como sustituto del almacenamiento. La sugerencia de capacidad divide el máximo simultáneo observado en `road-volume` de donantes únicos por el plazo configurado, 300 s de inicio. Sin dos cuadros válidos o volumen positivo no hay sugerencia. Las capacidades individuales se inicializan por proporción de almacenamiento en ese cuadro y se pueden editar.
- El perfil muestrea intervalos del DEM sobre la ruta y el conector. Prueba un fondo descendente de pendiente constante, con una familia opcional de hasta 12 rasantes. Evalúa profundidad hasta el fondo y recubrimiento sobre la corona hipotética por separado. Detecta exposición antes de la descarga y excavación excesiva. No hay cota de solera ni tirante en el receptor: la compatibilidad de descarga queda indeterminada incluso cuando el tramo enterrado supera la criba. Un perfil incompatible requiere aceptación explícita para evaluar la transferencia idealizada.
- El contrato `CHACO-STORMWATER-1` guarda referencia, red, DEM, restricciones, colector, conector, receptor, controles, capacidades, perfil y aceptaciones. El servidor construye el contrato a partir del plan persistido y rechaza identificadores incompatibles, excesos de presupuesto y aceptaciones faltantes. Los planes no ejecutan el solver. Las capacidades seleccionadas se ensayan en serie, por defecto con `alternatives`, con un máximo inicial de nueve ensayos por lote. El perfil `complete` permite examinar series, corrientes y procedencia. Ambos perfiles usan los mismos subpasos.
- Sobre `next`, tras flujos superficiales confirmados, la demanda de cada sumidero se acota por `Qi × Δt`, por el volumen de su control y, al final, por la capacidad compartida. Los sumideros de un mismo control comparten su reserva. El umbral activa la captación, no retiene agua. Los débitos retiran la mezcla del donante; el dueño del receptor acredita una sola vez el paquete interno. Los indicadores observan el estado posterior, y el receptor puede alimentar flujos en el subpaso siguiente. No se confunde captación acumulada con volumen único o con salida del dominio.
- OpenMP reparte grupos independientes de donantes. MPI reduce la demanda, y reduce un paquete de cinco escalares al dueño receptor. Los fantasmas no se modifican. Las llamadas MPI quedan fuera de las regiones paralelas. El motor registra los tiempos de comunicación por rank y el máximo tiempo de fase del colector por rank. La identidad de trabajo del comparador incluye el contrato, geometría, capacidades, receptor, red, DEM, subpasos y perfil.

## Pruebas y primeras observaciones

Referencia `0021a7288628486ca860fabb8d9da286`. Con revisión explícita en planificación: 24 semillas examinadas y 20 recorridos construidos; 19 previsualizaciones después de un descarte por similitud. Se observaron 1.969 intentos orientación–receptor sin camino dentro del límite. Seis de los 20 perfiles construidos requieren aceptar la transferencia idealizada. Planificar sólo sobre el sector `[-63.705,-22.020,-63.650,-21.989]` dejó 18 previsualizaciones; sobre una selección de calles dejó 19. Un recorrido se volvió a generar por el editor manual. Sin seleccionar ni incluir receptores en revisión no se obtiene propuesta.

Dos ensayos ligeros secuenciales en la grilla completa, 1.845 subpasos cada uno:

| Receptor OSM / anclaje | Sumideros | Capacidad m³/s | Captado y depositado m³ | Reducción vial protegida m | Terreno residual agravado m² | Kernel s | Pico RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `444646428` / `3403145719` | 3 | 0,44192 | 457,866 | 87,94 | 9.000 | 262,87 | 705,75 |
| `800530371` / `1682242932` | 2 | 0,08678 | 93,511 | 49,31 | 4.500 | 272,63 | 705,49 |

Ambos superaron el límite predeterminado de perjuicio residual cero. No se detectó longitud vial nueva o agravada fuera de la zona protegida en esos ensayos. Eso no excluye impactos fuera del dominio o del periodo simulado. Cada balance global y por fuente cerró con error absoluto menor de `7e-8 m³`. En ambos casos se captó únicamente lluvia urbana, que era la fuente activa. En el primer ensayo aumentó el flujo superficial acumulado de terreno a calles, de 42.434,5 a 42.775,9 m³. Esa diferencia no identifica qué parte volvió desde el receptor. El lote tardó 549,33 s; los tiempos no son un benchmark de speedup.

Las pruebas analíticas verificaron capacidad nula, sequedad, disponibilidad menor/mayor que el tope, donantes múltiples y duplicados, prorrateo, umbral, procedencia, retorno en un subpaso posterior, receptor inválido, subpaso fraccionario, equivalencia de perfiles en campos comunes y equivalencia local secuencial/OpenMP/MPI/híbrida. El caso de tres ranks reparte donantes en ranks 0 y 1 y acredita el receptor en rank 2; contraste de campos `rtol=atol=1e-12`. Las cuatro modalidades pasaron también un evento acotado de 1,25 s en la grilla completa con el segundo recorrido. La partición de 618, 3 y 605 filas puso los sumideros de las filas 617 y 623 en ranks distintos y el receptor de la fila 618 en el rank restante. Pasaron las regresiones sintéticas de motor territorial, drenaje territorial y calles sin intervención.

En navegador se comprobó la previsualización automática, el cálculo manual después de adoptar una propuesta, el ajuste de una captación a la red, la confirmación del receptor, la estimación de espacio, la recuperación de un lote, los mapas de diferencias vial y residual, y los controles de intensidad, animación y reproducción de la referencia. Estas comprobaciones se hicieron sin teselas OSM. Los perfiles completo y ligero del evento corto de dominio completo coincidieron en finales, indicadores comunes y balances del colector. La simultaneidad de la referencia previa es **muestreada**; la de intervención se calcula por subpaso para la zona protegida y el radio receptor de 150 m. No se restan ambos máximos como si tuvieran el mismo alcance.

No se verificó MPI entre máquinas independientes: este entorno estaba en modo `native`, sin hostfile ni lista de Workers. La verificación completa en tres máquinas requiere un Master y dos Workers accesibles con el mismo binario. No se hizo una campaña comparativa de rendimiento ni una validación constructiva. Los dos ensayos del evento de 30 minutos se guardaron en el catálogo aislado de prueba `/tmp/opencode/chacoflood-storm-db` porque el catálogo normal estaba en uso. Identificadores: `30581f19d95d4856b14787f76efb29b4` y `aa93184bbc5f41dbb3ed28e6d3eab0cb`.

## Archivos y comandos

- `backend/stormwater.py`, `backend/simulations.py`, `backend/performance.py`: catálogo, planificador, API, trabajos, comparación y persistencia.
- `engine/include/stormwater.hpp`, `engine/include/urban.hpp`, `engine/src/simulate.cpp`, `engine/Makefile`: transferencia, contabilidad y compilación.
- `frontend/src/stormwater.tsx`, `frontend/src/main.tsx`, `frontend/src/simulation.tsx`, `frontend/src/style.css`: selector, editor, perfil y mapas.
- `config/stormwater-yacuiba-v1.json`, `config/simulation.json`: catálogo congelado y presupuesto. `scripts/prepare_stormwater.py`, `scripts/check_stormwater.py`, `scripts/check_stormwater_api.py`: reproducción y verificaciones.

```sh
./scripts/dev.sh
make -C engine -j3 simulators
.venv/bin/python -B scripts/check_stormwater.py
PYTHONPATH=. .venv/bin/python -B scripts/check_drainage.py
.venv/bin/python -B scripts/check_stormwater_api.py --url http://127.0.0.1:8000 --runs 2
pnpm --dir frontend run build
```
