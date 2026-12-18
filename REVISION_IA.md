# NutriBox - contexto para revisión por otra IA

Fecha: 2026-12-18. Rama: `abel-modelo-v3-servidor-unificado`. Idioma del proyecto: español.
Proyecto de clase (Laboratorio de Proyectos, UMA, ingeniería de telecomunicaciones). Equipo: Alex, Abel, Dani.
**Todo son datos inventados; no hay pacientes ni sensores reales.** No es un producto sanitario.

## 1. Qué es NutriBox (modelo vigente)
Servicio digital para personas con diabetes tipo 2 e hipertensión. Planes: Connect 9,90 EUR/mes, Care 39,90 EUR/mes,
Care + Food 338,90 EUR/mes (= Care + 299 EUR de comida de la empresa externa "Comidas Bracamonte", que cocina y reparte).
NutriBox NO cocina ni reparte; el enfoque del proyecto es tecnológico. Un nutricionista revisa SIEMPRE (nunca hay decisión clínica automática).

Archivos del modelo vigente: `NutriBox.html` (app "Mi semana"), `Memoria_NutriBox.docx/.pdf`.
Archivos ANTIGUOS (modelo con cocina propia, solo para comparar): `NutriBox-Web.html`, `NutriBox-Defensa.pptx`, `NutriBox-Presupuesto.xlsx`.

## 2. Arquitectura (después de esta rama)
```
navegador / móvil --HTTP--> pasarela Node (servidor/, puerto 3000)
                              |-- GET/POST /api  (contrato de Dani: rev global, clave de idempotencia, 409) -> SQLite
                              |-- /interno/evento (aviso desde el análisis; cabecera X-Interno)
                              '-- /api/cgm/*, /api/whatsapp/*  -proxy->  backend FastAPI (interno, puerto 8000)
                                                                           |-- analisis/ (detección de picos, triaje, recomendador, PDF)
                                                                           '-- WhatsApp Cloud API (DRY-RUN si no hay credenciales)
```
Flujo clínico: la web sube el archivo del sensor (solo hora + glucosa, SIN comidas) -> se detectan picos (umbral 180 mg/dL, ADA) ->
se pregunta al paciente por WhatsApp qué comió antes de cada pico -> con su respuesta se decide: cambiar plato / revisión del dietista /
derivar al médico / sin cambio / datos insuficientes -> la decisión aparece en el chat y los avisos de la app + informe PDF para el nutricionista.
WhatsApp no recibe archivos: el archivo se sube por la web.

