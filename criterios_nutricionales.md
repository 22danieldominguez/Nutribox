# NutriBox: Criterios Nutricionales y Logística (PT 2.1 – 2.3)

> **Estado:** valores técnicos propuestos para el MVP. Deben ser validados por un/a dietista-nutricionista colegiado/a (PT 2.1) y por el responsable APPCC / técnico de seguridad alimentaria (PT 2.2–2.3) frente a la normativa vigente (p. ej. RD 3484/2000 sobre comidas preparadas, Reglamento (CE) 852/2004 y (UE) 1169/2011).

---

## PT 2.1 · Matriz de macronutrientes, sodio y azúcar

Catálogo: 14 platos semanales = 7 comidas + 7 cenas, pensados para **diabetes tipo 2 + hipertensión**. Valores **por ración servida**.

| Parámetro | Comida (mediodía) | Cena | Criterio / justificación |
|---|---|---|---|
| Energía | 550 – 700 kcal | 400 – 550 kcal | Dieta de control de peso; las dos tomas cubren ~60–65 % del día |
| Carbohidratos totales | 45 – 65 g | 30 – 45 g | 35–45 % de la energía; reparto estable para evitar picos |
| Azúcares totales | ≤ 10 g | ≤ 8 g | Solo los intrínsecos (verdura, fruta, lácteo) |
| Azúcares añadidos | 0 g | 0 g | Sin sacarosa, miel ni siropes en recetas |
| Fibra | ≥ 10 g | ≥ 8 g | Ralentiza absorción de glucosa; objetivo día ≥ 25–30 g |
| Proteína | 25 – 35 g | 20 – 30 g | 20–25 % de la energía (ajustar si hay enfermedad renal) |
| Grasa total | 18 – 25 g | 12 – 20 g | 25–35 % de la energía, predominio monoinsaturada (AOVE) |
| Grasa saturada | ≤ 6 g | ≤ 5 g | < 10 % de la energía |
| Grasas trans | 0 g | 0 g | Sin grasas parcialmente hidrogenadas |
| Colesterol | ≤ 100 mg | ≤ 80 mg | Riesgo cardiovascular asociado |
| **Sodio** | **≤ 600 mg** | **≤ 500 mg** | Total día de la caja ≤ 1 100 mg; objetivo global ≤ 2 000 mg/día (≈ 5 g de sal) |
| Potasio | ≥ 800 mg | ≥ 600 mg | Efecto hipotensor (DASH); **precaución en ERC o con IECA/ARA-II** |
| Índice glucémico medio | ≤ 55 | ≤ 55 | Preferir cereales integrales y legumbres |
| Carga glucémica | ≤ 20 | ≤ 15 | Control del pico postprandial |

> Equivalencia: sal (g) = sodio (mg) × 2,5 / 1000.

### Reglas de formulación

| Regla | Criterio |
|---|---|
| Sal añadida | 0 g; sazonar con hierbas, especias, ajo, cítricos, vinagre |
| Productos prohibidos | Embutidos, salazones, caldos y salsas comerciales con sodio > 400 mg/100 g |
| Técnicas de cocinado | Vapor, horno, plancha, guiso sin fritura; **sin fritura profunda** |
| Cereales | Integrales (arroz, quinoa, pasta, pan) |
| Proteína | Pescado ≥ 3 raciones/semana (≥ 1 azul), legumbres ≥ 3 raciones/semana, carne magra/ave, sin procesados |
| Verduras | ≥ 200 g por plato principal |
| Alérgenos | Declaración de los 14 alérgenos del Reglamento (UE) 1169/2011 en cada etiqueta |
| Verificación | Cálculo con tablas BEDCA/USDA + análisis de laboratorio de sodio por lote en el catálogo inicial |

### Vínculo con la telemetría CGM

| Disparador | Acción sobre el menú |
|---|---|
| Flag `PICO_POSTPRANDIAL_ALTO` (> 180 mg/dL) repetido ≥ 3 veces en 7 días tras la misma toma | El nutricionista revisa ese plato: reducir 10–15 g de carbohidrato o sustituir el cereal/guarnición |
| Flag `HIPOGLUCEMIA` (< 70 mg/dL) | Derivar al médico responsable del tratamiento; no ajustar solo la dieta |
| Mayoría de lecturas 70–140 mg/dL tras la ingesta | Mantener pauta |

