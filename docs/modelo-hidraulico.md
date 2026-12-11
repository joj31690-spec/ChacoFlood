# Modelo hidráulico

## Terreno y paso superficial

El DEM ANADEM aporta la cota $z_i$ en metros. La grilla de 30 m tiene área nominal $A=900\,\mathrm{m^2}$ por celda. La pendiente y el diagnóstico D8 describen el terreno; el motor decide el flujo mediante diferencias de carga y no impone las direcciones D8. Sea $V_i$ el almacenamiento en m³, $h_i=V_i/A_i$ la profundidad en m y $H_i=z_i+h_i$ el nivel hidráulico en m.

Durante la lluvia, $R_i=I A_i\Delta t/3\,600\,000$ m³ si el control pertenece a la región seleccionada; $I$ se expresa en mm/h y $\Delta t$ en s. La pérdida hipotética es $pR_i$, con $p$ la fracción de pérdida. El volumen disponible $V_i^*=V_i+(1-p)R_i$ se calcula antes de los intercambios; durante la fase seca no se aplica pérdida al agua almacenada.

Entre controles vecinos, el caudal potencial saliente es $Q_{ij}=K_{ij}\max(0,H_i-H_j)$ en m³/s. En territorio hay cuatro caras y $K_{ij}=k$ en m²/s para las caras abiertas ordinarias. Si $S_i=\sum_j Q_{ij}\Delta t$ es positivo, la transferencia confirmada es $F_{ij}=Q_{ij}\Delta t\min(1,V_i^*/S_i)$ en m³; para demanda nula el flujo es cero. El paso superficial aplica $V_i^{n+1}=V_i^*-\sum_j F_{ij}+\sum_j F_{ji}$. El limitador incluye la eventual salida exterior y no permite gastar entradas del mismo paso.

NoData y borde cerrado se tratan como paredes. El borde libre compara con el lecho local; con cota exterior prescrita se usa $\max(z_i,z_{\mathrm{ext}})$. Ambos bordes abiertos admiten solo salida. Para $k>0$ se exige $\Delta t\le A/(4k)$ en territorio. Los pasos se recortan al fin de lluvia y del evento; el calendario de guardado no impone subpasos.

El balance global iguala agua inicial más lluvia bruta con pérdidas, salidas naturales, descargas de drenaje externas y almacenamiento final. Las transferencias internas se cancelan en este balance. Con procedencia activa se conserva un vector de cuatro volúmenes: serranía, zona urbana, resto del dominio e inicial. El donante distribuye sus fuentes en proporción a su mezcla disponible. Se verifican no negatividad y cierres por control y por fuente; no se corrige un balance añadiendo agua.

## Calles y terreno residual

Segmentos e intersecciones forman controles viales con cota, área y almacenamiento. Para la celda $c$ el área residual es $900-\sum_i A_{ic}$, donde $A_{ic}$ es el área de huella asignada al control vial $i$ dentro de esa celda, en m². Las fracciones viales y residuales reparten lluvia e inicialización sin duplicar superficie. Las caras residuales intervenidas se ponderan por su fracción abierta.

La misma ley de carga se aplica al grafo acoplado. En un enlace vial, $K=D_v W/d$ con ancho efectivo $W$ y distancia de enlace $d$ en metros (piso de 12 m en la red preparada). En un contacto terreno–calle, $K=D_x A_{ic}/900$; $D_v$ y $D_x$ están en m²/s. El donante limita conjuntamente arcos territoriales, viales, contactos y salidas. La integración usa un subpaso común $\min(\Delta t_{\rm solicitado},0{,}8\min_i(A_i/\sum_j K_{ij}))$, con mínimo global en MPI y recortes temporales al cambiar el forzamiento. Véanse [`urban.hpp`](../engine/include/urban.hpp) y [la preparación vial](../IMPLEMENTACION_ESCORRENTIA_URBANA.md).

## Intervenciones

- Drenaje territorial: después del cómputo superficial, capta $\min(\sum_i V_i,Q_d\Delta t)$ m³ de celdas donantes, en proporción al agua disponible. $Q_d$ es la capacidad en m³/s. La descarga va a un receptor interno o sale por un punto de perímetro; la ruta no simula el flujo interno de un conducto.
- Alcantarillado pluvial: tras el subpaso superficial, el sumidero activo pide $\min(V_i,Q_j\Delta t)$ si se alcanza su umbral de profundidad. La suma de demandas de un mismo control se prorratea hasta $V_i$; luego todas se escalan por $\min(1,Q_c\Delta t/D)$ para demanda global positiva $D$. El colector descarga al control residual receptor sin demoras internas modeladas. Transfiere también la mezcla de fuentes. El perfil subterráneo muestrea el DEM y ensaya una rasante descendente con profundidades y recubrimientos hipotéticos; no resuelve presiones, solera real ni tirante del receptor. Véase [el protocolo distribuido](procesamiento-paralelo.md#drenaje-y-alcantarillado-entre-ranks).

## Interpretación del visor

La profundidad es una lámina en m (o cm en el visor vial). El caudal es volumen por tiempo, en m³/s. La intensidad territorial representa $0{,}5(\sum F_{\rm entrada}+\sum F_{\rm salida})$ dividido por el intervalo de guardado. En la red vial la capa usa la magnitud del caudal medio neto confirmado por conexión; el flujo bruto en ambos sentidos es otra métrica. Las direcciones muestran resultantes superficiales y no velocidades físicas en m/s. Ni estas capas ni el perfil enterrado certifican peligrosidad, transitabilidad o diseño de obra. Consulte [formatos y convenciones del visor](../SIMULADOR.md#corrientes-lluvia-regional-y-procedencia).
