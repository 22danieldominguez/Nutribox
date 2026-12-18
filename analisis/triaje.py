"""
Triaje semanal de un paciente: decide cuanta atencion profesional necesita su informe.

IDEA: el nutricionista SIEMPRE ve el informe (nunca hay decision clinica automatica), pero el tiempo
que dedica depende del nivel:
    verde    -> hojear el resumen y aprobar            (minutos bajos)
    amarillo -> mirar picos, respuestas y propuesta     (minutos medios)
    rojo     -> revision completa / contactar al paciente o derivar al medico

Las lineas rojas usan SOLO los limites de seguridad del consenso [TIR] (Battelino 2019):
    <54 mg/dL >= 1 % del tiempo, <70 >= 4 %, >250 >= 5 %.
El resto de reglas (amarillo) son [PROP]: hay que validarlas con un dietista antes de usarlas con personas.
"""
from math import isfinite
from typing import Dict, List

from criterios import Criterios

# Datos minimos para fiarse de un informe (si no se llega, un humano debe decidir: nivel amarillo)
MIN_DIAS_DATOS = 3.0          # [PROP]
PICOS_PARA_AMARILLO = 5       # [PROP] muchos picos en una semana aunque el tiempo en rango sea bueno
MARGEN_SEGURIDAD_MGDL = 6     # [PROP] el sensor tiene ruido: un minimo de 54-59 puede ser un 53 real (visto en el banco de pruebas)

VERDE, AMARILLO, ROJO = "verde", "amarillo", "rojo"
ORDEN = {VERDE: 0, AMARILLO: 1, ROJO: 2}


def triaje_semanal(tir: Dict, picos: List[Dict], hipos: List[Dict], c: Criterios = Criterios(),
                   margen: float = MARGEN_SEGURIDAD_MGDL) -> Dict:
    """
    tir   -> salida de picos.metricas_tir()   (dict; vacio si no hay datos)
    picos -> salida de picos.detectar_picos()
    hipos -> salida de picos.detectar_hipos()
    margen -> mg/dL extra sobre el limite de hipoglucemia grave (0 = limite exacto; lo usa el banco de pruebas como "verdad")
    Devuelve {"nivel": verde|amarillo|rojo, "motivos": [str, ...]}
    """
    motivos_rojo, motivos_amarillo = [], []

    # Una incidencia conocida no desaparece por tener pocos días de datos.
    if any(h.get("grave") or h.get("glucosa_minima", 999) < c.umbral_hipo_grave + margen for h in hipos):
        motivos_rojo.append("evento marcado para revisión por el simulador")
    campos = ("dias_datos", "tbr_54", "tbr_70", "tar_250")
    if not tir or not all(isinstance(tir.get(k), (int, float)) and isfinite(tir[k]) and tir[k]>=0 for k in campos):
        return {"nivel": ROJO if motivos_rojo else AMARILLO, "motivos": motivos_rojo + ["datos incompletos"]}
    # 2) Lineas rojas de seguridad [TIR]
    if tir["tbr_54"] >= 1.0:
        motivos_rojo.append("hipoglucemia grave: %.1f %% del tiempo por debajo de 54 mg/dL" % tir["tbr_54"])
    if tir["tbr_70"] >= 4.0:
        motivos_rojo.append("%.1f %% del tiempo por debajo de 70 mg/dL (limite 4 %%)" % tir["tbr_70"])
    if tir["tar_250"] >= 5.0:
        motivos_rojo.append("%.1f %% del tiempo por encima de 250 mg/dL (limite 5 %%)" % tir["tar_250"])
    if motivos_rojo:
        return {"nivel": ROJO, "motivos": motivos_rojo}

    if tir["dias_datos"] < MIN_DIAS_DATOS or not tir.get("cumple_objetivos"):
        return {"nivel": AMARILLO, "motivos": ["datos insuficientes para la simulación"]}

    # 3) Amarillo: algun objetivo de tiempo en rango no se cumple, o demasiados picos
    incumplidos = [k for k, ok in tir.get("cumple_objetivos", {}).items() if not ok]
    if incumplidos:
        motivos_amarillo.append("objetivos [TIR] sin cumplir: " + ", ".join(incumplidos))
    if len(picos) >= PICOS_PARA_AMARILLO:
        motivos_amarillo.append("%d picos en la ventana (>= %d)" % (len(picos), PICOS_PARA_AMARILLO))
    if motivos_amarillo:
        return {"nivel": AMARILLO, "motivos": motivos_amarillo}

    return {"nivel": VERDE, "motivos": ["objetivos [TIR] cumplidos"]}
