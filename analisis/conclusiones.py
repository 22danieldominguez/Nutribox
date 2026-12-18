"""Conclusiones automaticas en lenguaje claro para el dietista (comparten PDF y TXT). No prescriben tratamiento."""
from typing import Dict, List

import pandas as pd

from comidas import asociar_picos_a_comidas

BANDAS = [("la madrugada (0-6 h)", 0, 6), ("el desayuno (6-11 h)", 6, 11),
          ("la comida (11-17 h)", 11, 17), ("la cena (17-23 h)", 17, 23), ("la noche (23-24 h)", 23, 24)]


def _n(x, d=1):
    return f"{x:.{d}f}".replace(".", ",")


def conclusiones(tir: Dict, picos: List[Dict], hipos: List[Dict], comidas: List[Dict],
                 alternativas: Dict[int, List[Dict]], revision: Dict[str, bool]) -> List[Dict]:
    """Lista de {nivel: ok|atencion|alerta|info, texto}."""
    out = []
    ok = tir["cumple_objetivos"]
    out.append({"nivel": "ok" if ok["tir_70_180"] else "atencion",
                "texto": f"Tiempo en rango 70-180 mg/dL: {_n(tir['tir_70_180'])} % "
                         f"({'cumple' if ok['tir_70_180'] else 'no cumple'} el objetivo del consenso internacional)."})
    if not ok["tar_180"] or not ok["tar_250"]:
        out.append({"nivel": "atencion", "texto": f"Tiempo por encima de 180: {_n(tir['tar_180'])} %; "
                                                  f"por encima de 250: {_n(tir['tar_250'])} %. Supera el objetivo."})
    if picos:
        niv2 = sum(1 for p in picos if p["nivel"] == 2)
        asoc = asociar_picos_a_comidas(picos, comidas)
        con = sum(1 for a in asoc if a)
        txt = f"Se detectaron {len(picos)} picos por encima de 180 mg/dL"
        txt += f" ({niv2} por encima de 250)." if niv2 else "."
        txt += f" {con} siguen a una comida registrada y {len(picos) - con} no tienen comida asociada."
        out.append({"nivel": "alerta" if niv2 else "atencion", "texto": txt})
        horas = pd.Series([p["hora_pico"].hour for p in picos])
        for nombre, a, b in BANDAS:
            n = int(((horas >= a) & (horas < b)).sum())
            if len(picos) >= 4 and n >= 3 and n / len(picos) >= 0.4:
                out.append({"nivel": "info", "texto": f"{n} de {len(picos)} picos ocurren en {nombre}."})
                break
        if len(picos) - con > 0 and comidas:
            out.append({"nivel": "info", "texto": "Registrar todas las comidas permitiría atribuir los picos sin comida asociada."})
        elif not comidas:
            out.append({"nivel": "info", "texto": "No hay comidas registradas: no se puede atribuir ningun pico a un plato."})
    else:
        out.append({"nivel": "ok", "texto": "No se detectaron picos por encima de 180 mg/dL."})

    malas = [r for r in comidas if r["clasificacion"].startswith("ANOMALA")]
    if comidas:
        peor = max((r for r in comidas if r["clasificacion"] != "SIN_DATOS"), key=lambda r: r["pico_2h"], default=None)
        evalu = sum(1 for r in comidas if r["clasificacion"] != "SIN_DATOS")
        out.append({"nivel": "alerta" if malas else "ok",
                    "texto": f"{len(malas)} de {evalu} comidas evaluadas superan 180 mg/dL en las 2 h posteriores."
                             + (f" La peor: {peor['plato']} (pico {peor['pico_2h']:.0f}, +{peor['delta']:.0f} mg/dL)." if malas and peor else "")})
        if len(comidas) - evalu:
            out.append({"nivel": "info", "texto": f"{len(comidas) - evalu} comidas no se pudieron evaluar por falta de datos del sensor."})
        for i, a in alternativas.items():
            out.append({"nivel": "info", "texto": f"Para {comidas[i]['plato']}: comida secundaria propuesta, {a[0]['plato']}."})
        for plato, rev in revision.items():
            if rev:
                out.append({"nivel": "alerta", "texto": f"{plato}: 3 o más picos en 7 días. Revisión por el dietista."})
    if hipos:
        graves = sum(1 for h in hipos if h["grave"])
        out.append({"nivel": "alerta", "texto": f"{len(hipos)} episodios de glucosa por debajo de 70 mg/dL"
                    + (f" ({graves} por debajo de 54)" if graves else "") +
                    ". Derivar al médico responsable del tratamiento; no ajustar solo la dieta."})
    return out
