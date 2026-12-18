"""Salida del analisis: texto de terminal, JSON, CSV y grafico PNG (opcional, requiere matplotlib)."""
import json
from pathlib import Path
from typing import Dict, List

import pandas as pd

from comidas import asociar_picos_a_comidas

AVISO = ("AVISO: herramienta de apoyo para el dietista, no es un dispositivo medico ni sustituye al medico. "
         "Los umbrales y el catalogo son propuestas que debe validar un profesional.")


def _f(ts) -> str:
    return pd.Timestamp(ts).strftime("%d/%m %H:%M")


def texto_paciente(pid: str, tir: Dict, picos: List[Dict], hipos: List[Dict], comidas: List[Dict],
                   alternativas: Dict[int, List[Dict]], revision: Dict[str, bool]) -> str:
    L = []
    L.append("=" * 78)
    L.append(f"PACIENTE {pid}: {tir['dias_datos']} dias de datos, lectura cada {tir['intervalo_min']:.0f} min, "
             f"glucosa media {tir['glucosa_media']} mg/dL")
    L.append("-" * 78)
    ok = tir["cumple_objetivos"]
    marca = lambda k: "cumple" if ok.get(k) else "NO cumple"
    L.append(f"Tiempo en rango 70-180: {tir['tir_70_180']:5.1f} %  ({marca('tir_70_180')})   "
             f"> 180: {tir['tar_180']:.1f} % ({marca('tar_180')})   > 250: {tir['tar_250']:.1f} % ({marca('tar_250')})")
    L.append(f"Por debajo de 70: {tir['tbr_70']:.1f} % ({marca('tbr_70')})   por debajo de 54: {tir['tbr_54']:.1f} %"
             f"   [perfil {tir['objetivo_perfil']}]")
    L.append("")
    L.append(f"PICOS > 180 mg/dL detectados: {len(picos)}")
    for p, plato in zip(picos, asociar_picos_a_comidas(picos, comidas)):
        L.append(f"  {_f(p['hora_pico'])}  pico {p['glucosa_pico']:.0f}  nivel {p['nivel']}  "
                 f"{p['minutos_sobre_umbral']:.0f} min sobre 180  area {p['area_sobre_umbral_mgdl_h']:.0f} mg/dL*h"
                 f"  -> {('tras ' + plato) if plato else 'sin comida registrada'}")
    if hipos:
        L.append(f"HIPOGLUCEMIAS < 70: {len(hipos)}  (derivar al medico; no ajustar solo la dieta)")
        for h in hipos:
            L.append(f"  {_f(h['hora_minimo'])}  minimo {h['glucosa_minima']:.0f}  {h['minutos_bajo_70']:.0f} min"
                     f"{'  GRAVE' if h['grave'] else ''}")
    if comidas:
        L.append("")
        L.append("COMIDAS")
        L.append(f"  {'hora':<12}{'plato':<34}{'base':>6}{'pico2h':>8}{'delta':>7}  resultado")
        for i, r in enumerate(comidas):
            if r["clasificacion"] == "SIN_DATOS":
                L.append(f"  {_f(r['hora']):<12}{str(r['plato'])[:32]:<34}{'':>6}{'':>8}{'':>7}  sin datos suficientes")
                continue
            L.append(f"  {_f(r['hora']):<12}{str(r['plato'])[:32]:<34}{r['base']:>6.0f}{r['pico_2h']:>8.0f}"
                     f"{r['delta']:>7.0f}  {r['clasificacion']}")
            for n in r["notas"]:
                L.append(f"      - {n}")
            for a in alternativas.get(i, []):
                L.append(f"      >> COMIDA SECUNDARIA: {a['plato']}  ({'; '.join(a['razones'])})")
            if r["clasificacion"].startswith("ANOMALA") and i not in alternativas:
                L.append("      >> sin alternativa justificable con los datos disponibles")
            if revision.get(r["plato"]) and r["clasificacion"].startswith("ANOMALA"):
                L.append("      !! 3 o mas picos con este plato en 7 dias: revision por el dietista")
    return "\n".join(L)


def _serializable(o):
    if isinstance(o, (pd.Timestamp,)):
        return o.isoformat()
    if isinstance(o, dict):
        return {k: _serializable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_serializable(v) for v in o]
    if hasattr(o, "item"):
        return o.item()
    return o


def guardar(salida: Path, resultados: Dict) -> None:
    salida.mkdir(parents=True, exist_ok=True)
    (salida / "analisis.json").write_text(json.dumps(_serializable(resultados), indent=2, ensure_ascii=False),
                                          encoding="utf-8")
    picos = [dict(paciente=p, **e) for p, r in resultados.items() for e in r["picos"]]
    comidas = [dict(paciente=p, **{k: v for k, v in c.items() if k not in ("notas",)},
                    notas=" | ".join(c["notas"]), alternativa=(r["alternativas"].get(i) or [{}])[0].get("plato", ""))
               for p, r in resultados.items() for i, c in enumerate(r["comidas"])]
    if picos:
        pd.DataFrame(picos).to_csv(salida / "picos.csv", index=False)
    if comidas:
        pd.DataFrame(comidas).to_csv(salida / "comidas.csv", index=False)


def grafico(salida: Path, pid: str, df: pd.DataFrame, picos, comidas, umbral: float) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  (grafico omitido: pip install matplotlib)")
        return False
    fig, ax = plt.subplots(figsize=(13, 4.5))
    ax.plot(df.time, df.gl, color="#2E5A3C", lw=1.2)
    ax.axhspan(70, umbral, color="#DCE8D5", alpha=0.6, lw=0)
    ax.axhline(umbral, color="#B03A2E", lw=0.8, ls="--")
    for p in picos:
        ax.axvspan(p["inicio"], p["fin"], color="#B03A2E", alpha=0.18, lw=0)
        ax.annotate(f"{p['glucosa_pico']:.0f}", (p["hora_pico"], p["glucosa_pico"]), textcoords="offset points",
                    xytext=(0, 5), ha="center", fontsize=8, color="#B03A2E")
    for r in comidas:
        malo = r["clasificacion"].startswith("ANOMALA")
        ax.axvline(r["hora"], color="#B03A2E" if malo else "#555", lw=1.2, ls=":")
        ax.text(r["hora"], ax.get_ylim()[1], f" {r['plato']}", rotation=90, va="top", fontsize=8,
                color="#B03A2E" if malo else "#555")
    ax.set_title(f"Paciente {pid}: picos > {umbral:.0f} mg/dL (rojo) y comidas (lineas)")
    ax.set_ylabel("mg/dL")
    fig.tight_layout()
    ruta = salida / f"grafico_{pid}.png"
    fig.savefig(ruta, dpi=130)
    plt.close(fig)
    print(f"  grafico: {ruta}")
    return True
