"""
Banco de pruebas con pacientes SINTETICOS.

QUE MIDE (y que NO):
  - SI mide: cuanto aguanta el detector de picos y el triaje frente a ruido del sensor, huecos de datos
    y distinta frecuencia de muestreo. La "verdad" es la curva SIN ruido ni huecos, analizada con las
    mismas reglas.
  - SI mide: cuantas preguntas de WhatsApp hacen falta (por evento frente a recordatorio fijo).
  - NO mide: si los umbrales son clinicamente correctos ni como respondera un paciente real.
    Los pacientes se inventan con una forma de curva plausible (respuesta individual, Hall 2018),
    no salen de una cohorte. Los resultados NO son evidencia clinica.

Uso (desde la carpeta analisis):
    python banco_pruebas.py                  # 300 pacientes-semana, semilla 7
    python banco_pruebas.py --n 600 --semilla 3
Salida: resultados/banco_pruebas.json y un resumen por pantalla.
"""
import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import picos as P
from criterios import Criterios
from triaje import ORDEN, triaje_semanal

C = Criterios()
INICIO = pd.Timestamp("2026-01-05 00:00")      # lunes
DIAS = 7

# ---------------------------------------------------------------- perfiles de paciente
# base: glucosa en ayunas; k: mg/dL por cada 10 g de hidrato (sensibilidad individual);
# p_hipo: probabilidad de hipoglucemia nocturna POR NOCHE (pacientes con tratamiento que baja la glucosa)
# Calibracion: picos/semana de referencia en CGM real (Hall 2018, ventanas de 7 dias): prediabeticos 1,6; diabeticos 4,8.
PERFILES = {
    "controlado":    {"base": (92, 110),  "k": (8, 13),  "p_hipo": 0.01, "peso": 0.40},
    "moderado":      {"base": (106, 123), "k": (8, 13),  "p_hipo": 0.02, "peso": 0.40},
    "descontrolado": {"base": (112, 130), "k": (10, 14), "p_hipo": 0.03, "peso": 0.20},
}
COMIDAS = [("desayuno", 8.5, 40), ("comida", 14.0, 60), ("cena", 21.0, 50)]   # hora media, hidratos medios (g)
TP_MIN = 55          # minutos hasta el maximo de la respuesta a una comida


def _respuesta(t_min: np.ndarray) -> np.ndarray:
    """Forma de la curva posprandial (maximo 1 en TP_MIN, cola de ~3 h)."""
    x = np.clip(t_min, 0, None) / TP_MIN
    return np.where(t_min < 0, 0.0, x ** 2 * np.exp(2 * (1 - x)))


def generar_semana(rng: np.random.Generator, perfil: str, paso_min: int = 5) -> Tuple[pd.DataFrame, pd.DataFrame, Dict]:
    """Devuelve (serie_limpia, serie_ruidosa_con_huecos, meta). meta lleva las comidas reales."""
    cfg = PERFILES[perfil]
    n = DIAS * 24 * 60 // paso_min
    t = INICIO + pd.to_timedelta(np.arange(n) * paso_min, unit="m")
    minutos = np.arange(n) * paso_min
    base = rng.uniform(*cfg["base"])
    k = rng.uniform(*cfg["k"])
    hora = (minutos % 1440) / 60.0
    g = base + 8 * np.exp(-((hora - 6.5) ** 2) / 2.0)              # subida del amanecer
    comidas = []
    for d in range(DIAS):
        for nombre, h, carbo in COMIDAS:
            if nombre == "desayuno" and rng.random() < 0.15:       # a veces no desayuna
                continue
            t0 = d * 1440 + (h + rng.normal(0, 0.5)) * 60
            hc = float(np.clip(rng.normal(carbo, 15), 10, 120))
            g = g + (k * hc / 10.0) * _respuesta(minutos - t0)
            comidas.append({"inicio": INICIO + pd.Timedelta(minutes=float(t0)), "tipo": nombre, "carbo_g": round(hc)})
        if rng.random() < cfg["p_hipo"]:                          # hipoglucemia nocturna
            t_h = d * 1440 + rng.uniform(150, 330)
            hondo = rng.uniform(48, 66)
            g = g - np.clip(g - hondo, 0, None) * np.exp(-((minutos - t_h) ** 2) / (2 * 25.0 ** 2))
    limpia = pd.DataFrame({"time": t, "gl": np.clip(np.round(g), 40, 400)})

    # ruido de sensor: AR(1) + ruido blanco, y huecos de datos
    ar = np.zeros(n)
    for i in range(1, n):
        ar[i] = 0.8 * ar[i - 1] + rng.normal(0, 2.5)
    ruido = np.clip(np.round(g + ar + rng.normal(0, 3, n)), 40, 400)
    mantener = np.ones(n, bool)
    for d in range(DIAS):
        if rng.random() < 0.5:                                     # un hueco de 20-120 min en la mitad de los dias
            ini = int(d * 1440 / paso_min + rng.uniform(0, 1400) / paso_min)
            mantener[ini: ini + int(rng.uniform(20, 120) / paso_min)] = False
    sucia = pd.DataFrame({"time": t[mantener], "gl": ruido[mantener]}).reset_index(drop=True)
    return limpia, sucia, {"comidas": comidas, "base": base, "k": k}


