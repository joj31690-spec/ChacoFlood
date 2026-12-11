# Correctitud matemática

Se compara contra una ejecución secuencial del mismo contrato y se contrastan oráculos de volumen donde el resultado es calculable a mano. Las pruebas revisan almacenamiento y transferencias no negativas, conservación global y por fuente, límites individuales y compartidos de captación y crédito único en destino. El residuo es la diferencia de cierre del balance, en m³; puede ser distinto de cero por redondeo y orden de las reducciones. La verificación no certifica la exactitud hidráulica frente a inundaciones observadas.

| Caso sintético | Volumen verificado | Intercambio MPI 3×1 |
|---|---:|---|
| C: territorial | 0,25 m³ | Superficial, celda a celda |
| D: vial | 0,125 m³ | Superficial, vía a vía |
| E: terreno–calle | 0,05 m³ | Superficial, control residual a vial |
| F: colector | 0,20 m³ | Captado en Master y Worker 1, depositado en Worker 2 |
| Drenaje territorial interno | 0,25 m³ | Débito distribuido, crédito en el dueño del receptor |

- **Sintéticos nativos.** La matriz de cuatro escenarios por cuatro modalidades pasó con contratos válidos. Los 48 rechazos de regresión verificaron que `CHACO-URBAN-1` rechaza enlaces y contactos duplicados antes del primer cuadro, incluidas orientaciones invertidas y parámetros diferentes. El contrato también prohíbe duplicar caras residuales. El motor no fusiona conductancias. Véase [la evidencia de regresión](../validation/parallel_final/edge_contract.json).
- **Recorte ANADEM de 400 × 500.** Los campos matriciales comparados coincidieron entre modalidades; el residuo máximo global o por fuente fue 6,44 × 10⁻⁹ m³ en la medición con afinidad. Véase [el cierre nativo](../CIERRE_TECNICO_PROCESAMIENTO.md#correctitud-y-decisión-sobre-duplicados).
- **Sintéticos en Compose.** C, D, E, F y drenaje interno se verificaron con las imágenes finales. Los cinco se contrastaron con secuencial; C y F además con OpenMP e híbrida. Residuo absoluto máximo global o por fuente: 8,88 × 10⁻¹⁶ m³. No se repitieron los 48 rechazos en Compose. Véase [`controlled.json`](../validation/deploy_final/controlled.json).
- **Dominio completo en Compose.** Los campos finales comparados coincidieron exactamente; residuo absoluto global máximo de 6,71 × 10⁻⁸ m³ ([comparación de campos](../validation/deploy_final/fields.json)). El ensayo aparte de alcantarillado con perfil `alternatives` captó y depositó 101,2931 m³, sin descarga entre ranks porque ambos extremos pertenecían a Worker 1. Residuo global −6,71 × 10⁻⁸ m³ y máximo absoluto por fuente 6,74 × 10⁻⁸ m³ ([ensayo](../validation/deploy_final/intervention.json)). El drenaje territorial se previsualizó en el dominio completo y se ejecutó en el caso sintético.

Los ensayos usaron una sola VM. Para condiciones, archivos y alcance de la campaña, véase [el informe de despliegue](../DESPLIEGUE_FINAL.md).
