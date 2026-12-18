"""
Criterios clinicos del analizador. TODOS los umbrales viven aqui, cada uno con su fuente.

Fuentes (consultadas el 2026-11-06):
  [ADA]  ADA, Standards of Care in Diabetes 2023, infografia "Glycemic Targets":
         glucosa posprandial (pico) < 180 mg/dL medida 1-2 h tras el INICIO de la comida;
         glucosa preprandial 80-130 mg/dL.
         https://professional.diabetes.org/sites/default/files/media/glycemic_targets_0.pdf
  [TIR]  Battelino T. et al., Diabetes Care 2019, consenso internacional de tiempo en rango
         (resumen AJMC): adultos T1/T2 -> 70-180 >= 70 %; <70 < 4 %; <54 < 1 %; >180 < 25 %; >250 < 5 %.
         Mayores / alto riesgo -> 70-180 > 50 %; <70 < 1 %; >180 < 50 %; >250 < 10 %.
         https://www.ajmc.com/newsroom/ada-issues-timeinrange-targets-for-cgm-use
  [MAJ]  Majithia AR et al., J Diabetes Sci Technol 2017 (PMC5761983): excursion posprandial = area de
         la curva CGM en 2 h tras la comida; excursion media > 180 mg/dL = hiperglucemia posprandial;
         una pendiente previa positiva a la comida aumenta el riesgo (OR 2,28). Estudio en DM1.
  [HALL] Hall H et al., PLOS Biology 2018 ("Glucotypes"): la respuesta a la MISMA comida es individual;
         los cereales de maiz (cornflakes) provocaron pico grande en la mayoria de participantes.
  [ADA-N] ADA, consenso de terapia nutricional 2019: reducir hidratos totales, mas verdura sin almidon,
         menos cereales refinados y azucares anadidos, grasa insaturada en vez de saturada.
  [NB]   Matriz NutriBox (docs/criterios_nutricionales.md): regla "reducir 10-15 g de hidrato o sustituir
         el cereal/guarnicion" y "pico repetido >= 3 veces en 7 dias tras la misma toma -> revision".
  [PROP] Propuesta propia, SIN fuente verificada: hay que validarla con un medico o dietista.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Criterios:
    # --- Picos de glucosa ---
    umbral_pico: float = 180.0            # [ADA] pico posprandial
    umbral_pico_nivel2: float = 250.0     # [TIR] hiperglucemia nivel 2
    histeresis: float = 10.0              # [PROP] el pico termina al bajar de (umbral - histeresis)
    min_duracion_pico_min: int = 15       # [PROP] tiempo minimo por encima del umbral para contar
    # --- Hipoglucemias ---
    umbral_hipo: float = 70.0             # [TIR]
    umbral_hipo_grave: float = 54.0       # [TIR]
    min_duracion_hipo_min: int = 15       # consenso de eventos (de memoria, no verificado)
    # --- Respuesta a una comida ---
    ventana_pico_min: int = 120           # [ADA] 1-2 h tras el inicio de la comida
    ventana_extra_min: int = 180          # informativa: picos tardios
    ventana_previa_min: int = 60          # [MAJ] pendiente previa sobre 60 min
    pendiente_previa_alta: float = 1.0    # [MAJ] mg/dL/min; por encima = "subida previa"
    cobertura_min_ventana: float = 0.7    # [PROP] % minimo de lecturas esperadas en la ventana
    # --- Recomendacion de alternativa ---
    reduccion_min_hidratos_g: float = 10.0   # [NB] 10-15 g
    mejora_min_mgdl: float = 20.0            # [PROP] un plato probado solo se ofrece si baja el pico >= 20 mg/dL
    repeticiones_revision: int = 3           # [NB] >= 3 veces en 7 dias
    dias_revision: int = 7                   # [NB]


OBJETIVOS_TIR = {
    "estandar": {"tir_70_180_min": 70, "tar_180_max": 25, "tar_250_max": 5, "tbr_70_max": 4, "tbr_54_max": 1},
    "fragil":   {"tir_70_180_min": 50, "tar_180_max": 50, "tar_250_max": 10, "tbr_70_max": 1, "tbr_54_max": None},
}
