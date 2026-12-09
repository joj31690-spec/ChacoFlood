# Evaluación de drenaje

Seleccione una simulación sin intervención en **Evaluación de drenaje**. Si conserva el terreno y la máscara originales pero no tiene los análisis necesarios, pulse **Reproducir referencia con análisis**. La copia mantiene las condiciones físicas. Si la referencia tenía solo el final, agrega un calendario de guardado. Si faltan los archivos originales, cree una referencia nueva.

Marque el inicio y los puntos intermedios. Pulse **Marcar descarga** y señale el destino. La propuesta conserva los vértices WGS84, su proyección al CRS de cálculo y las celdas ordenadas con un tramo de longitud positiva. Las coincidencias en bordes se resuelven con celdas semiabiertas; no se cuenta un mero toque de esquina. Se rechazan tramos fuera del dominio o sobre NoData. Las celdas repetidas se cuentan una vez y se excluye el receptor. La descarga externa requiere una celda válida del perímetro. Puede arrastrar vértices al editar el recorrido y guardar el resultado como otra alternativa. Un ascenso en el DEM exige aceptar el supuesto de transferencia idealizada.

### Modo manual

En **Captación**, seleccione **Continua** o un vértice intermedio que marque el fin de la captación. Después de ese vértice, el trazado solo indica por dónde pasaría la conducción. El perfil longitudinal muestra cada cruce del DEM, incluidas revisitas y descarga, sin ajustar las cotas. Si edita la geometría, el visor vuelve a validarla y pide aceptar de nuevo los ascensos.

La capacidad inicial divide el mayor volumen simultáneo guardado en los donantes entre el plazo hipotético de evacuación (300 s por defecto). El volumen muestreado es el área de celda por la suma de profundidades del mismo cuadro. La sugerencia no estima un caudal transversal, reposición futura ni una capacidad constructiva. Si falta agua en las muestras, use una capacidad manual. **Buscar capacidad** ensaya valores discretos sobre el mismo trazado y ordena primero la menor capacidad ensayada que cumple los límites elegidos.

### Modo automático

**Buscar alternativas** permite elegir el área de interés predeterminada, la zona visible del mapa o un rectángulo marcado en el mapa. La máscara de evaluación difiere del polígono de lluvia urbana. El presupuesto total se configura con `max_drainage_evaluations`.

La búsqueda determinista agrupa las celdas inundadas de la zona objetivo en sectores conectados por cuatro caras. Prioriza sectores por una combinación de extensión, pico y duración, con peso adicional dentro del área de interés académica. Usa tránsito o actividad, orientación de corrientes y conectividad D8. Usa acumulación topográfica si corresponde al DEM de referencia. Propone una captación corta transversal y busca conducciones a receptores internos con Dijkstra sobre cuatro vecinos. El costo aumenta con la distancia, los ascensos y el tránsito en la trayectoria. Descarta receptores afectados o con retorno D8 cercano a donantes o celdas afectadas. D8 es un filtro topográfico y no demuestra causalidad ni seguridad.

El recorrido automático debe quedar en el territorio autorizado. Por defecto es la zona objetivo; las opciones permiten limitarlo al área de interés o permitir una extensión exterior. La longitud y los ascensos también se pueden acotar; los ascensos requieren habilitación explícita. El modo automático propone solo descargas internas. Puede editar la propuesta y elegir una descarga externa válida en el modo manual.

El lote reutiliza la referencia como control, ejecuta una intervención a la vez y conserva las corridas completas si se detiene. El ranking incluye solo las alternativas que cumplen la reducción mínima en la zona objetivo (absoluta o porcentual) y el límite de área nueva o agravada en el dominio. Los demás intentos muestran el criterio incumplido. **Mayor protección** ordena por reducción neta. **Menor intervención** ordena por longitud y capacidad. **Equilibrado** minimiza el área nueva y agravada menos la reducción neta. Hay agravamiento si una celda inundada en ambos escenarios aumenta su pico en al menos 0,01 m o su duración en al menos 10 s. El entorno de descarga tiene radio de 150 m. Cuando no hay máximos exactos para ambas máscaras, se muestran los máximos de los cuadros comunes guardados, que pueden reducirse al final. El área que se inundó durante el evento sí usa todos los pasos.

Seleccione una alternativa para ver el mapa de diferencias, los indicadores o para ejecutar el perfil completo. El servicio coteja el final, pico, llegada y duración con la evaluación ligera. Las alternativas forman parte del catálogo y se gestionan como otros resultados. Los intentos publicados permiten recuperar la última búsqueda del catálogo tras reiniciar el servicio. No se verifican predios, infraestructura, fronteras, permisos ni viabilidad constructiva.

## Modelo en el motor

Cada paso resuelve primero el intercambio superficial. Sobre el estado resultante, sea `Vdisponible` la suma de los volúmenes de todas las celdas de captación. Si la suma es positiva, cada donante entrega la fracción `min(1, Qd × dt / Vdisponible)` de su agua y de cada componente de procedencia. Se aplica una sola capacidad al drenaje. La descarga interna suma lo retirado al receptor y participa en el flujo superficial del siguiente paso. La descarga externa se registra aparte de las salidas naturales. Los máximos, llegadas y duraciones leen el estado posterior a la descarga. Las corrientes y el tránsito siguen midiendo solo el flujo superficial.

La transferencia es instantánea. No calcula tiempo de viaje, pérdidas, almacenamiento en el canal ni dimensiones constructivas. El desnivel procede del DEM de 30 m. La transferencia ascendente no representa un canal por gravedad y la salida externa no permite conocer efectos aguas abajo. El acumulado puede contar agua recirculada.