# ---------------------------------------------------------------- emparejar eventos
def _solapa(a: Dict, b: Dict, tol_min: int = 45) -> bool:
    """Dos picos son el mismo evento si sus intervalos se tocan o sus maximos estan a <= tol_min."""
    if a["inicio"] <= b["fin"] and b["inicio"] <= a["fin"]:
        return True
    return abs((a["hora_pico"] - b["hora_pico"]).total_seconds()) <= tol_min * 60


def comparar_picos(verdad: List[Dict], detectados: List[Dict], sucia: pd.DataFrame, paso_min: int) -> Dict:
    """Aciertos, falsos positivos, perdidos, y error de tiempo del maximo."""
    usados = set()
    aciertos, errores_min = 0, []
    observables = aciertos_obs = 0
    for v in verdad:
        # un evento es "observable" si el sensor dejo >= 70 % de lecturas durante el
        esperado = max(1, int(((v["fin"] - v["inicio"]).total_seconds() / 60) / paso_min) + 1)
        vistas = int(((sucia.time >= v["inicio"]) & (sucia.time <= v["fin"])).sum())
        obs = vistas / esperado >= 0.7
        observables += obs
        for j, d in enumerate(detectados):
            if j not in usados and _solapa(v, d):
                usados.add(j)
                aciertos += 1
                aciertos_obs += obs
                errores_min.append(abs((v["hora_pico"] - d["hora_pico"]).total_seconds()) / 60)
                break
    return {"verdad": len(verdad), "detectados": len(detectados), "aciertos": aciertos,
            "falsos_positivos": len(detectados) - len(usados), "observables": observables, "aciertos_obs": aciertos_obs,
            "err_min": errores_min}


# ---------------------------------------------------------------- estrategias de preguntas
def preguntas_por_estrategia(detectados: List[Dict], fin_serie: pd.Timestamp) -> Dict[str, int]:
    """Cuantas preguntas de WhatsApp se envian por paciente-semana en cada estrategia."""
    ult3 = [p for p in detectados if p["hora_pico"] >= fin_serie - pd.Timedelta(days=3)]
    return {
        "recordatorio_fijo": 14,                       # una por toma (comida/cena), como los avisos de la app
        "evento_tope_produccion": min(len(ult3), 6),   # regla actual: ultimos 3 dias, maximo 6
        "evento_7_dias_max6": min(len(detectados), 6),
        "evento_sin_tope": len(detectados),
    }


def cubiertos(detectados: List[Dict], fin_serie: pd.Timestamp, estrategia: str) -> int:
    """Picos detectados por los que SI se pregunta, segun la estrategia."""
    if estrategia == "recordatorio_fijo":
        return len(detectados)                         # se pregunta por todas las tomas
    if estrategia == "evento_tope_produccion":
        return min(len([p for p in detectados if p["hora_pico"] >= fin_serie - pd.Timedelta(days=3)]), 6)
    if estrategia == "evento_7_dias_max6":
        return min(len(detectados), 6)
    return len(detectados)