---

## PT 2.2 · Cadena de frío

Sistema de **cocinado-enfriado (cook-chill)** con envasado individual por ración.

```
Recepción MP → Almacén MP → Cocinado → Abatimiento → Envasado → Almacén PT
      → Preparación de pedidos → Transporte refrigerado → Entrega → Nevera del cliente
```

| # | Etapa | Temperatura requerida | Límite crítico | Control | Acción correctiva |
|---|---|---|---|---|---|
| 1 | Recepción de materias primas | Refrigerado 0 – 4 °C · pescado fresco 0 – 2 °C · congelado ≤ −18 °C | Refrigerado ≤ 5 °C · congelado ≤ −15 °C | Termómetro de sonda por lote | Rechazo del lote |
| 2 | Almacén de materias primas | Refrigerado 0 – 4 °C · congelado ≤ −18 °C | ≤ 5 °C / ≤ −15 °C | Registro continuo (datalogger) | Traslado a cámara alternativa, evaluar lote |
| 3 | **Cocinado (PCC)** | Núcleo ≥ 75 °C | ≥ 75 °C en el centro del producto | Sonda en cada tanda | Prolongar cocción |
| 4 | **Abatimiento (PCC)** | De 65 °C a ≤ 10 °C en ≤ 2 h; después 0 – 4 °C | > 2 h o > 10 °C | Abatidor con registro | Descarte o recocción según evaluación APPCC |
| 5 | Envasado | Sala ≤ 12 °C; producto ≤ 10 °C durante el envasado | Producto > 10 °C | Sonda por tanda | Devolver a abatimiento |
| 6 | Almacén de producto terminado | 0 – 4 °C (comidas 6–14 congeladas ≤ −18 °C, ver abajo) | ≤ 5 °C | Datalogger cada 5 min | Bloqueo del lote |
| 7 | Preparación de pedidos / muelle | Producto ≤ 4 °C, exposición ≤ 15 min | > 8 °C o > 15 min | Control visual + sonda por muestreo | Reenfriar o descartar |

---

## PT 2.3 · Logística de transporte

| Etapa | Requisito | Límite crítico | Control |
|---|---|---|---|
| Carga | Vehículo/cajas isotermos pre-enfriados a ≤ 4 °C | Caja > 6 °C al cargar | Sonda previa a la carga |
| Embalaje de la caja | Contenedor isotermo con acumuladores de frío; separación refrigerado/congelado | Temperatura interna > 5 °C | Datalogger dentro de la caja |
| Transporte refrigerado | 0 – 4 °C | ≤ 5 °C continuo | Registro cada 5 min |
| Transporte congelado | ≤ −18 °C | Tolerancia ≤ −15 °C durante distribución | Registro cada 5 min |
| Tiempo máximo en ruta | ≤ 2 h puerta a puerta | > 2 h | GPS + hora de salida/entrega |
| Entrega al cliente | Producto ≤ 5 °C en la recepción | > 5 °C | Sonda de superficie / lectura del datalogger |
| Excursión de temperatura | 5 – 8 °C tolerada ≤ 30 min acumulados, con registro | > 8 °C o > 30 min | Bloqueo y reposición de la caja |

### Plan semanal de consumo (14 comidas)

| Comidas | Conservación | Vida útil | Instrucción al cliente |
|---|---|---|---|
| 1 – 5 (primeros 2,5 días) | Refrigeradas 0 – 4 °C | ≤ 5 días desde la elaboración | Consumir en el orden de la etiqueta |
| 6 – 14 | Congeladas ≤ −18 °C | Hasta la fecha de la etiqueta | Descongelar en nevera ≤ 4 °C 12 h antes; **no recongelar** |
| Recalentado | — | — | Núcleo ≥ 75 °C; consumir inmediatamente |

### Registro y trazabilidad

- Etiqueta por ración: lote, fecha de elaboración, fecha de consumo, alérgenos, valores nutricionales (energía, hidratos, azúcares, grasas, saturadas, proteína, fibra, sal).
- Cada caja asociada a un `paciente_id` y a la lectura del datalogger del trayecto.
- Una desviación crítica en entrega genera incidencia y reposición de las comidas afectadas.
