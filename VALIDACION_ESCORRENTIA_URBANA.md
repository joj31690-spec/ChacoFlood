# ChacoFlood — Validación técnica de escorrentía urbana en Yacuiba

## 1. Resumen ejecutivo

**La red vial acoplada al terreno es viable como modalidad académica exploratoria.** Se descargó un recorte real de OpenStreetMap (OSM), se construyó una red de **4.773 segmentos** y se verificó su compatibilidad espacial con ANADEM. Diez casos sintéticos y seis ejecuciones de un piloto demostraron el intercambio conservativo entre calles y superficies residuales. La prueba no implementa el dominio acoplado completo ni acredita precisión hidráulica a escala de calle.

La limitación dominante es física: **ninguna vía tiene ancho explícito utilizable** y el signo de la pendiente cambia en **456 de 4.773** segmentos al comparar dos métodos de muestreo del mismo DEM. Se recomienda avanzar con un recorte controlado, comparar con un diagnóstico vial sobre el modelo territorial y ampliar solo después de ensayar sensibilidad espacial y validar conexiones de campo. No se cambiaron el motor, backend, frontend, drenaje, despliegue ni historial de Git.

## 2. Fuentes de información vial

| Fuente | Acción y resultado | Decisión |
|---|---|---|
| Overpass / Overpass Turbo | `overpass-api.de`: rechazo de las consultas; Kumi: error de base, ambos en HTTP 200; mirror Mail.ru: 504; servidor francés: DNS; suizo: conexión rechazada. Turbo es una interfaz que delega la consulta a un servidor Overpass. | No usar para esta entrega. No se necesitan credenciales ni intervención del usuario. |
| Geofabrik / extractos | Alternativa para áreas mayores o para disponer de snapshots regionales; un archivo nacional sería desproporcionado. No se descargó ningún extracto nacional. | Reservar para ampliación justificada. |
| [API oficial OSM 0.6, `/map`](https://wiki.openstreetmap.org/wiki/API_v0.6#Retrieving_map_data_by_bounding_box:_GET_/api/0.6/map) | GET público por caja. El primer intento agotó 35 s con respuesta incompleta; el segundo, con plazo mayor, entregó XML completo que pasó el análisis de estructura. | Seleccionada para esta caja pequeña. No usar como backend de consultas recurrentes. |

- Consulta exacta: `https://api.openstreetmap.org/api/0.6/map?bbox=-63.72,-22.06,-63.64,-21.97` (oeste, sur, este, norte en WGS84). El API entrega todas las primitivas de la caja y puede incluir nodos exteriores necesarios para definir vías; no descargó un país completo.
- Extracción: **2026-12-10 04:48:17 UTC**, según reloj del entorno; no es la fecha de levantamiento de cada objeto. XML de **4.466.240 B**, 16.195 nodos, 2.050 ways de todas las clases y 38 relaciones. SHA-256 `3a925e646eac7df8395176b57b8e7dd1410d953f2de944753772cda5e9176881`. Se conservan IDs, etiquetas y referencias originales, consulta y metadatos.
- **© OpenStreetMap contributors**, [ODbL 1.0 y atribución](https://www.openstreetmap.org/copyright); mantener la atribución y examinar las obligaciones de la ODbL si se redistribuye la base derivada. ANADEM v1.0: Laipelt et al. · UFRGS/ANA vía OpenTopography, CC BY 4.0; ver `config/domain.json` y `data/metadata/terrain.json`.
- El XML, métricas, mapas y CSV quedan bajo [el directorio local de validación](validation/urban_runoff/README.md). El análisis funciona sin Internet una vez disponibles el snapshot, el DEM y las dependencias. La instalación de Shapely desde PyPI necesitó más plazo; finalmente se instaló 2.1.2 en una ruta temporal, sin editar dependencias productivas.

## 3. Cobertura real de calles de Yacuiba

Los atributos usan como denominador **723 ways con `highway` que aportan longitud dentro de la máscara**, no calles con nombre único. Las métricas del grafo se refieren solo al subconjunto elegible de superficie. Longitudes planimétricas UTM recortadas; pueden contar calzadas paralelas como ejes distintos.

| Métrica | Inventario dentro de la máscara | Red experimental |
|---|---:|---:|
| Vías OSM | 723 | 672 |
| Longitud total | 223,385 km | 218,735 km |
| Segmentos / nodos | — | 4.773 / 3.962 |
| Intersecciones de grado ≥3 | — | 1.229 |
| Extremos de grado 1 | — | 238, incluidos 92 por recorte |
| Componentes conectados | — | 9 (mayor: 3.896 nodos, 98,3% del total) |
| Con nombre | 301 (41,63%) | — |
| Con `width` | 1 (0,14%); utilizable: 0 | 0 utilizables |
| Con `lanes` | 129 (17,84%) | 129 usadas para estimar |
| Con `surface` | 162 (22,41%) | — |
| Geometrías inválidas de longitud nula o sin nodos referenciados detectadas | 0 | 0 |
| No simples / duplicados exactos / pares con tramo coincidente | 4 / 0 / 1 | Se excluyen las no simples; no se fuerza una fusión del par |

Hay 519 `residential`, 48 `service`, 37 `trunk` y 11 `trunk_link`, 26 `unclassified`, 18 `tertiary`, 15 `track` y 8 `secondary`; además, 41 objetos de otras clases (`footway`, `path`, `cycleway`, `steps`, `pedestrian`, `bus_stop`). Las categorías principales y la continuidad de la componente mayor permiten estudiar corredores y cruces del núcleo y su extensión hacia el norte, pero no permiten calcular un porcentaje de completitud oficial. La clase OSM describe la función vial, no demuestra la condición de avenida física, su capacidad o su trazado constructivo. La máscara y las exclusiones explican parte de las desconexiones; no se repararon automáticamente.

## 4. Calidad de geometrías y atributos

Hay 5 etiquetas positivas de puente, 0 túneles etiquetados, 5 `layer`, 0 `level` y 282 `oneway` (39,00%). Se excluyeron de hidráulica superficial 9 ways con indicios de nivel separado, puente, túnel o cobertura. La exclusión evita usar el terreno como rasante del tablero, pero interrumpe conectividad hasta que se verifique cada transición. Cero túneles registrados no demuestra ausencia. No se usa `oneway` para el agua.

Se revisaron intersecciones geométricas entre ways mediante `STRtree`: no se detectaron cruces puntuales interiores sin nodo compartido bajo este criterio de coincidencia exacta, lo que no descarta proximidades ni errores de etiquetado. Se detectó un solape lineal de **4,50 m** entre ways **155613817 y 800530418**; no son copias completas. La asignación de superficie evita contar la huella común dos veces; hay que revisar topológicamente ese par y las dobles calzadas antes de producción. Polilíneas no simples se reportan aparte de la validez geométrica de GEOS.

**Información urbana complementaria** (ways con presencia geométrica en la máscara; relaciones son candidatas, no se ensamblaron multipolígonos):

| Clase OSM | Ways | Polígonos simples válidos | Relaciones candidatas |
|---|---:|---:|---:|
| Edificaciones | 141 | 141 | 1 |
| Manzanas explícitas `place=city_block` | 0 | 0 | 0 |
| Parques / plazas | 27 / 2 | 27 / 2 | 0 / 0 |
| Áreas verdes / terrenos abiertos según filtros | 18 / 20 | 18 / 20 | 0 / 1 |
| Cursos de agua / subconjunto canal, dren o zanja | 38 / 29 | — | 3 / 0 |
| Superficies de agua | 5 | 5 | 0 |

Sirven de contexto, para inspeccionar barreras conocidas y proponer zonas de aporte. Una manzana inferida del cierre vial tampoco es un predio. No se dedujeron vacíos, impermeabilidad total, infiltración medida, permiso, disponibilidad legal ni capacidad de canales. Los canales OSM no ingresan al solver sin revisar conectividad, estructuras y cotas.

## 5. Delimitación urbana propuesta

| Región | Fuente | Función |
|---|---|---|
| Dominio completo | `config/domain.json`, WGS84 `[-63.94,-22.18,-63.52,-21.85]` antes de alinear | 1.226 × 1.452 celdas válidas, ~1.602,14 km²; conserva cerros, aportes y tramo argentino del dominio. |
| Área de interés | `aoi_wgs84` `[-63.735,-22.068,-63.625,-21.947]` | Indicadores, no frontera ni zona de lluvia. |
| Lluvia urbana | `config/simulation.json: rain_regions.urban` | Selección de celdas expuestas, independiente del recorrido del agua. |
| Lluvia serranía | `rain_regions.highlands`, filtro ≥750 m; precedencia urbana en solape | Forzamiento, no barrera. |
| Circulación vial | `validation/urban_runoff/settings.json: street_mask_wgs84`, export `street_mask.geojson` | Polígono manual de **22,98 km²** sobre corredores y tejido urbano, con exclusión de laderas y extensiones naturales fuera del recorte de circulación. |

La forma es preliminar: quedan 6,27 km de `track` y hay tramos de borde a cotas altas; revisar esos bordes con imágenes autorizadas o terreno y verificar continuidad urbana antes de congelarla. La selección usa geometría UTM, no el polígono de precipitación ni una selección por presencia de caminos. No se usó una frontera internacional o municipal para recortar y no se auditó de qué lado quedan todos los tramos de borde. No usar la máscara para jurisdicción o catastro. Cambiar la lluvia no cambia la máscara ni la conectividad: lluvia solo en serranía puede alimentar la ciudad a través del terreno.

## 6. Construcción de la red vial

`analyze.py: scope, network, inspect_crossings, build, edges_and_owners` proyecta WGS84 a EPSG:32720 (`always_xy`), recorta al polígono y conserva las líneas reales. Selecciona clases parametrizadas, excluye `area=yes` y niveles no resueltos, conecta solo IDs de nodo compartidos físicamente en OSM y no crea enlaces por cercanía o cruces 2D. Mantiene curvas mediante vértices intermedios; secciona en nodos compartidos y límites de máscara, y reparte tramos largos en porciones de hasta **60 m**. Los límites de celda se usan para integración de cota y áreas, no para introducir un volumen hidráulico en cada corte. No se detectan cambios de rasante reales por subdividir.

Mediana de longitud: 48,09 m; mínima: 1,89 m. Hay 129 tramos por debajo del objetivo orientativo de 12 m, conservados por topología o borde, no por mayor resolución; revisar estos cuellos de paso y considerar agregarlos solo si no se pierde una conexión real. ID reproducible para un mismo snapshot, máscara y parámetros: `w{way}:{vértice inicial}:{parte recortada}:s{ordinal}`, nodos `osm:{id}` o sufijo local `n{ordinal}`. La edición de OSM o de la máscara puede renumerar segmentos; un catálogo debe versionar la red. Grado 2 conecta directamente dos controles; grado ≥3 usa un volumen de intersección. Los extremos se preservan: un extremo no es una descarga. En una futura integración, un extremo recortado solo intercambia con terreno si existe un enlace explícito.

## 7. Elevaciones y pendientes

Se usó `data/processed/elevation.tif`, ANADEM procesado del proyecto: FP32, **30 m**, EPSG:32720, afín `[30,0,402840,0,-30,7583700]`, cotas EGM2008. El TIFF exacto se identifica en `metrics.json`. `Terrain.sample_segment` usa tres lecturas: centro en celda, media de cotas de celdas ponderada por longitud (**base hidráulica preliminar**) y media de cuatro muestras de una interpolación bilineal sobre centros. Los nodos exportan muestra directa y bilineal. Las dos pendientes longitudinales diagnósticas son diferencia de cota de extremos dividida por longitud; su signo sigue la orientación del segmento, no la dirección esperada del agua.

| Diagnóstico sobre 4.773 segmentos | Resultado |
|---|---:|
| Cruzan más de una celda en longitud positiva | 4.633 (97,1%) |
| Elevación de centro directa repetida | 800 segmentos; 4.337 valores distintos |
| Media por longitud repetida a 10⁻⁶ m (solo criterio de comparación) | 51 segmentos; 4.737 valores distintos |
| Pendiente directa exactamente nula / bilineal \|S\| < 10⁻⁶ | 142 / 0 |
| Pendiente absoluta directa, mediana / p95 / máxima | 1,31% / 5,74% / 36,45% |
| Pendiente absoluta bilineal, mediana / p95 / máxima | 1,29% / 4,75% / 33,27% |
| Pendientes absolutas mayores de 10%, directa / bilineal | 73 / 44 |
| Signos estrictamente opuestos entre métodos | 456 |
| Diferencia absoluta de cota base frente a muestra de centro, mediana / p95 / máx. | 0,119 / 0,655 / 8,262 m |
| Diferencia absoluta de cota base frente a media bilineal, mediana / p95 / máx. | 0,050 / 0,328 / 3,530 m |

Cotas base entre 570,57 y 787,00 m. Los máximos de pendiente y saltos deben inspeccionarse localmente: el cociente amplifica saltos de celda si el tramo es corto; un tramo puede cruzar un talud geomorfológico no representativo de la rasante. La bilineal suaviza y elimina planos aparentes; no es un levantamiento más fino. Las diferencias entre métodos superan con frecuencia las láminas viales simuladas. ANADEM permite explorar tendencias de corredor, pero no justifica la dirección exacta tramo por tramo ni bordillos, bombeo, aceras, cunetas o rasantes constructivas.

## 8. Anchos registrados y estimados

Jerarquía de `width()`: interpretar metros simples válidos en un rango configurable de plausibilidad, luego `lanes × 3 m` por carril bajo supuesto, luego ancho por clase. El único `width` registrado vale **0** y se descarta. Se asignó ancho por carriles a 129 ways (932 segmentos) y por clase a 543 (3.841 segmentos); ejemplos configurables: 6 m residencial, 4 m servicio, 8 m `trunk`. El ancho total aproximado no equivale a sección hidráulica. Se aplica una fracción efectiva base 0,70; escenarios 0,50 y 0,90. Estas cifras no son mediciones locales.

Se construyen buffers planos de semiancho efectivo y se cruzan con el polígono y el DEM. Dentro de cada celda se superponen las huellas para obtener piezas disjuntas: intersecciones tienen prioridad sobre tramos; quienes coinciden en una pieza elegible comparten su área una sola vez. Incluso una calzada doble modelada con dos ejes no genera dos veces la superficie común. Ejes paralelos sin solape permanecen separados, sin inventar comunicación lateral; revisar medianas y contabilización de longitud por eje frente a longitud por corredor. El área vial efectiva total, incluidas intersecciones, es **871.805 m²** frente a **889.042 m²** si se sumara `L×W` sin corregir. La partición espacial se registró en `city_cell_areas.csv`.

## 9. Modelo matemático propuesto

Para cada tramo `i`, área nominal `Aᵢ=LᵢWᵢ` [m²], reemplazada por su área efectiva exclusiva de almacenamiento al corregir cruces y solapes. Para cada intersección y celda residual se usa su área propia. `hᵢ=Vᵢ/Aᵢ` [m], `Hᵢ=zᵢ+hᵢ` [m]. Es un almacenamiento rectangular medio, no calado transversal. Aristas no orientadas: calcular una vez `qᵢⱼ=Kᵢⱼ(Hᵢ−Hⱼ)` [m³/s]; el signo determina el donante, de modo que la acumulación puede invertir el flujo incluso cuesta arriba respecto al lecho.

Prototipo: `Kᵢⱼ=Dv·W enlace/d enlace`, con `Dv=0,5 m²/s`, ancho de enlace igual al menor efectivo para tramos consecutivos (ancho del tramo hacia un cruce), distancia aproximada entre centros o centro–nodo, y 12 m de piso experimental para evitar conductancias enormes en cortes cortos. Para intercambio `Kᵢc=Dx·Aᵢc/900 m²`, `Dx=2 m²/s`; es un parámetro experimental y no capacidad de sumidero. Se necesitan sensibilidad de `Dv`, `Dx`, distancia, ancho, pérdidas y método de cota. La conductancia territorial de `1 m²/s` no se aplica por defecto a aristas viales. No se estiman velocidades, energía, inercia, rugosidad real ni caudal de diseño.

En una intersección se reserva un almacenamiento dentro de la unión de las huellas de sus calles; radio limitado por semiancho y por la longitud del ramal más corto. Cada rama tiene una sola arista con ese depósito. El reparto resulta de las cargas y la disponibilidad; no se crean aristas de todos contra todos. `build()` controla que no haya volúmenes sin área positiva. Una versión posterior deberá revisar depósitos pequeños y geometrías complejas; se puede usar una reducción algebraica sin volumen en el cruce si conserva el flujo y se valida por separado.

## 10. Acoplamiento con el terreno

**Lectura del motor actual.** `engine/include/runoff.hpp`: `Grid.z/volume`, `Solver.available/next/outgoing[4]`, `RowHalos`; lluvia y pérdidas crean el estado disponible, después se propone `dt·k·max(0,ΔH)` por cara (cuatro vecinas), se reduce proporcionalmente por donante y se actualiza por doble búfer. `dt=15 s` habitual y `dt≤900/(4k)` (225 s con `k=1`); NoData actúa como pared. Frontera cerrada, libre o por cota; sin aportes externos implícitos. `Indicators`, `Sources` y `PostSurface` no conocen tramos. `backend/simulations.py: polygon_mask, rain_mask, execute, finish` prepara `terrain.f32`, `regions.u8`, `aoi.u8`, datos afines y el escenario; `grid.json`, `depth-N.f32`, `final.f64`, `frames.csv`, capas de análisis y la marca `complete` definen el contrato; `sample` resuelve lat/lon a celda, `png` reproyecta a Web Mercator y `export_tiff` sirve el ráster. `frontend/src/main.tsx` usa `L.ImageOverlay` y consulta `/sample`; OSM actual es `L.tileLayer`, no fuente de topología local. Detalle contractual: `SIMULADOR.md`, `DRENAJE.md`, `VALIDACION_TECNICA.md`, `CONTEXTO_MEJORAS_DRENAJE.md`.

**Partición:** para celda válida `c`, fragmentos efectivos `Aᵢc` de tramos e intersecciones, y `Aᵣc=900−ΣᵢAᵢc`. El área del control vial `Aᵢ=Σc Aᵢc`. Usar `P_c=r_c·dt·900` y repartir `r_c·dt·Aᵢc` y `r_c·dt·Aᵣc`, con pérdidas registradas sobre el mismo soporte. Inicialización uniforme: particionar también su volumen. Usar la etiqueta de lluvia de la celda padre para cada fracción, o intersectar todas las fracciones con una nueva definición explícita; no etiquetar la calle por su centro y además dejar lluvia sobre los 900 m². Las celdas sin vial ocupan sus 900 m². Si una fracción residual queda a cero, retirarla del sistema; no dividir por ella.

**Intercambio:** conservar caras de cuatro vecinos y parámetros territoriales donde no interviene la máscara. En borde urbano, el agua exterior debe poder alcanzar un receptor residual mediante la cara de terreno contigua; de allí puede entrar a la red por una arista de intercambio según la carga. En puntos verificados puede haber contacto directo celda–calle, con cara/subcara geométrica y sin repetir el mismo contacto a través del residual. También puede haber retorno desde la calle hacia un parque, terreno abierto o exterior si hay conexión y la carga lo permite. No convertir el borde de la máscara en frontera libre. Cuando una cara queda parcialmente bloqueada por la partición, parametrizar su fracción abierta y verificar sensibilidad; conservar continuidad en las caras no intervenidas. Un umbral geométrico de transferencia no se debe calibrar inventando bordillo o cota de cuneta. Mantener un solo propietario de cada volumen y cada transferencia.

**Aportes no viales:** (A) red estricta con lluvia no vial parametrizada por superficies contribuyentes, pérdidas y retención residual: barata, pero requiere receptores, tiempos y coeficientes no observados; nunca asignar automáticamente toda una manzana a la calle más cercana. (B) red y terreno con almacenamiento residual: conserva fuentes, permite retorno y evita interpretar predios como calles; se recomienda para ChacoFlood. Los residuales no deberían crear puentes laterales entre calles a través de una edificación o por el hecho de compartir celda. Dentro de la máscara, habilitar conexiones residuales y accesos a la red de forma explícita según continuidad abierta, barreras verificadas y criterio topográfico; ante datos insuficientes, comparar escenarios de intercambio limitado y reportar la incertidumbre. Usar edificios/parques como evidencia parcial y aplicar coeficientes hipotéticos o pérdidas solo con supuestos identificados. El piloto ensaya intercambio por fragmento, sin caras residuales laterales ni aportes exteriores: no valida el recorrido cerro–ciudad a escala completa.

## 11. Conservación de masa

`prototype.cpp: solve`: tras lluvia, pérdidas y forzamientos, se calcula `F_e=dt·|q_e|`. Para el donante `i`, `s_i=min(1,Vdisponibleᵢ/Σ F_e)` cuando hay propuestas. Se limita la suma al remanente (protección de redondeo), se resta exactamente la transferencia del donante y se suma en el receptor; se actualiza simultáneamente, sin reexportar entradas en el mismo paso. En acoplamiento futuro, incluir caras territoriales, aristas viales y aristas de intercambio en la misma disponibilidad por donante. Si se aplica drenaje como etapa posterior, debe consumir el estado efectivamente actualizado. Cada transferencia interna tiene dos signos y desaparece del balance global.

`R=V₀+lluvia bruta+pulsos externos−pérdidas−salidas externas−Vfinal`. `run_balance.csv` registra todos los términos, tránsito interno y el máximo `|R|` en cada corrida, en m³. Registro por fuente futuro: etiquetar antes de transferir y transportar la fracción del agua disponible del donante con el mismo volumen limitado. Una descarga externa sí disminuye almacenamiento; mover agua de celda a calle no. `summarize.py` comprobó por separado área, lluvia, pérdidas y suma de volúmenes finales del piloto.

## 12. Estabilidad numérica

En el caso lineal mojado sin agotamiento, Euler explícito da `Hᵢⁿ⁺¹=(1−dt·ΣKᵢⱼ/Aᵢ)Hᵢⁿ+(dt/Aᵢ)ΣKᵢⱼHⱼⁿ` en ausencia de forzamientos. `dt* = minᵢ Aᵢ/ΣⱼKᵢⱼ` es cota suficiente para que los pesos no sean negativos; el prototipo limita a `0,8 dt*`. No asegura precisión, ni elimina cambios de régimen seco–mojado, ni garantiza que cada diferencia de nivel conserve su signo paso a paso. El limitador de disponibilidad no sustituye el análisis temporal y numerosas limitaciones activas pueden indicar sensibilidad a pendientes o intercambios fuertes.

Con la misma parametrización y sin caras laterales, la cota sin margen calculada estáticamente para la red urbana fue **1,220 s** (no se simuló toda la ciudad); en piloto base fue **0,465 s** y el máximo empleado **0,372 s**. La cota cambia al recortar; el menor control urbano tiene ~0,54 m², frente a 900 m² territoriales. Los 15 s no se transfieren directamente. En el caso de dos depósitos con `A=K=1` y nivel de lecho igual, paso de 1,5 s produjo `[1,0] → [0,1] → [1,0]` m³ sin pérdida ni negatividad. Con `dt=0,25/0,125/0,0625/0,03125 s` y `T=1,5 s`, error de `h₁` contra `0,5+0,5e⁻³` fue **0,01708 / 0,00906 / 0,00461 / 0,00232 m**, decreciente sin cambiar parámetros.

Para la primera integración, usar un **subpaso común sincronizado** para terreno, calle e intercambio, determinado por una reducción del mínimo por rank, con instantáneas separadas del cálculo. Así cada transferencia ve un mismo estado y no compite con un donante viejo; es simple pero puede multiplicar el costo de barrer el terreno. Después, evaluar subciclado local con flujos integrados y libro de volumen compartido, fases alineadas y pruebas de convergencia antes de optimizar; no congelar la celda por 15 s dejando que múltiples subpasos retiren la misma agua. Alinear al inicio/fin de lluvia y otros eventos y separar medición de convergencia de frecuencia de guardado.

## 13. Resultados del prototipo

**Sintéticos C++17.** Todos pasaron aserciones de resultados y balance por paso; mayor residuo absoluto observado **2,22×10⁻¹⁶ m³**. Caso adicional con entrada externa de 0,6 m³, salida de 0,2 m³ y volumen final de 1,4 m³ desde 1 m³ inicial.

| Caso | Resultado comprobado |
|---|---|
| 1. Descenso | Segmento aguas abajo inmediato recibió 1,5 m³; no se retransfirió hasta el siguiente paso. |
| 2. Depresión | Acumuló 2,4 m³ desde dos extremos, 0,24 m medios. |
| 3. Intersección | Recibió de dos calles y entregó 0,7 m³ a otra; cruce acabó con 1,7 m³; sistema conservó 9 m³. |
| 4. Sin salida | Entraron 0,55 m³; en estado invertido retornaron 0,85 m³ hacia el tramo de lecho más alto. |
| 5. Edificación entre calles | Sin arista no hubo transferencia directa. No valida una barrera real particular. |
| 6. Ancho | 4 m³ en 20/40 m² dieron 0,20/0,10 m. |
| 7. Terreno–calle | 1,005 m³ salieron del residual y entraron a la calle. |
| 8. Lluvia compartida | 720+180 m²: 0,9 m³ brutos, 0,18 m³ perdidos y 0,72 m³ almacenados. |
| 9. Equilibrio | Carga uniforme con cotas distintas: transferencia 0. |
| 10. Tiempo | Refinamiento vs. solución analítica y oscilación a paso excesivo (§12). |

**Piloto geoespacial.** Centro WGS84 `(-63,664131; −21,996379)`, fila/columna base cero `(542,953)`, radio 450 m recortado, **0,635 km²**, 100 segmentos (4,774 km), 17 intersecciones, tres componentes y 98 nodos. Cotas de segmento de 621,55 a 633,62 m. El centro se eligió por la acumulación máxima dentro de la máscara en el campo final de la corrida territorial urbana `d627b66ca55d4a58801703ddad84b455` (1,681 m simulados), después de comprobar su grilla y huella de celdas FP32; está a ~119 m de un eje vial. Solo se usó para localizar el ejemplo, no para calibrar. No se ejecutó otra simulación territorial completa.

Piloto seco al inicio, 30 mm/h durante 600 s, 900 s totales, 20% de pérdidas hipotéticas, bordes cerrados. La lluvia se aplicó una sola vez a las 769 celdas completas que tocan la ventana (~0,692 km²), incluidos residuales sin calle, por lo que la superficie de lluvia no cambia al alterar el ancho. Los residuales sin contacto vial almacenan agua sin transferirla en este piloto. En las seis ejecuciones: **3.460,5 m³** brutos, **692,1 m³** de pérdidas, **2.768,4 m³** finales; entrada y salida externas cero; mayor `|R| < 9,7×10⁻⁸ m³` en cualquier paso.

| Configuración | Paso máximo usado | Pasos | Máximo vial durante evento | Longitud que alcanzó 5 cm | Mayor diferencia de pico por tramo frente a base 0,125 s |
|---|---:|---:|---:|---:|---:|
| Base, 15 o 1 s solicitados (idénticos por límite) | 0,372 s | 2.420 | 9,374 cm | 5,13 m | 0,0078 cm |
| Base, 0,25 s | 0,250 s | 3.600 | 9,373 cm | 5,13 m | 0,0036 cm |
| Base, 0,125 s | 0,125 s | 7.200 | 9,373 cm | 5,13 m (0,107%) | Referencia numérica |
| Ancho efectivo 0,50 | 0,125 s | 7.200 | 9,505 cm | 23,19 m (0,486%) | 2,201 cm |
| Ancho efectivo 0,90 | 0,125 s | 7.200 | 9,264 cm | 5,13 m | 0,793 cm |

En base fina: primera llegada al umbral a 123,10 s y mayor duración ~776,90 s. El área y la conexión también cambian con el ancho; no esperar una profundidad monótona por tramo en la red acoplada. A menudo operó el limitador de donante mojado (p. ej., 1.224.132 activaciones de control/paso en base fina); es coherente con transferencias limitadas al agua disponible sobre cotas escalonadas y exige estudiar el régimen casi seco, no asumir que la estabilidad equivale a realismo. Los resultados solo describen este experimento. `pilot_simulated.geojson` local contiene profundidad final, pico en cm, llegada y duración del caso base fino, junto con las características de cada tramo.

## 14. Viabilidad de OpenMP y OpenMPI

`engine/src/simulate.cpp: Runtime, MpiHalos` reparte filas con `Scatterv`, rank 0 también calcula; `Sendrecv` intercambia cotas una vez, y agua disponible, salidas limitadas y fracciones de procedencia según el paso. `Gatherv/Reduce` consolidan al guardar. OpenMP actual escribe por celda; MPI opera fuera de regiones OpenMP (`MPI_THREAD_FUNNELED`). La futura red puede asignar cada tramo a la fila de su punto a media longitud, cada cruce a la fila de su nodo y cada residual a su celda; IDs globales persistentes, independientemente del número de ranks.

| Partición analizada, no ejecutada en MPI | Controles viales por rank | Segmentos que atraviesan corte | Aristas entre ranks: viales / intercambio |
|---|---|---:|---:|
| 3 iguales (409,409,408 filas) | 0 / 6.002 / 0 | 0 | 0 / 0 |
| 6 casi iguales | 0 / 0 / 2.792 / 3.210 / 0 / 0 | 26 | 25 / 40 |
| 3 de prueba (570,95,561 filas) | 1.465 / 2.810 / 1.727 | 40 | 39 / 57 |

No asumir que asignar el mismo número de filas reparte la red; tampoco elegir el corte de prueba como óptimo, porque desequilibra el terreno. Repartir según costo medido de celdas, controles, aristas, procedencia y subpasos. Reutilizar halos por filas para terreno; agregar intercambio disperso persistente de IDs, estados y transferencias para aristas de red, cruces y contactos, incluso cuando los extremos no sean ranks vecinos. Cada cruce tiene un propietario y réplicas de solo lectura. Un propietario determinista por arista calcula una propuesta; si el donante es remoto, su propietario necesita todas las propuestas y fija su escala antes de confirmar la transferencia a ambos extremos. Puede evitarse una fase haciendo cálculo de propuestas reproducible en el rank donante a partir de estados fantasma; persistir una sola transferencia comprometida. Sincronizar estados/fracciones disponibles, proponer, limitar una vez, confirmar y actualizar. Versionar el orden de suma o fijar tolerancias de FP64 para equivalencia entre particiones.

Representación sugerida: SoA plana `area,z,V,available,next,owner,type`; aristas `left/right,K,type` y lista CSR por control (`offset,edge,sign`); tablas compactas `cell→fragmentos`. OpenMP: fases con barrera (una arista por iteración para propuestas; un control por iteración para suma/escala; una arista para compromiso; gather por control para actualizar) sin scatter escrito concurrentemente. Preservar mismo núcleo secuencial, OpenMP, OpenMPI e híbrido; comprobar con un Master y dos Workers como mínimo y después en tres nodos virtuales independientes con el Compose existente. Estos son requisitos de la futura integración, no pruebas ejecutadas aquí.

## 15. Impacto sobre funcionalidades existentes

| Función | Reutilizar | Adaptar para calles |
|---|---|---|
| Corrientes y acumulación | Integración temporal y balance | Q firmado por arista, flechas tangentes y descripción de divergencia/confluencia; acumulado como volumen transferido, no velocidad ni D8. Evitar confundir caudales de arista con tránsito por tramo. |
| Procedencia | Mezcla proporcional del donante, cuatro fuentes y cierre | Volúmenes por control, etiquetas por fragmento de lluvia y halos dispersos. |
| Pico, llegada y duración | Definiciones y umbral parametrizable | Reducir por tramo e intersección, integrar duración sobre subpasos y sumar longitud afectada, no contar celdas de 900 m². |
| Resultados y perfiles | Estados, cuota, borrado, replay y separación de cuadros/evento | Esquema versionado, catálogo de geometría inmutable, buffers indexados por ID y rutas por calle; conservar lectura de corridas territoriales. |
| Rendimiento | Medidas, afinidad, RSS, tiempos y fases | Comparar solo firmas equivalentes de modelo, red, máscara, geometría, DEM, parámetros, subpasos y análisis. No usar el cambio de modelo como speedup numérico. |
| Drenaje manual / automático | Flujos de selección en un desarrollo posterior | Hoy se basa en celdas, perfiles y capacidad por volumen territorial; las alternativas viales requieren captación por tramos/nodos, descargas tipadas y referencia vial equivalente. No comparar beneficios entre modelos por la misma altura; mantener ámbito territorial actual hasta validar. |

**Frontend propuesto.** Dentro de **Simulación de inundaciones**, selector **Modelo de circulación: Territorial / Calles urbanas**. En modo vial mostrar líneas coloreadas por profundidad media en cm, escala secuencial legible, flechas tangentes con signo y aclaración de que no son velocidad, y selección por ID/nombre cuando exista. Ficha: media en el cuadro, máximo medio del evento, llegada, duración, ancho usado/procedencia, cota y pendiente aproximadas. Resumen: longitud y porcentaje de red afectada con denominador visible, tramos de mayor pico y duración. Distinguir «en este cuadro» de «en algún momento del evento». Viviendas y parques no se dibujan como calles inundadas; una capa territorial opcional con otra leyenda explicaría aportes desde fuera. Las clases de color no representan seguridad, transitabilidad ni alertas oficiales. Sin cambios en la interfaz de esta etapa.

## 16. Estimación de recursos

La red obtenida tiene **6.002** controles viales, **6.813** aristas viales, **17.304** contactos y **8.033** celdas tocadas, cuyos residuales pueden reutilizar el arreglo de celdas. Indicativamente, 200 B por control (estado, buffers, indicadores y cuatro fuentes con fracciones) = **1,15 MiB**; 40 B por arista/contacto (índices, coeficientes, propuesta y transferencia) = **0,92 MiB**; dos referencias CSR de 8 B por arista más offsets = **~0,42 MiB**. Total incremental del núcleo de red **~2,5 MiB** en conjunto si se evita copiar el grafo entero en cada rank, sin contar geometrías, buffers de E/S, réplicas, campos adicionales para residuales o agregación de rank 0. En la partición igual de tres, casi todo este costo vial recae en un rank. El principal riesgo de tiempo es volver a barrer el ráster completo con cada subpaso. No son mediciones de CPU/RAM ni benchmarks.

Guardar un campo FP32 para 6.002 controles cuesta ~23,45 KiB; ocho campos por cuadro × 60 cuadros, ~11 MiB sin compresión, más geometría compartida, finales y capas territoriales. Cuatro métricas de evento × FP32, ~94 KiB; final FP64 ~47 KiB. Derivar mapas bajo demanda y persistir sumas o medias de intervalo para corrientes, no todas las transferencias de cada paso. Reutilizar la idea de perfiles **Completo** (cuadros), **Rendimiento** (final y balance; misma carga entre modos comparables) y **Evaluación ligera** (final y métricas de evento, con procedencia opcional). Una corrida híbrida terreno–calles puede seguir generando salidas ráster costosas; estimarlas antes de lanzar y compartir geometrías y DEM inmutables sin duplicar escenas. El paso de cálculo, el calendario de cuadros y la reproducción del visor son independientes.

## 17. Comparación de alternativas

| Alternativa | Viabilidad, datos y límites físicos | Implementación y paralelismo | Memoria, disco, utilidad y riesgo |
|---|---|---|---|
| **A. Diagnóstico vial sobre ráster** | Alta ahora: basta OSM + salidas compatibles. Debe ponderar longitudes en cada celda, con resolución de 30 m y sin confundir coincidencia con flujo vial. No requiere rasantes o anchos salvo métricas de área. | Baja; postproceso por tramos, reutiliza las cuatro modalidades sin tocar OpenMP/MPI. | Bajo costo adicional; útil como línea base y visor contextual. Riesgo bajo, pero no cumple el objetivo de cambiar circulación. |
| **B. Territorial restringido por fracciones/máscaras viales** | Moderada; permite balance si las áreas y caras se particionan, pero el mismo volumen por celda mezcla vías distintas y puede unirlas por error. Requiere fracciones abiertas y barreras sin resolución suficiente. | Media; reutiliza grilla, stencil y halos, pero cambia áreas, límites por paso y ecuaciones de caras urbanas. | RAM/campos urbanos moderados y persistencia ráster similar; riesgo medio de alterar resultados y drenaje. Útil como variante económica, débil para intersecciones y vías cercanas. |
| **C. Red vial acoplada al terreno** | Favorable como exploración: existen geometría y conectividad; altas incertidumbres de rasante, ancho, rugosidad y contactos. Conservación comprobada en piloto, falta demostrar el continuo cerro–ciudad en dominio acoplado. | Alta; almacenamiento por control, subpasos, contrato de aristas y halos dispersos. Progresión secuencial → OpenMP → OpenMPI/híbrida. | Memoria de red pequeña frente al ráster; mayor costo temporal y riesgo de integración. Alta utilidad para estudiar intersecciones, sensibilidad, inversión de flujos y corredores, si se mantiene como modalidad separada con métricas propias. |

## 18. Limitaciones

- **Cobertura:** sin inventario vial oficial ni cotejo de campo de geometría, niveles, canales, doble calzada y superficie. Los extremos y cruces reflejan el snapshot y el filtro. El área complementaria no es un inventario catastral.
- **Altimetría y parámetros:** ANADEM de 30 m no resuelve rasantes, obstáculos ni pendientes transversales; mediciones inexistentes de ancho, bordillos y condiciones de escurrimiento. No se calibró `Dv`, `Dx`, pérdidas ni umbrales contra eventos. Las cotas y pendientes OSM–ANADEM son aproximaciones representativas, no datos medidos sobre calzada.
- **Alcance:** el piloto cerró el borde, no incluyó caras laterales residuales, no probó drenajes existentes y aplicó lluvia uniforme hipotética. No se probaron MPI, rendimiento extremo, infraestructura de despliegue ni observaciones históricas. El balance valida implementación, no exactitud física ni seguridad vial.
- **Reproducibilidad:** el snapshot exacto queda local e ignorado por Git; una nueva consulta obtiene el OSM disponible en ese momento. La verificación del contexto territorial del piloto depende de la corrida local; si no está, la geometría y los ensayos igual se pueden reproducir con el DEM y el XML. No se requiere ninguna acción del usuario para usar la entrega local. Para conclusiones físicas, se requieren levantamientos selectivos de rasante/ancho, confirmación de pasos a desnivel, conexiones a terreno y observaciones de eventos.

## 19. Recomendación de implementación definitiva

1. **Confirmar C para uso académico y mantener A como control.** Congelar red, máscara, DEM, criterios de selección, anchos y mecanismo de exportación con versión/hash. Comparar la señal del piloto con el diagnóstico A antes de ampliar, usando mismos umbrales y aclarando que la hidráulica difiere. Priorizar intersecciones, tramos cortos, cruces excluidos y sectores donde cambia el signo de pendiente entre métodos.
2. Diseñar un núcleo secuencial optativo con partición de áreas, residual y aristas de intercambio; verificar con estados de equilibrio, nodos pequeños, entradas exteriores, lluvia exclusiva de serranía, salida de calles hacia terreno y ausencia de atajos entre calles contiguas. Conservar regresiones del modo territorial. Hacer sensibilidad cruzada a cotas, anchos, pérdidas, conductancia y paso y definir intervalos de validez, no una calibración por coincidencia visual.
3. Solo tras esos controles, diseñar el contrato de resultados, introducir OpenMP y luego MPI/híbrido con particiones que crucen red y chequeos equivalentes por fuente y fase. Integrar el selector dentro de la vista actual y dejar la evaluación de drenaje vial para cuando existan referencias y objetivos propios.

**Entregables:** [instrucciones y formatos](validation/urban_runoff/README.md), `settings.json`, `fetch_osm.py`, `analyze.py`, `prototype.cpp` y `summarize.py` bajo `validation/urban_runoff/`. En `local/` están el XML y su procedencia, `metrics.json`, los GeoJSON de inventario/máscara/grafo/piloto, particiones por celda, archivos de entrada C++ y balances/estados de ejecución. Un segundo procesamiento sin descargar datos reprodujo byte a byte seis archivos representativos, incluyendo métricas, red, áreas y balance C++. La validación termina aquí.