## 3. Qué cambia esta rama
| Ruta | Qué es |
|---|---|
| `servidor/` | Pasarela Node 22 sin dependencias. `estado.js` carga la lógica (catálogo, `apply`, `seed`) leyéndola de `NutriBox.html` con `vm`; `almacen.js` SQLite (`node:sqlite`); `servidor.js` HTTP + proxy. `npm test` = 11 pruebas |
| `analisis/triaje.py` | Triaje semanal verde/amarillo/rojo. Rojo = límites de seguridad del consenso de tiempo en rango (Battelino 2019) + margen de 6 mg/dL por ruido del sensor |
| `analisis/banco_pruebas.py` | Pacientes SINTÉTICOS con picos conocidos: mide precisión/recall del detector, preguntas por semana (evento vs recordatorio fijo) y reparto del triaje. `python banco_pruebas.py` |
| `analisis/tests/test_triaje.py` | Pruebas del triaje y del banco |
| `backend/flujo_picos.py` | Nueva función `_notificar` (aviso a la pasarela tras decidir; hilo aparte; opcional con `NOTIFICAR_URL`) |
| `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `.gitignore` | Dos servicios: `pasarela` (3000 público) y `backend` (8000 interno) |
| `NutriBox-Modelo-v3.xlsx` | Modelo económico v3 con fórmulas (hojas Supuestos, Modelo, Resumen, Notas) |

## 4. Resultados medidos (reproducibles)
- Banco de pruebas, 4 semillas x 500 pacientes-semana sintéticos: precisión del detector 87 %, recall 93 %, error de hora del pico 4 min (mediana) / 15 min (p90).
  Preguntas por paciente-semana: recordatorio fijo 14; por evento (7 días, máx. 6) 3,7; regla actual (3 días, máx. 6) 2,2.
  Triaje con ruido: 50 % verde / 43 % amarillo / 7 % rojo. Rojo clasificado como verde: 1 de 2.000.
- CGM real (Hall 2018, `analisis/datos_ejemplo/`): solo 4 ventanas semanales de pacientes diabéticos -> muestra insuficiente para concluir nada.
- Modelo v3 (sin sueldos de socios, nutricionista = 50 % del beneficio antes de su pago): a 200 usuarios cobra ~24 EUR/h; a 50, ~7,6 EUR/h;
  ~75 usuarios para llegar a 15 EUR/h. Con 25 % de bajas y mensajes a 0,30 EUR: ~3,6 EUR/h.

## 5. LÍMITES CONOCIDOS (no los "descubras" como hallazgos: ya los sabemos)
1. El servidor real de Dani (Node) y su `Pruebas.txt` (52 comprobaciones) NO están en el repo. `servidor/` reimplementa el contrato descrito en la memoria; no se ha comparado con el original.
2. Docker no se ha ejecutado; `docker-compose.yml` solo está validado como YAML. La integración se probó arrancando FastAPI + pasarela a mano.
3. Los pacientes del banco son sintéticos y la calibración es propia (picos/semana tomados de Hall 2018: prediabéticos 1,6; diabéticos 4,8). No es evidencia clínica.
4. Umbrales marcados `[PROP]` en `analisis/criterios.py` y `triaje.py` no tienen fuente verificada y requieren validación de un dietista.
5. Minutos de revisión por nivel (3/10/20) y mezcla de planes (30/50/20) son suposiciones sin medir.
6. Precio y alcance de "Menú 7 servicios" de Bracamonte sin verificar (la web no era accesible). Con 14 platos/semana el modelo implica 4,93 EUR/plato; el modelo antiguo usaba 6.
7. Coste de WhatsApp: 0,03 EUR/mensaje (cifras de terceros para España 2026; no leído de la tarifa oficial de Meta).
8. Sin TLS, sin cuentas de usuario: solo "enlaces de sesión" aleatorios. El prototipo es para red de confianza.
9. El catálogo de la app (56 platos con fotos de IA y etiquetas de alérgenos) NO es la carta real de Bracamonte; las etiquetas de alérgenos no están verificadas.
10. El catálogo no tiene desayunos: los picos de esa franja solo admiten "otra comida" / "no comí nada".

## 6. Qué nos gustaría que revisases (por prioridad)
1. **Seguridad de `servidor/servidor.js`**: autenticación por token (cabecera `X-Demo` o `?token=`), proxy (¿se puede saltar la comprobación de rol? ¿SSRF? ¿cabeceras reenviadas?),
   `/interno/evento` (clave compartida), límites de tamaño, comparación en tiempo constante, tokens guardados en claro en SQLite.
2. **Corrección del contrato de sincronización**: orden de comprobaciones (clave repetida -> 200 con estado actual; `rev` distinto -> 409; `apply` -> 400), atomicidad en `almacen.js`,
   condiciones de carrera (el servidor es de un solo hilo, pero ¿hay `await` entre leer y escribir `estado`?), limpieza de claves antiguas (solo se ejecuta al arrancar).
3. **Cálculos del Excel** (`NutriBox-Modelo-v3.xlsx`): fórmulas, referencias, supuestos incoherentes entre hojas, signos, el umbral de "usuarios para beneficio cero" y el de "mínimo EUR/h".
4. **Lógica clínica y de triaje** (`analisis/picos.py`, `triaje.py`, `recomendador.py`, `backend/flujo_picos.py`): casos límite (huecos de datos, picos solapados, comidas mal asociadas al pico,
   respuestas ambiguas del paciente), y si "rojo/amarillo/verde" puede inducir a error. Importante: ¿algún camino toma una decisión clínica sin revisión humana?
5. **Privacidad (RGPD art. 9, datos de salud) y regulación** (software sanitario MDR 2017/745): qué riesgos ves en el diseño actual. No es asesoramiento legal; solo señalar.
6. **Coherencia entre documentos**: `Memoria_NutriBox.*` dice "el chat no está conectado a WhatsApp" y "no hay análisis del sensor"; el código de esta rama sí los tiene.
   La memoria asigna a Abel "comunicaciones y pruebas"; la presentación antigua asigna otros roles.

## 7. Cómo ejecutar
```
# pruebas (no necesitan Docker ni credenciales)
cd servidor && npm test                                  # Node >= 22.13; 11 pruebas
cd analisis && pip install -r requirements.txt && python -m unittest discover -s tests      # 29 pruebas
cd analisis && python banco_pruebas.py --n 400 --semilla 7

# integración manual (dos terminales)
cd backend && PORT=8000 NOTIFICAR_URL=http://127.0.0.1:3000 NOTIFICAR_CLAVE=k python app.py     # pip install -r requirements.txt
cd servidor && TOKEN_STAFF=ts TOKEN_PHONE=tp ANALISIS_URL=http://127.0.0.1:8000 CLAVE_INTERNA=k node servidor.js
curl -X POST localhost:3000/api/cgm/demo -H "X-Demo: ts" -H "Content-Type: application/json" -d '{"paciente_id":"persona-1","consultas":2}'
curl -X POST localhost:3000/api/cgm/persona-1/respuesta -H "X-Demo: ts" -H "Content-Type: application/json" -d '{"texto":"1"}'
```
`paciente_id` debe acabar en el número de persona de la app (`persona-1` -> persona 1).

## 8. Formato de respuesta que preferimos
Lista priorizada: severidad (alta/media/baja), archivo y línea, qué falla, cómo reproducirlo, arreglo propuesto.
Separa lo que has verificado ejecutando de lo que supones leyendo. Si algo no se puede comprobar, dilo.
No hace falta reescribir código ni reformatear. No incluyas datos personales.
Seguridad del repo: `backend/.env` (credenciales de Twilio/Meta) NUNCA debe estar en el repo; avisa si ves algo parecido a un secreto.
