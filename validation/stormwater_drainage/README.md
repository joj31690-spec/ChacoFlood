# Validación independiente de receptores y búsqueda de drenaje

Desde `~/ChacoFlood`, con el entorno existente (NumPy, Rasterio, PyProj, Pillow y dependencias del backend):

```sh
.venv/bin/python -B validation/stormwater_drainage/spatial.py
.venv/bin/python -B validation/stormwater_drainage/check_search.py
```

La primera orden usa el recorte IGN local, no incluido en Git. Si se dispone de la copia de referencia, debe estar en `validation/stormwater_drainage/frontier_ign_local.geojson`. `--refresh-ign` permite obtener un nuevo contraste bajo las condiciones del proveedor: solicita el WFS y guarda solo la parte dentro del recorte. El filtro `bbox` selecciona entidades, no recorta su geometría. El archivo registra solicitud, entidad, atributos y fecha de extracción. No se verificó una licencia específica de republicación para esa capa del IGN; la geometría y el mapa superpuesto no se distribuyen. El contraste mide distancias OSM→IGN, no discrepancias jurídicas. Véase [Datos](../../docs/datos.md#calles-urbanas-y-alcantarillado).

La fuente OSM congelada ya existe en `validation/urban_runoff/local/yacuiba.osm`; el script verifica su SHA-256 con `data/urban/generated/manifest.json`. La reproducción usa ese archivo exacto, no el mapa actual; la URL de extracción y la atribución figuran en los GeoJSON. Si no está disponible, un nuevo recorte con la URL `https://api.openstreetmap.org/api/0.6/map?bbox=-63.72,-22.06,-63.64,-21.97` sería otro snapshot y no satisface la comprobación de identidad. Datos OSM © OpenStreetMap contributors, ODbL 1.0. Se usa ANADEM v1.0 ya preparado (Laipelt et al., CC BY 4.0), los diagnósticos ráster alineados, `geometry-70.geojson` ya generado y los campos residuales de la corrida urbana `0021a7288628486ca860fabb8d9da286`. No se vuelven a producir esos insumos.

| Archivo | Contenido |
|---|---|
| `waterways.geojson`, `receptor_inventory.csv` | Geometrías y fichas por vía; mediciones de cota, pendiente, D8, acumulación y residual al punto más próximo a cualquier eje. Columnas de longitud referidas al recorte; `clear_north_piece_m` es una estimación conservadora de las piezas completas que superan el margen, no la longitud exacta de una intersección con un buffer. |
| `connections.geojson` | Una aproximación ilustrativa por vía que pasó el cribado, con punto, conector, grado del nodo y muestra residual. Se prueban extremos e intersecciones de grado ≥3; radios de 60 m exploratorios. D8 mide tránsito en la máscara y separadamente entrada/reentrada cuando antes estuvo fuera. |
| `frontier_osm.geojson`, `frontier_ign_local.geojson` | Cadena OSM y recorte oficial para contrastarla, no polígonos legales. |
| `coverage.json`, `validation_map.png` | Conteos, longitudes, componentes, comparación fronteriza y mapa independiente en UTM. |
| `search_observations.json` | Planificación sin simulación sobre referencias existentes. Indica candidatos emitidos y consumidos, descartes instrumentados, rutas admitidas y posición respecto de la línea OSM local. El script usa los puntos de instrumentación de `96e4711`; si cambia el buscador, revisar anclas antes de interpretar los contadores. |

Todos los archivos se generan en este directorio. No se escribe en `results/` ni se lanza el motor. Véase [el informe](../../CONTEXTO_ALCANTARILLADO_PLUVIAL.md) para interpretación y límites.
