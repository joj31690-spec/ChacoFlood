# ChacoFlood · Validación técnica inicial

> Informe histórico de la etapa nativa. Las herramientas y mediciones corresponden a ese entorno. Para el arranque y la verificación actuales, consulte el [README](README.md) y la [guía de comprobaciones](docs/verificacion.md).

**Resultado: satisfactorio para continuar con el prototipo académico.** Se descargó y procesó terreno real de Yacuiba, se verificó la conservación del volumen en C++ y se probó un visor local. Quedan pendientes la delimitación hidrológica, la calibración y la simulación distribuida.

## Entorno comprobado

Ubuntu 22.04 x86-64 sobre KVM, cuatro CPU disponibles, 7,8 GiB de RAM y 13 GiB libres al inicio. Python 3.10.12 ejecutó la preparación y FastAPI; Node 24.20.0 y pnpm 11.24.0 compilaron React/TypeScript con Vite. G++ 11.4 y Make 4.3 compilaron las referencias C++17 secuencial y OpenMP. `mpic++` y `mpirun` de OpenMPI 4.1.2 verificaron el intercambio entre ranks; `mpicc` compiló una prueba C que verificó dos ranks locales. `/usr/bin/time` devolvió tiempo y RSS en una ejecución de prueba. Rasterio usó GDAL 3.10.3; PyProj usó PROJ 9.5.1. Brave abrió el visor mediante automatización. `ip` mostró las interfaces locales y `ssh` está disponible; no hubo prueba remota.

## Elevación y dominio

