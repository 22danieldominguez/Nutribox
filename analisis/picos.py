"""
Deteccion de picos (excursiones por encima del umbral), hipoglucemias y metricas de tiempo en rango.
Trabaja sobre un DataFrame de UN paciente con columnas [time, gl] ordenado por tiempo.
"""
from typing import Dict, List

import numpy as np
import pandas as pd

from criterios import OBJETIVOS_TIR, Criterios

# NumPy 2 renombro trapz -> trapezoid
trapecio = getattr(np, "trapezoid", None) or np.trapz


def intervalo_mediano_min(df: pd.DataFrame) -> float:
    """Minutos entre lecturas (5 en Dexcom, 15 en Libre)."""
    if len(df) < 2:
        return 5.0
    return float(df.time.diff().dt.total_seconds().median() / 60.0)


def limite_hueco_min(intervalo: float) -> float:
    """Separacion a partir de la cual se considera que el sensor perdio senal."""
    return max(20.0, 2.0 * intervalo + 1.0)


def _pesos_min(df: pd.DataFrame, hueco: float, intervalo: float) -> np.ndarray:
    """Minutos que representa cada lectura (hasta la siguiente, acotado por el hueco maximo)."""
    dt = df.time.diff().shift(-1).dt.total_seconds().div(60.0).to_numpy(dtype=float, copy=True)
    dt[-1] = intervalo
    return np.where(dt > hueco, intervalo, dt)


def metricas_tir(df: pd.DataFrame, c: Criterios = Criterios(), perfil: str = "estandar") -> Dict:
    """Tiempo en rango segun el consenso internacional [TIR] y comparacion con su objetivo."""
    if df.empty:
        return {}
    iv = intervalo_mediano_min(df)
    w = _pesos_min(df, limite_hueco_min(iv), iv)
    total = w.sum()
    gl = df.gl.to_numpy()

    def pct(mask):
        return float(100.0 * w[mask].sum() / total)

    m = {
        "dias_datos": round(total / 1440.0, 2),
        "intervalo_min": round(iv, 1),
        "glucosa_media": round(float(np.average(gl, weights=w)), 1),
        "tir_70_180": round(pct((gl >= c.umbral_hipo) & (gl <= c.umbral_pico)), 1),
        "tar_180": round(pct(gl > c.umbral_pico), 1),
        "tar_250": round(pct(gl > c.umbral_pico_nivel2), 1),
        "tbr_70": round(pct(gl < c.umbral_hipo), 1),
        "tbr_54": round(pct(gl < c.umbral_hipo_grave), 1),
    }
    o = OBJETIVOS_TIR[perfil]
    cumple = {
        "tir_70_180": m["tir_70_180"] >= o["tir_70_180_min"],
        "tar_180": m["tar_180"] < o["tar_180_max"],
        "tar_250": m["tar_250"] < o["tar_250_max"],
        "tbr_70": m["tbr_70"] < o["tbr_70_max"],
    }
    if o["tbr_54_max"] is not None:
        cumple["tbr_54"] = m["tbr_54"] < o["tbr_54_max"]
    m["objetivo_perfil"] = perfil
    m["cumple_objetivos"] = cumple
    return m


def _segmentos(df: pd.DataFrame, entra, sigue, hueco: float) -> List[pd.DataFrame]:
    """Trozos consecutivos que empiezan cuando entra(gl) y continuan mientras sigue(gl) (histeresis)."""
    t = df.time.to_numpy()
    gl = df.gl.to_numpy()
    out, ini, i = [], None, 0
    n = len(df)
    while i < n:
        if ini is None:
            if entra(gl[i]):
                ini = i
        else:
            hueco_i = (t[i] - t[i - 1]) / np.timedelta64(1, "m") > hueco
            if hueco_i or not sigue(gl[i]):
                out.append(df.iloc[ini:i])
                ini = i if (hueco_i and entra(gl[i])) else None
        i += 1
    if ini is not None:
        out.append(df.iloc[ini:])
    return out


def detectar_picos(df: pd.DataFrame, c: Criterios = Criterios()) -> List[Dict]:
    """
    Pico = tramo en el que la glucosa supera umbral_pico y no baja de (umbral - histeresis).
    Solo cuenta si pasa >= min_duracion_pico_min por encima del umbral.
    """
    if df.empty:
        return []
    iv = intervalo_mediano_min(df)
    hueco = limite_hueco_min(iv)
    salida = c.umbral_pico - c.histeresis
    eventos = []
    for seg in _segmentos(df, lambda g: g > c.umbral_pico, lambda g: g > salida, hueco):
        por_encima = seg[seg.gl > c.umbral_pico]
        if por_encima.empty:
            continue
        dur = (por_encima.time.iloc[-1] - por_encima.time.iloc[0]).total_seconds() / 60.0 + iv
        if dur < c.min_duracion_pico_min:
            continue
        ipico = seg.gl.idxmax()
        horas = (seg.time - seg.time.iloc[0]).dt.total_seconds().to_numpy() / 3600.0
        area = float(trapecio(np.clip(seg.gl.to_numpy() - c.umbral_pico, 0, None), horas)) if len(seg) > 1 else 0.0
        pico = float(seg.gl.loc[ipico])
        eventos.append({
            "inicio": seg.time.iloc[0], "fin": seg.time.iloc[-1],
            "hora_pico": seg.time.loc[ipico], "glucosa_pico": pico,
            "minutos_sobre_umbral": round(dur, 1),
            "area_sobre_umbral_mgdl_h": round(area, 1),
            "min_hasta_pico": round((seg.time.loc[ipico] - seg.time.iloc[0]).total_seconds() / 60.0, 1),
            "nivel": 2 if pico > c.umbral_pico_nivel2 else 1,
        })
    return eventos


def detectar_hipos(df: pd.DataFrame, c: Criterios = Criterios()) -> List[Dict]:
    """Hipoglucemias: tramo < 70 mg/dL de al menos min_duracion_hipo_min; grave si baja de 54."""
    if df.empty:
        return []
    iv = intervalo_mediano_min(df)
    hueco = limite_hueco_min(iv)
    eventos = []
    for seg in _segmentos(df, lambda g: g < c.umbral_hipo, lambda g: g < c.umbral_hipo + c.histeresis / 2, hueco):
        bajo = seg[seg.gl < c.umbral_hipo]
        if bajo.empty:
            continue
        dur = (bajo.time.iloc[-1] - bajo.time.iloc[0]).total_seconds() / 60.0 + iv
        if dur < c.min_duracion_hipo_min:
            continue
        minimo = float(seg.gl.min())
        eventos.append({"inicio": seg.time.iloc[0], "fin": seg.time.iloc[-1],
                        "hora_minimo": seg.time.loc[seg.gl.idxmin()], "glucosa_minima": minimo,
                        "minutos_bajo_70": round(dur, 1), "grave": minimo < c.umbral_hipo_grave})
    return eventos
