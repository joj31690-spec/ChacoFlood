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

El directorio `raw/` se usa para reprocesar, no en ejecución. Si ya dispone de los derivados, monte un directorio con `metadata/` y `processed/` mediante `CHACO_DATA_DIR`, en solo lectura dentro de Compose. FastAPI deriva las máscaras de lluvia del terreno y la configuración; el usuario no tiene que descargar máscaras ni resultados. OpenStreetMap no es insumo del motor.
