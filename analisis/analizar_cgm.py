#!/usr/bin/env python3
"""
NutriBox - Analizador de archivos CGM: detecta picos de glucosa, los asocia a comidas y propone otra comida.

Ejemplos:
  python analizar_cgm.py --glucosa datos_ejemplo/hall_glucosa.csv --comidas datos_ejemplo/hall_comidas.csv ^
         --catalogo catalogo_hall.json --grafico
  python analizar_cgm.py --glucosa exportacion_libreview.csv --comidas mis_comidas.csv --grafico
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

import comidas as mod_comidas
import informe
import lectores
import picos as mod_picos
import recomendador
from criterios import Criterios

AQUI = Path(__file__).resolve().parent


def analizar_paciente(pid, df, comidas_p, catalogo, c, perfil):
    """Pipeline completo para un paciente. Devuelve un dict serializable."""
    tir = mod_picos.metricas_tir(df, c, perfil)
    picos = mod_picos.detectar_picos(df, c)
    hipos = mod_picos.detectar_hipos(df, c)
    res = mod_comidas.analizar_comidas(df, comidas_p, c) if len(comidas_p) else []
    hist = recomendador.historial_personal(res)
    alternativas, revision = {}, {}
    for i, r in enumerate(res):
        if r["clasificacion"].startswith("ANOMALA"):
            alt = recomendador.proponer_alternativas(r, catalogo, hist, c)
            if alt:
                alternativas[i] = alt
            revision[r["plato"]] = recomendador.requiere_revision(res, r["plato"], c)
    return {"tir": tir, "picos": picos, "hipos": hipos, "comidas": res,
            "alternativas": alternativas, "revision": revision}


def main():
    ap = argparse.ArgumentParser(description="Analizador de picos de glucosa NutriBox")
    ap.add_argument("--glucosa", required=True, help="CSV exportado del sensor (Libre, Dexcom o generico)")
    ap.add_argument("--comidas", help="CSV con hora y plato de cada comida (si no, se usan los hidratos del sensor)")
    ap.add_argument("--catalogo", default=str(AQUI / "catalogo_comidas.json"))
    ap.add_argument("--paciente", help="analizar solo este id")
    ap.add_argument("--umbral", type=float, default=180.0, help="umbral de pico en mg/dL (ADA: 180)")
    ap.add_argument("--perfil", choices=["estandar", "fragil"], default="estandar")
    ap.add_argument("--salida", default=str(AQUI / "resultados"))
    ap.add_argument("--grafico", action="store_true")
    ap.add_argument("--pdf", action="store_true", help="genera informe PDF y TXT por paciente")
    ap.add_argument("--mes-primero", action="store_true", help="fechas MM/DD/AAAA en vez de DD/MM/AAAA")
    ap.add_argument("--col-tiempo"); ap.add_argument("--col-glucosa"); ap.add_argument("--col-id")
    a = ap.parse_args()

    c = Criterios(umbral_pico=a.umbral)
    dayfirst = not a.mes_primero
    try:
        glu = lectores.leer_glucosa(a.glucosa, a.col_tiempo, a.col_glucosa, a.col_id, dayfirst)
        com = (lectores.leer_comidas(a.comidas, dayfirst) if a.comidas
               else lectores.comidas_desde_archivo_cgm(a.glucosa, dayfirst))
        catalogo = recomendador.cargar_catalogo(a.catalogo)
    except (ValueError, OSError) as e:
        sys.exit(f"ERROR: {e}")

    print(informe.AVISO)
    resultados = {}
    for pid, df in glu.groupby("id"):
        if a.paciente and pid != a.paciente:
            continue
        df = df[["time", "gl"]].reset_index(drop=True)
        cp = com[com.id.isna() | (com.id == pid)] if "id" in com else com
        r = analizar_paciente(pid, df, cp, catalogo, c, a.perfil)
        resultados[pid] = r
        print(informe.texto_paciente(pid, r["tir"], r["picos"], r["hipos"], r["comidas"], r["alternativas"], r["revision"]))
        if a.grafico:
            Path(a.salida).mkdir(parents=True, exist_ok=True)
            informe.grafico(Path(a.salida), pid, df, r["picos"], r["comidas"], c.umbral_pico)
    if not resultados:
        sys.exit("No hay datos para el paciente indicado.")
    if a.pdf:
        try:
            import informe_pdf
        except ImportError as e:
            sys.exit(f"Para --pdf instala: pip install reportlab matplotlib ({e})")
        from datetime import datetime
        for pid, r in resultados.items():
            df = glu[glu.id == pid][["time", "gl"]].reset_index(drop=True)
            base = Path(a.salida) / f"NutriBox_informe_{pid}_{datetime.now():%Y%m%d}"
            pdf = informe_pdf.generar_pdf(base.with_suffix(".pdf"), pid, df, r["tir"], r["picos"], r["hipos"],
                                          r["comidas"], r["alternativas"], r["revision"], c.umbral_pico)
            txt = informe_pdf.generar_txt(base.with_suffix(".txt"), pid, r["tir"], r["picos"], r["hipos"],
                                          r["comidas"], r["alternativas"], r["revision"])
            print(f"Informe: {pdf}\nTexto:   {txt}")
    informe.guardar(Path(a.salida), resultados)
    print("=" * 78)
    print(f"Guardado en {a.salida}: analisis.json, picos.csv, comidas.csv")


if __name__ == "__main__":
    main()
