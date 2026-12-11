# Validación local de escorrentía urbana

Resultados e interpretación: [informe principal](../../VALIDACION_ESCORRENTIA_URBANA.md). Los scripts no importan el backend ni compilan el ejecutable de producción. Ejecute desde la raíz del proyecto, con el DEM preparado en `data/processed/elevation.tif`.

## Reproducir

El preproceso requiere Python ≥3.10, NumPy, Rasterio, PyProj y Shapely 2.1.2. Los tres primeros módulos geoespaciales están en el entorno local del proyecto. Instale Shapely en un directorio de validación (la primera descarga puede tardar) y añádalo a `PYTHONPATH`:

```sh
.venv/bin/python -m pip install --no-deps --target /tmp/opencode/chacoflood-geo shapely==2.1.2
# Solo si no existe el snapshot local:
.venv/bin/python validation/urban_runoff/fetch_osm.py
PYTHONPATH=/tmp/opencode/chacoflood-geo .venv/bin/python validation/urban_runoff/analyze.py
g++ -std=c++17 -O2 -Wall -Wextra -Wconversion -Werror -pedantic \
  validation/urban_runoff/prototype.cpp -o validation/urban_runoff/local/prototype
validation/urban_runoff/local/prototype validation/urban_runoff/local/run validation/urban_runoff/local
.venv/bin/python validation/urban_runoff/summarize.py
```

Use otra ruta temporal existente si no tiene `/tmp/opencode`. La consulta de OSM usa `curl`, verifica XML y conserva `source.json`; no sobreescribe un snapshot. Si ya existe `local/` con XML, no vuelva a descargarlo para reproducir los números. Al ejecutar el binario sin el segundo argumento posicional (`PILOT_DIR`) se ejecutan solo los casos sintéticos. `settings.json` versiona los supuestos cartográficos; `prototype.cpp` y `run_balance.csv` registran los de integración y forzamiento.

## Abrir los resultados

| En `local/` (ignorado por Git) | Contenido |
|---|---|
| `yacuiba.osm`, `source.json`, `metrics.json` | Snapshot, metadatos y auditoría. |
| `street_mask.geojson`, `mapped_highways.geojson` | Máscara y geometrías OSM de inventario; incluyen clases y objetos excluidos de hidráulica. |
| `city_segments.geojson`, `city_nodes.geojson`, `city_cell_areas.csv` | Tramos, nodos con grado y fragmentos efectivos en DEM, más sus residuales, con fila/columna base cero. |
| `pilot_extent.geojson`, `pilot_segments.geojson`, `pilot_nodes.geojson`, `pilot_cell_areas.csv` | Recorte piloto y red correspondiente; el CSV de áreas lista las celdas con huella vial (el solver también conserva las celdas enteras del recorte sin huella). |
| `pilot_{base,narrow,wide}.txt` | Controles y aristas indexadas para el binario. Cabecera `N E`; N líneas `id area_m2 z_m es_tramo`; E líneas `i j factor tipo` (`road` o `exchange`); índices base cero. |
| `run_balance.csv`, `run_depths.csv`, `pilot_summary.json` | Libro de masa y configuración, volúmenes/profundidades/indicadores por control, y agregados de longitud y sensibilidad. |
| `pilot_simulated.geojson` | Base fina hipotética, en cm y con métricas temporales al umbral de 5 cm. Abrir junto a `pilot_extent.geojson` en un SIG local. |

GeoJSON se exporta en WGS84, con cálculo de áreas, distancias y longitudes en EPSG:32720. Los nombres de archivos no identifican una obra de drenaje, una inundación observada ni un límite oficial. **© OpenStreetMap contributors**, [ODbL 1.0](https://www.openstreetmap.org/copyright). **ANADEM v1.0**, Laipelt et al. · UFRGS/ANA vía OpenTopography, CC BY 4.0.
