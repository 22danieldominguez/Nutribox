# NutriBox - contexto para revisión por otra IA (sobre `main`)

Fecha: 2026-12-18. Complementa a `REVISION_V3.md` (que explica la demo, el Docker y las cifras). Idioma del proyecto: español.
Proyecto de clase (Laboratorio de Proyectos, UMA, telecomunicaciones). Equipo: Alex, Abel, Dani. **Datos inventados; no hay pacientes ni sensores reales. No es un producto sanitario.**

## 1. Producto (modelo vigente)
Servicio digital para diabetes tipo 2 e hipertensión: Connect 9,90 EUR/mes, Care 39,90, Care + Food 338,90 (= Care + 299 EUR de comida de "Comidas Bracamonte", que cocina y reparte).
NutriBox no cocina ni reparte. Un nutricionista revisa SIEMPRE; no hay decisión clínica automática.
Vigentes: `NutriBox.html`, `Memoria_NutriBox.*`. Antiguos (cocina propia, solo comparar): `NutriBox-Web.html`, `NutriBox-Defensa.pptx`, `NutriBox-Presupuesto.xlsx`.

## 2. Arquitectura
```
navegador/móvil --HTTP--> pasarela Node (servidor/, 127.0.0.1:3000)
                            |-- GET/POST /api   rev global, clave de idempotencia (por rol), 409; SQLite. El móvil solo recibe a "persona-0"
                            |-- POST /interno/evento   aviso desde el análisis (cabecera X-Interno = CLAVE_INTERNA)
                            '-- /api/cgm/*, /api/whatsapp/*  -proxy->  backend FastAPI (interno, :8000)
                                                                         |-- analisis/ (picos, triaje, recomendador, PDF)
                                                                         '-- WhatsApp Cloud API (DRY-RUN sin credenciales)
```
Flujo del análisis: la web sube el archivo del sensor (solo hora + glucosa, sin comidas) -> picos (>180 mg/dL, ADA) -> pregunta por WhatsApp qué comió -> decisión
(cambiar plato / revisión del dietista / derivar al médico / sin cambio / datos insuficientes) -> aviso en la app + PDF para el nutricionista. WhatsApp no recibe archivos.
La lógica de la app (`apply`, `seed`, catálogo) se lee de `NutriBox.html` con `vm`: navegador y servidor ejecutan el mismo código.

## 3. Decisiones de seguridad ya tomadas (en `main`)
Enlaces de sesión aleatorios (24 bytes), distintos para coordinación y móvil, renovados al reiniciar, solo por cabecera `X-Demo` (no por URL).
Escucha solo en 127.0.0.1; Docker publica `127.0.0.1:3000`. El backend en Docker NO carga `backend/.env` (sin credenciales de mensajería).
Avisos internos solo con `CLAVE_INTERNA` en ambos servicios e ids exactos `persona-0`..`persona-4`. Proxy: sin redirecciones, 30 s de tiempo máximo.
Efecto colateral conocido: los enlaces directos al PDF (`?token=`) ya no funcionan; la descarga debe hacerse desde la web con la cabecera.

## 4. Resultados medidos (reproducibles)
- Banco de pruebas (`analisis/banco_pruebas.py`, 4 semillas x 500 pacientes-semana SINTÉTICOS): precisión del detector 87 %, recall 93 %, error de hora del pico 4 min (mediana) / 15 (p90).
  Preguntas por paciente-semana: recordatorio fijo 14; por evento (7 días, máx. 6) 3,7; regla actual (3 días, máx. 6) 2,2.
  Triaje con ruido: 50 % verde / 43 % amarillo / 7 % rojo; rojo clasificado como verde: 1 de 2.000 (antes del endurecimiento de Dani, que no lo vuelve a medir).
- CGM real (Hall 2018, `analisis/datos_ejemplo/`): solo 4 ventanas semanales de diabéticos; muestra insuficiente.
- `NutriBox-Modelo-v3.xlsx` ("escenario alternativo": el profesional cobra el 50 % del excedente previo, sin mínimo garantizado): 7,64 EUR/h con 50 personas y 24,05 EUR/h con 200;
  con 200 hacen falta 73,1 h/mes de revisión (la memoria prevé 60). Con 30 EUR/h fijos y los supuestos v3, el saldo a 50 usuarios es -269,23 EUR/mes (la memoria estima -222,43 con sus propios supuestos).

