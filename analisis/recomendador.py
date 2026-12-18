"""
Alternativa para una comida que provoco un pico.

Dos fuentes de evidencia, de mas a menos fiable:
  1. PERSONAL: lo que ese mismo paciente respondio a otros platos del catalogo en el archivo [HALL]
     (la respuesta a una misma comida es individual).
  2. NUTRICIONAL: hidratos, fibra e indice glucemico del plato [ADA-N][NB]. Son valores PROPUESTOS en
     catalogo_comidas.json y deben validarse con un dietista (BEDCA).
Un plato que ya produjo un pico (> 180) en ese paciente se descarta; solo se ofrece como ultimo recurso,
avisando, si baja el pico >= 20 mg/dL respecto al plato marcado.
"""
import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from criterios import Criterios


def cargar_catalogo(ruta) -> List[Dict]:
    return json.loads(Path(ruta).read_text(encoding="utf-8"))["platos"]


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def historial_personal(resultados: List[Dict]) -> Dict[str, List[float]]:
    """plato -> lista de picos de 2 h observados (solo comidas con datos suficientes)."""
    h: Dict[str, List[float]] = {}
    for r in resultados:
        if r.get("clasificacion") in ("NORMAL", "ANOMALA", "ANOMALA_NIVEL2"):
            h.setdefault(r["plato"], []).append(r["pico_2h"])
    return h


def _plato(catalogo, plato_id) -> Optional[Dict]:
    return next((p for p in catalogo if p["id"] == plato_id or p["nombre"] == plato_id), None)


def proponer_alternativas(comida: Dict, catalogo: List[Dict], historial: Dict[str, List[float]],
                          c: Criterios = Criterios(), n: int = 3) -> List[Dict]:
    """Devuelve hasta n alternativas ordenadas (la primera es la 'comida secundaria' propuesta)."""
    ref = _plato(catalogo, comida["plato"])
    ref_id = ref["id"] if ref else comida["plato"]
    ref_carbs = (ref or {}).get("carbs_g") or comida.get("carbs_g")
    ref_fibra = (ref or {}).get("fibra_g")
    ref_ig = (ref or {}).get("ig")
    momento = (ref or {}).get("momento") or comida["momento"]
    puntuadas = []

    for cand in catalogo:
        if cand["id"] == ref_id or cand["momento"] != momento:
            continue
        vistos = historial.get(cand["id"], []) + historial.get(cand["nombre"], [])
        peor = max(vistos) if vistos else None
        if peor is not None and peor > c.umbral_pico:
            continue                              # ya le provoco pico: se descarta
        razones, score = [], 0.0

        if peor is not None:                      # evidencia personal favorable
            score += 1.0   # la evidencia personal domina sobre la estimacion nutricional (max. 0.8)
            razones.append("en este paciente dio un pico de %.0f mg/dL (<= 180)" % peor)

        cc = cand.get("carbs_g")
        if ref_carbs and cc is not None:
            red = ref_carbs - cc
            if red >= c.reduccion_min_hidratos_g:
                score += 0.45 * _clip(red / 15.0, 0, 1)
                razones.append("%.0f g menos de hidratos (%.0f frente a %.0f g)" % (red, cc, ref_carbs))
            elif peor is None:
                continue                          # sin evidencia personal y sin reduccion suficiente
        elif peor is None:
            continue                              # sin macros ni evidencia: no se puede justificar

        if ref_fibra is not None and cand.get("fibra_g") is not None and cand["fibra_g"] > ref_fibra:
            score += 0.2 * _clip((cand["fibra_g"] - ref_fibra) / 5.0, 0, 1)
            razones.append("%.0f g más de fibra" % (cand["fibra_g"] - ref_fibra))
        if ref_ig is not None and cand.get("ig") is not None and cand["ig"] < ref_ig:
            score += 0.15 * _clip((ref_ig - cand["ig"]) / 20.0, 0, 1)
            razones.append("índice glucémico más bajo (%d frente a %d)" % (cand["ig"], ref_ig))
        puntuadas.append({"plato": cand["nombre"], "id": cand["id"], "puntuacion": round(score, 2),
                          "razones": razones, "valores": {k: cand.get(k) for k in ("carbs_g", "fibra_g", "ig")}})

    puntuadas.sort(key=lambda x: -x["puntuacion"])
    if puntuadas:
        return puntuadas[:n]

    # Sin alternativa que cumpla: ofrecer un plato ya probado en este paciente solo si mejora de forma relevante
    pico_ref = comida.get("pico_2h")
    probados = [(max(v), k) for k, v in historial.items() if k != comida["plato"]
                and (_plato(catalogo, k) or {}).get("momento", momento) == momento
                and pico_ref is not None and max(v) <= pico_ref - c.mejora_min_mgdl]
    if probados:
        pico, nombre = min(probados)
        return [{"plato": nombre, "id": nombre, "puntuacion": 0.0,
                 "razones": ["pico observado de %.0f mg/dL en este paciente frente a %.0f con el plato marcado"
                             "%s; revisar con el dietista" % (pico, pico_ref,
                             "" if pico <= c.umbral_pico else " (aún supera 180)")], "valores": {}}]
    return []


def requiere_revision(resultados: List[Dict], plato: str, c: Criterios = Criterios()) -> bool:
    """[NB] >= 3 picos tras el mismo plato en 7 dias -> revision por el dietista."""
    picos = sorted(r["hora"] for r in resultados
                   if r["plato"] == plato and r.get("clasificacion", "").startswith("ANOMALA"))
    for i, t in enumerate(picos):
        if sum(1 for u in picos[i:] if (u - t).days < c.dias_revision) >= c.repeticiones_revision:
            return True
    return False