| Fuente | Acceso y decisión |
|---|---|
| [ANADEM v1.0](https://portal.opentopography.org/raster?opentopoID=OTSDEM.082025.4674.1) | **Seleccionado.** Recorte leído mediante peticiones de rango al COG de OpenTopography, guardado como GeoTIFF y reabierto para procesarlo. No se descargó el mosaico continental. Laipelt et al., [DOI](https://doi.org/10.3390/rs16132321), UFRGS y ANA, vía OpenTopography, CC BY 4.0. Corrige sesgo de vegetación de Copernicus; no garantiza resolver edificios, bordillos o alcantarillas. |
| [FABDEM V1.2](https://research-information.bris.ac.uk/en/datasets/fabdem-v1-2/) | Catálogo accesible. El repositorio de archivos de Bristol agotó el tiempo de espera y el reintento con `curl` agotó el plazo de resolución. No se abrió ninguna tesela. CC BY-NC-SA 4.0; permite uso académico no comercial bajo sus términos. Alternativa para comparar el efecto de corregir edificios y vegetación. |
| [Copernicus GLO-30](https://registry.opendata.aws/copernicus-dem/) | AWS devolvió HTTP 206 para la tesela S23/W064. Se comprobó acceso a un rango, no se procesó un segundo producto. Es un modelo de superficie, disponible bajo [los términos de Copernicus](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM). |

El recorte original `data/raw/anadem_yacuiba_native.tif` tiene **1.249 × 1.582** celdas, EPSG:4674, resolución angular de 0,0002694946° (27,83 × 29,84 m cerca de Yacuiba), alturas de **425,19 a 1.524,13 m** y cero NoData. El catálogo declara alturas en metros respecto del geoide EGM2008 (EPSG:3855); se conservaron sin transformación vertical. Su intervalo de adquisición declarado es 2011–2015, distinto de la publicación del producto. `data/metadata/terrain.json` conserva URL, ventana de origen y SHA-256.

El **dominio de cálculo** parte de la caja WGS84 `[-63.94, -22.18, -63.52, -21.85]` en orden oeste, sur, este, norte. Incluye margen para las serranías del oeste, la planicie al este y terreno hacia Argentina; no sigue límites administrativos. El **área de interés** es la caja menor `[-63.735, -22.068, -63.625, -21.947]`, centrada en los sectores urbanos y periurbanos. Es una selección preliminar, no una cuenca cerrada. Yacuiba está en el huso UTM 20 sur. La grilla horizontal EPSG:32720, alineada a 30 m, tiene **1.226 filas × 1.452 columnas = 1.780.152 celdas** (1.602,14 km²). `config/domain.json` controla la extensión y la resolución. El visor recibe imágenes reproyectadas a EPSG:3857 y posiciones en WGS84.

La grilla procesada tiene alturas de **426,65 a 1.523,00 m**, mediana 723,95 m, y cero NoData. La pendiente va de 0° a 61,27°, con mediana 9,73° y percentil 95 de 29,68°. Las medianas del tercio oeste y este son 793,68 y 599,76 m. Las capas muestran crestas occidentales y relieve más bajo al este; no se observó una costura dominante a escala del visor. No hubo mosaico local de teselas. En el COG, los percentiles 95 de salto absoluto entre bloques de almacenamiento fueron 12,47 y 12,97 m por eje, frente a 13,73 y 13,75 m en el interior. Esto no descarta artefactos de la fuente ni sustituye la comparación con otro DEM.

El diagnóstico D8 usa la mayor pendiente descendente, sin relleno ni corrección de planos. Conserva el terreno original y escribe dirección (códigos 1–8 desde este, en sentido horario), acumulación en celdas y una máscara de mínimos locales estrictos. Encontró 12.399 celdas sin descenso inmediato, de las cuales 11.036 son mínimos estrictos. Los valores dependen del relieve, ruido, planos y límites. No son una delimitación de depresiones completas ni profundidades de inundación.

## Precipitación y referencias

- [NASA IMERG Final V07](https://gpm.nasa.gov/data/imerg): [CMR](https://cmr.earthdata.nasa.gov/search/collections.json?short_name=GPM_3IMERGHH&version=07&page_size=1) devolvió la colección `C2723754847-GES_DISC`, con registro desde enero de 1998 y cobertura declarada de esa ficha hasta septiembre de 2025. Campo de intensidad en mm/h cada 30 min sobre 0,1° (aprox. 10–11 km). Es una estimación multisatélite con ajuste pluviométrico mensual, no una lectura por calle. Algunos productos GIS publican acumulación y requieren revisar unidades y escala por variable. El endpoint PPS ensayado devolvió HTTP 401 sin cuenta. Para un evento histórico, elija fecha y acceda a Final con NASA Earthdata o al producto PPS correspondiente con registro. No se descargó un evento.
- [SENAMHI](https://senamhi.gob.bo/servicios/inadhi): INADHI y el portal de estudios respondieron. El portal incluye un resumen IDF histórico, pero no se obtuvo una serie de estación subhoraria descargable de Yacuiba ni se verificó su cobertura o calidad. La vía alternativa es solicitarla a SENAMHI; no bloquea las pruebas con lluvia hipotética.
- OpenStreetMap se probó solo como fondo opcional. No se importaron redes de drenaje ni coberturas para inferir infiltración. No se verificó un mapa institucional específico de Yacuiba en la consulta acotada.

## Modelo y pruebas numéricas

Se usa un almacenamiento ráster con cuatro vecinos. En cada paso, `V` aumenta por `A·R·dt` y disminuye por infiltración y drenaje externo hasta agotar la disponibilidad. Con `A = dx²` y `H = z + V/A`, el caudal candidato de una celda húmeda `i` hacia `j` es `k·max(0, Hᵢ − Hⱼ)` en m³/s. La conductancia `k` tiene unidades de m²/s y equivale a una difusividad efectiva multiplicada por ancho/distancia (unidad para caras de celdas cuadradas). Es un cierre lineal de difusión, no una rugosidad calibrada, y omite inercia y velocidades. El valor de prueba es 1 m²/s; no se atribuye al terreno real.

El paso explícito se limita a `dt ≤ A/(4k)` por el esquema difusivo lineal con cuatro caras. Si el total candidato excede el volumen disponible, se reducen las salidas del donante en la misma proporción. Cada volumen transferido se lee tanto en origen como en destino desde el mismo búfer. El siguiente estado se escribe por separado. NoData actúa como pared sin lluvia. El borde es cerrado por defecto; si se configura una cota exterior, la cara permite solo salida, con carga disponible acotada por la profundidad local. Las salidas del dominio, la infiltración y el drenaje se registran por separado. La condición de salida y la sensibilidad a `dt` deberán revisarse en aplicaciones territoriales.

| Caso | Resultado observado |
|---|---|
| Plano seco / plano con lluvia | 0 m³ espontáneos; 24 m³ de lluvia, 24 m³ almacenados. |
| Pendiente / depresión | 2,1 m³ transferidos a la celda inferior en un paso; el centro de la depresión acumuló más agua que sus vecinos. |
| Superficie libre en equilibrio | Volúmenes sin cambio, 600 m³ en total. |
| Frente seco y NoData | Transferencia hacia la celda seca adyacente; sin negativos ni flujo a través de NoData. |
| Infiltración y drenaje | 3,2 m³ disponibles; 2,6 infiltrados y 0,6 drenados. |
| Borde abierto | 0,5 m³ registrados como salida; sin entrada al elevar la cota exterior. |
| Paso fuera de límite | Rechazado. |

Los residuos sintéticos fueron cero al imprimir el CSV. Tolerancia del balance: `1e−10 · max(1 m³, volúmenes comparados)`. Los balances secuencial y OpenMP (dos hilos) coincidieron byte por byte. En un recorte real de **64 × 64**, con 600 s de lluvia **hipotética** de 30 mm/h, `dt = 5 s` y bordes cerrados, entraron 18.432 m³; residuo `−6,55 × 10⁻¹¹ m³`. Resultados en `results/`. Esto comprueba el cálculo y el balance, no la respuesta hidráulica observada.

## Paralelismo y arranque

La referencia y OpenMP comparten el núcleo. Cada fase escribe por celda y lee la fase anterior; el balance se consolida al terminar. La prueba MPI independiente verificó `Scatterv`, halos con `Sendrecv` y `Gatherv`. Los ranks 0, 1 y 2 procesaron respectivamente 3, 2 y 2 filas en el mismo host. También se ejecutó el transporte con dos ranks y dos hilos por rank, usando `MPI_THREAD_FUNNELED`, sin superar las cuatro CPU. No equivale a tres máquinas independientes.

Para distribuir el modelo, rank 0 leerá las entradas, repartirá bloques de filas desiguales y calculará su propio bloque. El terreno de borde se intercambiará una vez. En cada paso se intercambiarán volúmenes disponibles y luego transferencias limitadas; solo el donante calculará su salida. Al final se reducirán balances y se consolidará el estado en rank 0. Se podrán usar hostfiles externos y copiar el binario a los nodos sin compartir matrices por sistema de archivos. Antes de medir rendimiento, valide estados y balances contra la referencia. Instrumente carga, preparación, cálculo, comunicación, consolidación y escritura por separado, con salidas intermedias desactivables.

`./scripts/dev.sh` inicia FastAPI y Vite sin instalar ni descargar nada. Se probó el visor en Brave, el muestreo dentro/fuera del dominio, el cambio de capas y OpenStreetMap opcional. Se probaron puertos alternativos 5174/8001 y el cierre de la segunda instancia sin afectar la primera. La consulta de referencia en el punto de Yacuiba dio 623,42 m y 1,33°.

## Bloqueos y siguiente paso

La falta de utilidades GDAL y de `ensurepip` se resolvió con ruedas de Rasterio/PyProj y el bootstrap de pip en `.venv`. Las primeras transferencias grandes agotaron el plazo; se recuperaron las ruedas verificando SHA-256 y se completó ANADEM con peticiones de rango y mayor plazo. No se requiere intervención para ejecutar la base actual. FABDEM y las series de lluvia quedan pendientes según las acciones de acceso documentadas arriba. `VBoxManage` no apareció en el entorno; para la fase de tres nodos se necesitará un host con VirtualBox u otro hipervisor y acceso de red entre VMs. No se requiere durante esta etapa.

**Siguiente paso:** delimitar aportes y salidas naturales y repetir el diagnóstico con un dominio ampliado para detectar sensibilidad a los bordes. Luego implementar los halos del modelo y comparar estados completos en secuencial, OpenMP, MPI e híbrido; mantener la lluvia hipotética hasta disponer de observaciones comprobadas.