# ---------------------------------------------------------------- experimento sintetico
def ejecutar(n: int, semilla: int) -> Dict:
    rng = np.random.default_rng(semilla)
    nombres = list(PERFILES)
    pesos = np.array([PERFILES[p]["peso"] for p in nombres])
    tot = {"verdad": 0, "detectados": 0, "aciertos": 0, "fp": 0, "observables": 0, "aciertos_obs": 0}
    errores, preg = [], {}
    cub = Counter()
    conf = Counter()               # (nivel_verdad, nivel_con_ruido)
    niveles = Counter()
    por_perfil = {p: Counter() for p in nombres}
    picos_perfil = {p: [] for p in nombres}
    for i in range(n):
        perfil = str(rng.choice(nombres, p=pesos / pesos.sum()))
        paso = int(rng.choice([5, 15], p=[0.5, 0.5]))        # Libre guarda cada 15 min, otros cada 5
        limpia, sucia, _ = generar_semana(rng, perfil, paso)
        # analisis "verdad" y "real" con las mismas reglas
        pv, pd_ = P.detectar_picos(limpia, C), P.detectar_picos(sucia, C)
        cmp = comparar_picos(pv, pd_, sucia, paso)
        tot["verdad"] += cmp["verdad"]; tot["detectados"] += cmp["detectados"]
        tot["aciertos"] += cmp["aciertos"]; tot["fp"] += cmp["falsos_positivos"]; tot["observables"] += cmp["observables"]; tot["aciertos_obs"] += cmp["aciertos_obs"]
        errores += cmp["err_min"]
        # triaje
        tv = triaje_semanal(P.metricas_tir(limpia, C), pv, P.detectar_hipos(limpia, C), C, margen=0)["nivel"]   # verdad: limite exacto
        tr = triaje_semanal(P.metricas_tir(sucia, C), pd_, P.detectar_hipos(sucia, C), C)["nivel"]
        conf[(tv, tr)] += 1
        niveles[tr] += 1
        por_perfil[perfil][tr] += 1
        picos_perfil[perfil].append(len(pd_))
        # preguntas
        fin = sucia.time.iloc[-1]
        for est, q in preguntas_por_estrategia(pd_, fin).items():
            preg.setdefault(est, []).append(q)
            cub[est] += cubiertos(pd_, fin, est) if est != "recordatorio_fijo" else cmp["detectados"]
    # --- resumen
    prec = tot["aciertos"] / tot["detectados"] if tot["detectados"] else None
    rec = tot["aciertos"] / tot["verdad"] if tot["verdad"] else None
    rec_obs = tot["aciertos_obs"] / tot["observables"] if tot["observables"] else None
    rojo_verde = sum(v for (a, b), v in conf.items() if a == "rojo" and b == "verde")
    sub = sum(v for (a, b), v in conf.items() if ORDEN[b] < ORDEN[a])
    sobre = sum(v for (a, b), v in conf.items() if ORDEN[b] > ORDEN[a])
    return {
        "n_pacientes_semana": n, "semilla": semilla,
        "deteccion": {"picos_reales": tot["verdad"], "picos_detectados": tot["detectados"],
                      "precision": prec, "recall": rec, "recall_observables": rec_obs,
                      "falsos_positivos": tot["fp"],
                      "error_mediano_min": float(np.median(errores)) if errores else None,
                      "error_p90_min": float(np.percentile(errores, 90)) if errores else None},
        "triaje": {"reparto_con_ruido": {k: niveles[k] / n for k in ("verde", "amarillo", "rojo")},
                   "reparto_por_perfil": {p: {k: c[k] / max(1, sum(c.values())) for k in ("verde", "amarillo", "rojo")}
                                          for p, c in por_perfil.items()},
                   "rojo_clasificado_verde": rojo_verde,
                   "infraclasificados": sub, "sobreclasificados": sobre,
                   "coincidencia_con_verdad": sum(v for (a, b), v in conf.items() if a == b) / n},
        "preguntas_por_paciente_semana": {e: float(np.mean(v)) for e, v in preg.items()},
        "picos_detectados_por_paciente_semana": tot["detectados"] / n,
        "picos_por_semana_y_perfil": {p: float(np.mean(v)) if v else None for p, v in picos_perfil.items()},
    }


# ---------------------------------------------------------------- datos reales (Hall 2018)
def reparto_real(ruta_glu: Path, ruta_diag: Path) -> Dict:
    """Triaje semanal sobre CGM REAL (Hall 2018, ya incluido en datos_ejemplo). Ventanas de 7 dias con >= 5 dias de datos."""
    glu = pd.read_csv(ruta_glu, parse_dates=["time"])
    diag = pd.read_csv(ruta_diag).set_index("id")["diagnosis"].to_dict()
    cuenta = {}
    for pid, g in glu.groupby("id"):
        g = g.sort_values("time").reset_index(drop=True)
        ini = g.time.iloc[0]
        while ini + pd.Timedelta(days=5) <= g.time.iloc[-1]:
            w = g[(g.time >= ini) & (g.time < ini + pd.Timedelta(days=7))].reset_index(drop=True)
            if len(w) > 0 and (w.time.iloc[-1] - w.time.iloc[0]).total_seconds() / 86400 >= 5:
                nivel = triaje_semanal(P.metricas_tir(w, C), P.detectar_picos(w, C), P.detectar_hipos(w, C), C)["nivel"]
                d = diag.get(pid, "desconocido")
                cuenta.setdefault(d, Counter())[nivel] += 1
            ini += pd.Timedelta(days=7)
    return {d: {"ventanas": sum(c.values()), **{k: c[k] / sum(c.values()) for k in ("verde", "amarillo", "rojo")}}
            for d, c in cuenta.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--semilla", type=int, default=7)
    a = ap.parse_args()
    res = ejecutar(a.n, a.semilla)
    base = Path(__file__).resolve().parent
    glu, diag = base / "datos_ejemplo" / "hall_19_pacientes.csv", base / "datos_ejemplo" / "hall_diagnosticos.csv"
    if glu.exists() and diag.exists():
        res["reparto_triaje_datos_reales_hall"] = reparto_real(glu, diag)
    out = base / "resultados"
    out.mkdir(exist_ok=True)
    (out / "banco_pruebas.json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    print(json.dumps(res, indent=2, ensure_ascii=False, default=float))


if __name__ == "__main__":
    main()