## 5. LÍMITES CONOCIDOS (no los presentes como hallazgos)
1. El servidor Node original de Dani y su `Pruebas.txt` (52 comprobaciones) no están en el repo; `servidor/` reimplementa el contrato descrito en la memoria sin haberlo comparado.
2. Verificado el 2026-12-18 con Docker Desktop (Windows): imágenes construidas, ambos contenedores sanos, `servidor/prueba_integracion.py --docker --reinicia` con 22 comprobaciones OK, estado idéntico tras `docker compose restart` y tras `down` + `up` (volumen). Además 14 pruebas Node y 31 Python. Sin probar: webhook real de Meta (en Docker el backend no carga credenciales) y carga/concurrencia.
3. Pacientes sintéticos con calibración propia; no es evidencia clínica. Umbrales marcados `[PROP]` (`criterios.py`, `triaje.py`) sin fuente verificada.
4. Minutos de revisión por nivel (3/10/20) y mezcla de planes (30/50/20) son suposiciones sin medir.
5. Precio y alcance del "Menú 7 servicios" de Bracamonte sin verificar; con 14 platos/semana el modelo implica 4,93 EUR/plato (el modelo antiguo usaba 6).
6. Coste de WhatsApp 0,03 EUR/mensaje: cifras de terceros para España 2026, no de la tarifa oficial de Meta.
7. Sin TLS ni cuentas; el estado de las 5 personas es un único documento compartido. Solo para red de confianza.
8. El catálogo de la app (56 platos, fotos de IA, etiquetas de alérgenos) no es la carta real de Bracamonte; los alérgenos no están verificados.
9. El catálogo no tiene desayunos: los picos de esa franja solo admiten "otra comida" / "no comí nada".
10. La memoria dice "el chat no está conectado a WhatsApp" y "no hay análisis del sensor"; el código del repo sí tiene ambos (como experimento separado).

## 6. Qué revisar (por prioridad)
1. `servidor/servidor.js`: autorización por rol (¿algún camino devuelve o modifica datos de otras personas con el enlace del móvil?), proxy (SSRF, cabeceras, tamaño de subidas de archivo, que el límite de 20 KB solo aplica a `/api`),
   `/interno/evento`, condiciones de carrera entre `await` y la variable `estado`, tokens en memoria.
2. `servidor/almacen.js`: atomicidad, claves con prefijo de rol, caducidad (solo se limpia al arrancar).
3. `analisis/triaje.py` y `backend/flujo_picos.py`: casos límite (huecos, picos solapados, comida mal asociada, respuestas ambiguas). **¿Algún camino toma una decisión clínica sin revisión humana?**
4. Excel: fórmulas, referencias entre hojas, coherencia de supuestos, umbrales de equilibrio y de EUR/h.
5. Privacidad (RGPD art. 9) y regulación (software sanitario, MDR 2017/745): riesgos del diseño. No es asesoramiento legal.
6. Coherencia entre memoria, presentación antigua, `NutriBox.html` y el código.

## 7. Ejecutar
```
node --test servidor/test/*.test.js                    # Node >= 22.13, sin dependencias (14 pruebas)
# con la pasarela y el análisis arrancados (Docker: CLAVE_INTERNA definida):
python servidor/prueba_integracion.py --docker --reinicia      # o --staff TOKEN --phone TOKEN sin Docker; en Windows: py -3
cd analisis && pip install -r requirements.txt && python -m unittest discover -s tests     # 31 pruebas
cd analisis && python banco_pruebas.py --n 400 --semilla 7
# integración manual (dos terminales; paciente_id debe ser persona-0..persona-4)
cd backend && PORT=8000 NOTIFICAR_URL=http://127.0.0.1:3000 NOTIFICAR_CLAVE=k python app.py
TOKEN_STAFF=ts TOKEN_PHONE=tp ANALISIS_URL=http://127.0.0.1:8000 CLAVE_INTERNA=k node servidor/servidor.js
curl -X POST localhost:3000/api/cgm/demo -H "X-Demo: ts" -H "Content-Type: application/json" -d '{"paciente_id":"persona-1","consultas":2}'
```

## 8. Formato de respuesta deseado
Lista priorizada: severidad (alta/media/baja), archivo y línea, qué falla, cómo reproducirlo, arreglo propuesto. Separa lo verificado ejecutando de lo supuesto leyendo.
No reescribas ni reformatees código. No incluyas datos personales. Avisa si ves algo parecido a un secreto: `backend/.env` no debe estar nunca en el repo.
