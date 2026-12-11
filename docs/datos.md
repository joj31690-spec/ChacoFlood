# Datos geográficos

## Fuente y condiciones de uso

Use [ANADEM v1.0, ANADEM: A Digital Terrain Model for South America](https://portal.opentopography.org/raster?opentopoID=OTSDEM.082025.4674.1), de Laipelt et al., UFRGS y ANA, distribuido por OpenTopography. El [artículo](https://doi.org/10.3390/rs16132321) describe la corrección del sesgo de vegetación de Copernicus GLO-30. El catálogo declara [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): permite compartir y adaptar con atribución, enlace a la licencia e indicación de cambios. Cite también a OpenTopography según su [política de atribución](https://opentopography.org/citations). En ChacoFlood se recorta el original y se remuestrea para la grilla métrica; las capas diagnósticas y capturas de relieve son derivados. Git no incluye los rásteres. Las condiciones de ANADEM no se extienden a OpenStreetMap ni a los productos alternativos descritos en el [informe inicial](../VALIDACION_TECNICA.md).

## Dominio vigente

| Propiedad | Valor |
| --- | --- |
| Original | GeoTIFF optimizado para la nube (COG), EPSG:4674, resolución angular aproximada de 0,000269495°, nominal de 30 m; cotas en m respecto de EGM2008 |
| Extensión solicitada (oeste, sur, este, norte) | `[-63.94, -22.18, -63.52, -21.85]` en WGS 84, zona de Yacuiba |
| Grilla alineada | EPSG:32720; `402840, 7546920, 446400, 7583700` m; 30 m por lado |
| Tamaño de grilla | 1.226 filas × 1.452 columnas; 1.780.152 celdas válidas; 1.602,1368 km² |

[config/domain.json](../config/domain.json) fija la fuente, la extensión y el CRS. [config/simulation.json](../config/simulation.json) define las regiones de lluvia. No cambie la extensión ni el tamaño de celda para reproducir el dominio publicado.

## Obtener y comprobar el recorte

Siga el [paso de preparación del README](../README.md#2-preparar-los-datos). `scripts/prepare_terrain.py --download` usa peticiones HTTP por rango al COG configurado. Solo lee la ventana necesaria con margen y guarda unos 5 MiB en `data/raw/`. Si el entorno bloquea las peticiones por rango, copie `anadem_yacuiba_native.tif` **y** `anadem_yacuiba_native.json` de una preparación del mismo dominio y ejecute el script sin `--download`. El script registra y comprueba la URL de origen del TIFF y exige cobertura completa de la grilla métrica.

El proceso reproyecta la elevación por interpolación bilineal, sin rellenar depresiones, y genera unos 19 MiB de derivados. `data/metadata/terrain.json` registra el afín, la cobertura, las estadísticas y el SHA-256 del recorte local. Después de preparar:

```bash
git diff -- data/metadata/terrain.json
sha256sum data/raw/anadem_yacuiba_native.tif
```

Compare `grid`, `native.window_col_row_width_height` y `native.stats` con los [metadatos de referencia](../data/metadata/terrain.json). El recorte de referencia tiene SHA-256 `98e3347c3976db3c1f94532cd6205d79129272e79fdc2ef402f77b2f216b9a1f`. La suma identifica el archivo TIFF exacto; otra versión de GDAL o del compresor puede cambiar bytes sin cambiar celdas. Una diferencia inesperada merece revisar los metadatos y los valores de elevación antes de reemplazar el terreno de una corrida. No suba los archivos generados al repositorio.

## Productos que consume la aplicación

| Ubicación bajo `data/` | Uso |
| --- | --- |
| `metadata/terrain.json` | Grilla, límites, área de interés, crédito y configuración de capas. |
| `processed/elevation.tif` y `processed/slope.tif` | Consulta puntual y arranque con diagnóstico disponible. FastAPI convierte la elevación a la entrada binaria del motor. |
| `processed/elevation.png` y `processed/slope.png` | Capas de diagnóstico y comprobación de disponibilidad, proyectadas para la web. |
| `processed/d8.tif` y `processed/contributing_cells.tif` | Dirección y acumulación topográficas. La búsqueda automática usa acumulación cuando coincide con el DEM de referencia. |
| `processed/local_minima.tif` | Salida auxiliar de preparación; no es una capa del visor ni un requisito para simular. |

El directorio `raw/` se usa para reprocesar, no en ejecución. Si ya dispone de los derivados, monte un directorio con `metadata/` y `processed/` mediante `CHACO_DATA_DIR`, en solo lectura dentro de Compose. FastAPI deriva las máscaras de lluvia del terreno y la configuración; el usuario no tiene que descargar máscaras ni resultados. El TIFF `data/processed/elevation.tif` de referencia tiene SHA-256 `fe684af749ab1ee3c566620deb35ddb1bf58c8c4107652052f637cf41e293ea6`. El catálogo de alcantarillado guarda otra huella, la de los valores FP32 de la grilla, no la del contenedor TIFF.

## Calles urbanas y alcantarillado

© [Colaboradores de OpenStreetMap](https://www.openstreetmap.org/copyright), [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). La red y los catálogos derivados de OSM que se distribuyen conservan esa licencia. Las [teselas del mapa base](https://operations.osmfoundation.org/policies/tiles/) son opcionales y tienen condiciones de servicio separadas. El motor no consulta OSM: recibe una topología previamente preparada.

1. Con ANADEM preparado, instale Shapely 2.1.2 en el entorno de preparación. Para identidad exacta, obtenga del custodio de la evidencia `yacuiba.osm` y `source.json` del snapshot del 10 de diciembre de 2026 a las 04:48 UTC y póngalos en `validation/urban_runoff/local/`. El SHA-256 del XML validado es `3a925e646eac7df8395176b57b8e7dd1410d953f2de944753772cda5e9176881`. El extracto local no se publica con Git. Para una red nueva, `fetch_osm.py` consulta la [caja original](https://api.openstreetmap.org/api/0.6/map?bbox=-63.72,-22.06,-63.64,-21.97) y escribe ambos archivos si no existen; la respuesta actual no reproduce el snapshot histórico.
2. Genere `metrics.json` para los mismos datos, y prepare las tres variantes productivas:

   ```bash
   .venv/bin/python -m pip install shapely==2.1.2
   # Solo si no tiene snapshot y acepta una red nueva:
   # .venv/bin/python validation/urban_runoff/fetch_osm.py
   .venv/bin/python validation/urban_runoff/analyze.py
   .venv/bin/python scripts/prepare_urban.py
   ```

3. El motor vial necesita `data/urban/generated/` con los contratos `network-*.txt`, geometrías `geometry-*.geojson` y `manifest.json` de esa preparación. El catálogo congelado [`config/stormwater-yacuiba-v1.json`](../config/stormwater-yacuiba-v1.json) incluye las huellas de terreno, geometría y red aceptadas. Una red obtenida hoy puede servir para calles, pero no habilita el catálogo congelado si no coincide. No sustituya sus hashes. Si dispone del paquete exacto ya preparado puede instalarlo sin regenerar. Véanse [la implementación](../IMPLEMENTACION_ALCANTARILLADO_PLUVIAL.md#catálogo-y-restricciones) y [las notas de validación espacial](../validation/stormwater_drainage/README.md).

IGN Argentina (`ign:linea_de_limite_FA004`, WFS) se usó para contraste local, no como insumo de ejecución. No se verificó el permiso de republicación de esa capa; el recorte y su mapa superpuesto quedan locales. El catálogo productivo conserva distancias escalares, no la geometría IGN. Las fuentes topográficas alternativas se documentan en el [informe inicial](../VALIDACION_TECNICA.md) y no intervienen en la versión final.

Git incluye fuentes, configuraciones, metadatos y evidencias pequeñas. Excluye rásteres y redes generados, snapshots locales, simulaciones y catálogos de resultados, cachés, dependencias instaladas, binarios, exportaciones Docker y las claves SSH generadas en volúmenes o mantenidas localmente. No hace falta publicar ni regenerar corridas completas para comprobar la instalación.
