"""
Respuesta glucemica a cada comida y marcado de anomalias.

Para cada comida (hora de inicio t):
  base          glucosa en t (ultima lectura en los 15 min previos; si no hay, media de los 30 min previos)
  pico_2h       maximo en [t, t+120 min]                          [ADA] 1-2 h tras el inicio
  delta         pico_2h - base
  media_2h      glucosa media ponderada por tiempo en 2 h          [MAJ] > 180 = hiperglucemia posprandial
  iauc          area incremental sobre la base (mg/dL*h)
  pendiente     tendencia de los 60 min previos (mg/dL/min)        [MAJ] > 1 = subida previa
Clasificacion: NORMAL, ANOMALA (pico > 180), ANOMALA_NIVEL2 (pico > 250), SIN_DATOS.
"""
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from criterios import Criterios
from picos import intervalo_mediano_min, trapecio


def momento_del_dia(ts: pd.Timestamp) -> str:
    h = ts.hour + ts.minute / 60.0
    if h < 11:
        return "desayuno"
    if h < 17:
        return "comida"
    return "cena"


def _en_ventana(df, t0, t1):
    return df[(df.time >= t0) & (df.time <= t1)]


def analizar_comida(df: pd.DataFrame, hora: pd.Timestamp, otras_horas: List[pd.Timestamp],
                    c: Criterios = Criterios()) -> Dict:
    iv = intervalo_mediano_min(df)
    td = pd.Timedelta
    post = _en_ventana(df, hora, hora + td(minutes=c.ventana_pico_min))
    esperadas = c.ventana_pico_min / iv + 1
    r: Dict = {"hora": hora, "momento": momento_del_dia(hora), "lecturas_ventana": len(post)}

    if len(post) < c.cobertura_min_ventana * esperadas:
        r.update(clasificacion="SIN_DATOS", motivo="menos del %d%% de las lecturas esperadas en las 2 h posteriores"
                 % int(c.cobertura_min_ventana * 100), notas=[])
        return r

    previo15 = _en_ventana(df, hora - td(minutes=15), hora)
    previo30 = _en_ventana(df, hora - td(minutes=30), hora)
    if len(previo15):
        base = float(previo15.gl.iloc[-1])
    elif len(previo30):
        base = float(previo30.gl.mean())
    else:
        base = float(post.gl.iloc[0])
        r["base_estimada"] = True

    pico = float(post.gl.max())
    hora_pico = post.time.loc[post.gl.idxmax()]
    horas = (post.time - post.time.iloc[0]).dt.total_seconds().to_numpy() / 3600.0
    gl = post.gl.to_numpy()
    dur_h = max(horas[-1], 1e-9)
    media = float(trapecio(gl, horas) / dur_h) if len(post) > 1 else float(gl[0])
    iauc = float(trapecio(np.clip(gl - base, 0, None), horas)) if len(post) > 1 else 0.0
    ext = _en_ventana(df, hora, hora + td(minutes=c.ventana_extra_min))

    pendiente = None
    previa = _en_ventana(df, hora - td(minutes=c.ventana_previa_min), hora)
    if len(previa) >= 4:
        x = (previa.time - previa.time.iloc[0]).dt.total_seconds().to_numpy() / 60.0
        pendiente = float(np.polyfit(x, previa.gl.to_numpy(), 1)[0])

    notas = []
    if base > c.umbral_pico:
        notas.append("la glucosa ya estaba por encima de 180 antes de comer: el pico no es atribuible solo a la comida")
    if pendiente is not None and pendiente > c.pendiente_previa_alta:
        notas.append("glucosa subiendo antes de comer (%.1f mg/dL/min): puede magnificar el pico" % pendiente)
    if any(hora < h <= hora + td(minutes=c.ventana_pico_min) for h in otras_horas):
        notas.append("otra comida dentro de las 2 h posteriores: respuesta solapada")
    if media > c.umbral_pico:
        notas.append("glucosa media de 2 h > 180 (hiperglucemia posprandial según Majithia 2017)")

    clasif = "NORMAL"
    if pico > c.umbral_pico_nivel2:
        clasif = "ANOMALA_NIVEL2"
    elif pico > c.umbral_pico:
        clasif = "ANOMALA"

    r.update(clasificacion=clasif, base=round(base, 1), pico_2h=round(pico, 1), hora_pico=hora_pico,
             min_hasta_pico=round((hora_pico - hora).total_seconds() / 60.0, 1),
             delta=round(pico - base, 1), media_2h=round(media, 1), iauc_mgdl_h=round(iauc, 1),
             pico_3h=round(float(ext.gl.max()), 1), pendiente_previa=None if pendiente is None else round(pendiente, 2),
             atribuible_a_comida=base <= c.umbral_pico, notas=notas)
    return r


def analizar_comidas(df: pd.DataFrame, comidas: pd.DataFrame, c: Criterios = Criterios()) -> List[Dict]:
    """Analiza todas las comidas de un paciente (comidas ya filtradas por paciente)."""
    horas = list(comidas.mealtime)
    out = []
    for _, fila in comidas.iterrows():
        r = analizar_comida(df, fila.mealtime, [h for h in horas if h != fila.mealtime], c)
        r["plato"] = fila.plato
        r["carbs_g"] = None if pd.isna(fila.carbs_g) else float(fila.carbs_g)
        out.append(r)
    return out


def asociar_picos_a_comidas(picos: List[Dict], comidas: List[Dict], ventana_min: int = 150) -> List[Optional[str]]:
    """Para cada pico, el plato cuya hora de inicio queda en los `ventana_min` minutos previos al pico."""
    out = []
    for p in picos:
        previas = [c for c in comidas if pd.Timedelta(0) <= p["hora_pico"] - c["hora"] <= pd.Timedelta(minutes=ventana_min)]
        out.append(str(max(previas, key=lambda c: c["hora"])["plato"]) if previas else None)
    return out