OpenMP usa el mismo cálculo; la captación y la escritura de un único receptor ocurren fuera de las regiones paralelas. En MPI cada rank procesa sus donantes. Una reducción de un escalar obtiene la disponibilidad global y, si hay agua, otra reduce el volumen captado y hasta cuatro componentes. Solo el dueño del receptor escribe la descarga. Sin capacidad positiva no hay reducciones de drenaje por paso. `drain_comm_s` registra esas reducciones aparte de los halos. El máximo simultáneo del dominio y del área de interés usa recuentos locales por paso y una única reducción al final.

## Archivos y lectura de resultados

El argumento `--drainage archivo.txt` lee una cabecera `CHACO-DRAIN-1`, seguida de `capacidad_m3_s internal|external celda_descarga número_celdas`, y luego los índices de captación separados por espacios o saltos de línea. Use índices globales `fila × columnas + columna`, desde cero. Ejemplo para una grilla de al menos tres celdas válidas:

```text
CHACO-DRAIN-1
5 internal 2 2
0
1
```

Solo rank 0 necesita acceder al contrato. `--aoi-mask` acepta un byte 0 o 1 por celda. `drainage.csv` registra la captación y descarga de cada paso, el caudal medio, el acumulado y las fuentes si están habilitadas. `frames.csv` y `sources.csv` llevan el balance; `external_m3` y `drain_external_m3` registran la descarga externa. FastAPI guarda la geometría y el vínculo con la referencia. Genera imágenes de diferencias bajo demanda y exporta deltas sin el corte visual en GeoTIFF.

Las diferencias son `intervención − referencia`. El área instantánea usa el mismo instante. El área del evento cuenta todas las celdas que llegaron al umbral, aunque se hayan inundado en momentos distintos. El máximo simultáneo está disponible por paso en las corridas nuevas con indicadores temporales. Si falta en una referencia anterior, la comparación indica que el máximo utiliza solo los instantes guardados de ambas corridas. La diferencia de máximos por celda no supone simultaneidad.

## Comprobaciones

Las cifras de esta sección corresponden a los ensayos nativos recogidos en el [checkpoint anterior a Docker](https://github.com/joj31690-spec/ChacoFlood/tree/checkpoint-pre-docker). Consulte la [guía de comprobaciones](docs/verificacion.md) para la versión actual.

`make -C engine simulators` y `.venv/bin/python -m scripts.check_drainage --full` comprueban capacidad cero, disponibilidad inferior y superior al límite, capacidad compartida, descargas internas y externas, mezcla de cuatro fuentes, donantes y receptor en distintos ranks, geometría inválida y efectos adversos. Cambiar el intervalo de guardado no alteró el estado final ni la serie de captación del caso sintético. Reducir el paso de 1 a 0,5 s cambió la profundidad final un máximo de 0,000399 m; el siguiente refinamiento a 0,25 s cambió 0,000174 m. Las matrices se comparan con tolerancias absoluta y relativa de `2e−7` para tener en cuenta las exportaciones FP32; los acumulados comparables, con `rtol=1e−9`, `atol=1e−8 m³`. El motor comprueba los residuos contra `1e−8 × max(1 m³, aporte inicial y bruto)` y el cierre por celda con procedencia contra `1e−9 × max(1 m³, volumen)`.

El ensayo ANADEM procesó 1.226 × 1.452 celdas válidas en cada modalidad. Se usaron 60 mm/h uniformes durante 600 s, 900 s totales, 20 % de pérdidas, terreno seco, `k=1 m²/s`, `dt=15 s`, guardado cada 300 s y salida libre. El trazado de prueba partió de la celda de mayor acumulación D8 del área de interés (761, 801); esa celda no tenía continuación D8 y el ensayo colocó la descarga 15 celdas al este. La ruta de 450 m, con 15 celdas de captación y 20 m³/s de capacidad hipotética, transfirió 797,339 m³ en las cuatro modalidades. La diferencia de profundidades máximas por celda fue de −0,35762 a +0,47644 m. Dos celdas dejaron de alcanzar 0,05 m y ninguna lo alcanzó por primera vez; el aumento sí ocurrió en celdas que ya se inundaban.

| Modalidad local | Ranks × hilos | Residuo final (m³) | Mayor residuo absoluto por fuente (m³) |
| --- | ---: | ---: | ---: |
| Secuencial | 1 × 1 | 8,055 × 10⁻⁵ | 1,766 × 10⁻⁴ |
| OpenMP | 1 × 2 | 8,055 × 10⁻⁵ | 1,664 × 10⁻⁴ |
| OpenMPI | 3 × 1 | −3,075 × 10⁻⁵ | 6,026 × 10⁻⁵ |
| Híbrida | 2 × 2 | −4,670 × 10⁻⁵ | 1,707 × 10⁻⁵ |

La ejecución secuencial de ese ensayo, con todos los análisis y sin imágenes, registró 446.800 KiB de RSS máximo. Las referencias anteriores de 212.076 y 445.220 KiB están en [SIMULADOR.md](SIMULADOR.md). Corresponden a configuraciones distintas.

En Chromium se reprodujo una referencia que no tenía análisis, se dibujó una intervención y se recuperó la comparación guardada. Se verificaron las capas de diferencias, la reproducción, la consulta de procedencia y el rechazo de una descarga externa interior. El relieve y el resultado conservaron el mismo rectángulo tras cambiar de apartado, redimensionar y arrastrar el mapa. El resultado local siguió visible con las teselas de OpenStreetMap bloqueadas. En una vista de 958 × 420 px, un escenario de lluvia uniforme mostró 20, 46 y 129 símbolos en baja, normal y detallada, respectivamente. En zoom máximo, el modo normal mostró 122 símbolos en la vista ensayada. Estas cifras dependen del intervalo y la extensión visibles.
