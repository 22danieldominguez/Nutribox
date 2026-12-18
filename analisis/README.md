# Analizador de picos de glucosa (NutriBox)

Lee un archivo exportado del sensor CGM, detecta los picos > 180 mg/dL, los asocia a las comidas y
marca las comidas anomalas proponiendo otra comida (la "secundaria").

## Uso
    pip install -r requirements.txt
    # Demo con datos reales (Hall et al. 2018, 3 pacientes con desayunos estandar)
    python analizar_cgm.py --glucosa datos_ejemplo/hall_glucosa.csv --comidas datos_ejemplo/hall_comidas.csv --catalogo catalogo_hall.json --grafico
    # Demo con el catalogo de platos NutriBox (horas de comida de DEMO, no reales)
    python analizar_cgm.py --glucosa datos_ejemplo/hall_glucosa.csv --paciente 2133-018 --comidas datos_ejemplo/comidas_nutribox_demo.csv
    # Pruebas
    python -m unittest discover -s tests

Salida: terminal + resultados/analisis.json, picos.csv, comidas.csv, grafico_<paciente>.png

## Informe para el nutricionista (PDF + TXT, para subir a la web)
    python analizar_cgm.py --glucosa exportacion.csv --comidas mis_comidas.csv --pdf
Genera por paciente `resultados/NutriBox_informe_<id>_<fecha>.pdf` (3 paginas: conclusiones, curva con picos y comidas,
perfil diario, respuesta a cada comida con la comida secundaria propuesta, tabla de picos) y el mismo contenido en `.txt`.
`analisis.json` trae todos los datos estructurados por si la web quiere pintarlos ella.

## Archivo de comidas (CSV)
    id,mealtime,plato,carbs_g
    usr_77a9,2026-11-06 14:00:00,Lentejas estofadas con verduras,
`plato` debe coincidir con el id o el nombre del catalogo. `id` y `carbs_g` son opcionales.

## Que hace cada modulo
| Archivo | Funcion |
|---|---|
| criterios.py | Todos los umbrales con su fuente ([ADA], [TIR], [MAJ], [HALL], [NB], [PROP]) |
| lectores.py | Lee Libre, Dexcom y CSV generico; Low/High, mmol/L, fechas DD/MM |
| picos.py | Tiempo en rango, picos con histeresis, hipoglucemias |
| comidas.py | Respuesta a cada comida (base, pico 2 h, delta, media 2 h, area) y marcado |
| recomendador.py | Alternativa: primero evidencia del propio paciente, luego hidratos/fibra/IG del catalogo |
| catalogo_comidas.json | 20 platos NutriBox con valores PROPUESTOS (validar con dietista) |

## Limites
- Herramienta de apoyo al dietista; no es dispositivo medico ni sustituye al medico.
- Libre y Dexcom: probados solo con archivos sinteticos construidos segun su formato publicado.
- Los macros del catalogo son propuestas, no analisis. Los umbrales marcados [PROP] no tienen fuente verificada.
- Las hipoglucemias se detectan y se derivan al medico; el algoritmo no ajusta la dieta por ellas.
