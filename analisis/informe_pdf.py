"""
Informe PDF visual para el nutricionista (A4, un paciente por archivo) y version de texto.
Solo usa la fuente Helvetica y simbolos ASCII para los operadores (>=, <=, ->), sin dependencias de fuentes.
Requiere: reportlab, matplotlib.
"""
import io
from datetime import datetime
from pathlib import Path
from typing import Dict, List
from xml.sax.saxutils import escape

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

import informe
from comidas import asociar_picos_a_comidas
from conclusiones import conclusiones

VERDE, VERDE_CL = colors.HexColor("#2E5A3C"), colors.HexColor("#DCE8D5")
AMBAR, AMBAR_CL = colors.HexColor("#C98B1B"), colors.HexColor("#F6E7C8")
ROJO, ROJO_CL = colors.HexColor("#B03A2E"), colors.HexColor("#F3D5D0")
GRIS, GRIS_CL, CREMA = colors.HexColor("#5B6A5F"), colors.HexColor("#EFEAD8"), colors.HexColor("#FBF8EF")
ANCHO = A4[0] - 36 * mm

ESTILO = {
    "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=15, textColor=VERDE, spaceBefore=10, spaceAfter=5),
    "p": ParagraphStyle("p", fontName="Helvetica", fontSize=9, leading=12, alignment=TA_LEFT),
    "pc": ParagraphStyle("pc", fontName="Helvetica", fontSize=8, leading=10),
    "peq": ParagraphStyle("peq", fontName="Helvetica", fontSize=7, leading=9, textColor=GRIS),
    "num": ParagraphStyle("num", fontName="Helvetica-Bold", fontSize=18, leading=20),
    "lab": ParagraphStyle("lab", fontName="Helvetica", fontSize=7.5, leading=9, textColor=GRIS),
}


def _c(x, d=1):
    return f"{x:.{d}f}".replace(".", ",")


def _f(ts):
    return pd.Timestamp(ts).strftime("%d/%m %H:%M")


def _png(fig, ancho_pt):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=170)
    plt.close(fig)
    buf.seek(0)
    w, h = fig.get_size_inches()
    return Image(buf, width=ancho_pt, height=ancho_pt * h / w)


# ---------------------------------------------------------------- graficos
def graf_curva(df, picos, comidas, umbral):
    fig, ax = plt.subplots(figsize=(11, 3.6))
    ax.axhspan(70, umbral, color="#DCE8D5", alpha=0.7, lw=0)
    ax.plot(df.time, df.gl, color="#2E5A3C", lw=1.1)
    ax.axhline(umbral, color="#B03A2E", lw=0.8, ls="--")
    ax.axhline(70, color="#C98B1B", lw=0.8, ls="--")
    for p in picos:
        ax.axvspan(p["inicio"], p["fin"], color="#B03A2E", alpha=0.2, lw=0)
        ax.annotate(f"{p['glucosa_pico']:.0f}", (p["hora_pico"], p["glucosa_pico"]), textcoords="offset points",
                    xytext=(0, 3), ha="center", fontsize=7, color="#B03A2E")
    top = max(df.gl.max() * 1.08, 200)
    ax.set_ylim(40, top)
    for r in comidas:
        malo = r["clasificacion"].startswith("ANOMALA")
        ax.axvline(r["hora"], color="#B03A2E" if malo else "#555555", lw=1, ls=":")
        ax.text(r["hora"], top, " " + str(r["plato"])[:18], rotation=90, va="top", fontsize=7,
                color="#B03A2E" if malo else "#555555")
    ax.set_ylabel("mg/dL", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate(rotation=0, ha="center")
    fig.tight_layout()
    return fig


def graf_agp(df, umbral):
    """Perfil diario: mediana y percentiles por franja de 30 min, apilando todos los días."""
    d = df.copy()
    d["bin"] = (d.time.dt.hour * 60 + d.time.dt.minute) // 30
    g = d.groupby("bin").gl
    q = g.quantile([0.1, 0.25, 0.5, 0.75, 0.9]).unstack()
    x = q.index.to_numpy() / 2.0
    fig, ax = plt.subplots(figsize=(11, 3.0))
    ax.axhspan(70, umbral, color="#DCE8D5", alpha=0.7, lw=0)
    ax.fill_between(x, q[0.1], q[0.9], color="#2E5A3C", alpha=0.15, lw=0, label="percentil 10-90")
    ax.fill_between(x, q[0.25], q[0.75], color="#2E5A3C", alpha=0.3, lw=0, label="percentil 25-75")
    ax.plot(x, q[0.5], color="#2E5A3C", lw=1.8, label="mediana")
    ax.axhline(umbral, color="#B03A2E", lw=0.8, ls="--")
    ax.set_xlim(0, 24)
    ax.set_xticks(range(0, 25, 3))
    ax.set_xticklabels([f"{h}:00" for h in range(0, 25, 3)], fontsize=7)
    ax.set_ylabel("mg/dL", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.legend(fontsize=7, frameon=False, ncol=3, loc="upper left")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    return fig


def graf_comidas(df, comidas, umbral):
    """Mini curvas de respuesta (-30 a +180 min) de cada comida evaluable."""
    ev = [r for r in comidas if r["clasificacion"] != "SIN_DATOS"][:12]
    if not ev:
        return None
    cols = 3
    filas = int(np.ceil(len(ev) / cols))
    fig, axs = plt.subplots(filas, cols, figsize=(11, 2.3 * filas), squeeze=False, sharey=True)
    for ax in axs.flat:
        ax.axis("off")
    for ax, r in zip(axs.flat, ev):
        ax.axis("on")
        w = df[(df.time >= r["hora"] - pd.Timedelta(minutes=30)) & (df.time <= r["hora"] + pd.Timedelta(minutes=180))]
        x = (w.time - r["hora"]).dt.total_seconds() / 60.0
        malo = r["clasificacion"].startswith("ANOMALA")
        col = "#B03A2E" if malo else "#2E5A3C"
        ax.axhspan(70, umbral, color="#DCE8D5", alpha=0.7, lw=0)
        ax.axvspan(0, 120, color="#999999", alpha=0.07, lw=0)
        ax.plot(x, w.gl, color=col, lw=1.4)
        ax.axhline(umbral, color="#B03A2E", lw=0.7, ls="--")
        ax.axvline(0, color="#555555", lw=0.8, ls=":")
        ax.set_title(f"{str(r['plato'])[:26]}  |  pico {r['pico_2h']:.0f}", fontsize=8, color=col, loc="left")
        ax.tick_params(labelsize=6.5)
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_xlabel("min desde el inicio de la comida", fontsize=6.5)
    axs[0, 0].set_ylabel("mg/dL", fontsize=7)
    fig.tight_layout()
    return fig


# ---------------------------------------------------------------- bloques
def _tile(valor, etiqueta, objetivo, cumple):
    fondo, col = (VERDE_CL, VERDE) if cumple else (AMBAR_CL, AMBAR)
    return [Paragraph(f'<font color="{col.hexval()}">{escape(valor)}</font>', ESTILO["num"]),
            Paragraph(escape(etiqueta), ESTILO["lab"]), Paragraph(escape(objetivo), ESTILO["peq"])], fondo


def _tiles(tir, picos):
    o = tir["cumple_objetivos"]
    ob = {"estandar": ("70 %", "25 %", "4 %"), "fragil": ("50 %", "50 %", "1 %")}[tir["objetivo_perfil"]]
    dias = max(tir["dias_datos"], 0.01)
    datos = [
        _tile(_c(tir["tir_70_180"]) + " %", "Tiempo en rango 70-180", f"objetivo >= {ob[0]}", o["tir_70_180"]),
        _tile(_c(tir["tar_180"]) + " %", "Tiempo por encima de 180", f"objetivo < {ob[1]}", o["tar_180"]),
        _tile(_c(tir["tbr_70"]) + " %", "Tiempo por debajo de 70", f"objetivo < {ob[2]}", o["tbr_70"]),
        _tile(_c(len(picos) / dias, 1), "Picos > 180 por día", f"{len(picos)} en {_c(dias, 1)} días", len(picos) / dias < 1),
    ]
    t = Table([[d[0] for d in datos]], colWidths=[ANCHO / 4] * 4)
    t.setStyle(TableStyle([("BACKGROUND", (i, 0), (i, 0), d[1]) for i, d in enumerate(datos)] +
                          [("BOX", (0, 0), (-1, -1), 0, colors.white), ("INNERGRID", (0, 0), (-1, -1), 3, colors.white),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 7),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _bloque_conclusiones(concl):
    col = {"ok": VERDE, "atencion": AMBAR, "alerta": ROJO, "info": GRIS}
    filas = [["", Paragraph(escape(c["texto"]), ESTILO["p"])] for c in concl]
    t = Table(filas, colWidths=[4 * mm, ANCHO - 4 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, i), (0, i), col[c["nivel"]]) for i, c in enumerate(concl)] +
                          [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (1, 0), (1, -1), 4),
                           ("BOTTOMPADDING", (1, 0), (1, -1), 4), ("LEFTPADDING", (1, 0), (1, -1), 8),
                           ("LINEBELOW", (0, 0), (-1, -2), 0.3, GRIS_CL)]))
    return t


def _tabla_comidas(comidas, alternativas):
    cab = ["Hora", "Plato", "Base", "Pico 2 h", "Subida", "Resultado"]
    filas, estilos = [cab], [("BACKGROUND", (0, 0), (-1, 0), VERDE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                             ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
                             ("ALIGN", (2, 0), (4, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                             ("LINEBELOW", (0, 0), (-1, -1), 0.3, GRIS_CL)]
    for i, r in enumerate(comidas, start=1):
        if r["clasificacion"] == "SIN_DATOS":
            filas.append([_f(r["hora"]), Paragraph(escape(str(r["plato"])), ESTILO["pc"]), "", "", "", "Sin datos suficientes"])
            estilos.append(("TEXTCOLOR", (0, i), (-1, i), GRIS))
            continue
        txt = {"NORMAL": "En objetivo", "ANOMALA": "Pico > 180", "ANOMALA_NIVEL2": "Pico > 250"}[r["clasificacion"]]
        filas.append([_f(r["hora"]), Paragraph(escape(str(r["plato"])), ESTILO["pc"]), _c(r["base"], 0),
                      _c(r["pico_2h"], 0), "+" + _c(r["delta"], 0), txt])
        fondo = {"NORMAL": VERDE_CL, "ANOMALA": AMBAR_CL, "ANOMALA_NIVEL2": ROJO_CL}[r["clasificacion"]]
        estilos.append(("BACKGROUND", (5, i), (5, i), fondo))
    t = Table(filas, colWidths=[22 * mm, ANCHO - 102 * mm, 14 * mm, 17 * mm, 17 * mm, 32 * mm], repeatRows=1)
    t.setStyle(TableStyle(estilos))
    return t


def _callout(r, alts, revision):
    """Caja por comida marcada: avisos y comida secundaria."""
    lineas = [f'<b>{escape(str(r["plato"]))}</b> - {_f(r["hora"])}: pico {r["pico_2h"]:.0f} mg/dL '
              f'(base {r["base"]:.0f}, +{r["delta"]:.0f}), pico a los {r["min_hasta_pico"]:.0f} min.']
    lineas += ["Nota: " + escape(n) + "." for n in r["notas"]]
    if alts:
        a = alts[0]
        lineas.append(f'<font color="{VERDE.hexval()}"><b>Comida secundaria propuesta: {escape(a["plato"])}</b></font> '
                      f'- {escape("; ".join(a["razones"]))}.')
        for b in alts[1:]:
            lineas.append(f'Otras opciones: {escape(b["plato"])} ({escape("; ".join(b["razones"]))}).')
    else:
        lineas.append("Sin alternativa justificable con los datos disponibles: valorar con el dietista.")
    if revision:
        lineas.append(f'<font color="{ROJO.hexval()}"><b>3 o más picos con este plato en 7 días: revisión por el dietista.</b></font>')
    t = Table([[Paragraph("<br/>".join(lineas), ESTILO["p"])]], colWidths=[ANCHO])
    fondo = ROJO_CL if r["clasificacion"] == "ANOMALA_NIVEL2" else AMBAR_CL
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), fondo), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                           ("LINEBEFORE", (0, 0), (0, -1), 3, ROJO if r["clasificacion"] == "ANOMALA_NIVEL2" else AMBAR)]))
    return t


def _tabla_picos(picos, comidas):
    asoc = asociar_picos_a_comidas(picos, comidas)
    filas = [["Hora del pico", "Pico", "Nivel", "Min > 180", "Área (mg/dL*h)", "Comida asociada"]]
    for p, a in zip(picos, asoc):
        filas.append([_f(p["hora_pico"]), _c(p["glucosa_pico"], 0), str(p["nivel"]), _c(p["minutos_sobre_umbral"], 0),
                      _c(p["area_sobre_umbral_mgdl_h"], 0), a or "sin comida registrada"])
    t = Table(filas, colWidths=[28 * mm, 16 * mm, 14 * mm, 20 * mm, 28 * mm, ANCHO - 106 * mm], repeatRows=1)
    est = [("BACKGROUND", (0, 0), (-1, 0), VERDE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
           ("ALIGN", (1, 0), (4, -1), "RIGHT"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, GRIS_CL)]
    for i, p in enumerate(picos, start=1):
        if p["nivel"] == 2:
            est.append(("BACKGROUND", (1, i), (2, i), ROJO_CL))
    t.setStyle(TableStyle(est))
    return t


def _tabla_hipos(hipos):
    filas = [["Hora del mínimo", "Mínimo", "Minutos < 70", "Gravedad"]]
    for h in hipos:
        filas.append([_f(h["hora_minimo"]), _c(h["glucosa_minima"], 0), _c(h["minutos_bajo_70"], 0),
                      "Grave (< 54)" if h["grave"] else "Nivel 1 (54-69)"])
    t = Table(filas, colWidths=[40 * mm, 25 * mm, 30 * mm, 40 * mm], repeatRows=1)
    est = [("BACKGROUND", (0, 0), (-1, 0), VERDE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
           ("ALIGN", (1, 0), (2, -1), "RIGHT"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, GRIS_CL)]
    for i, h in enumerate(hipos, start=1):
        est.append(("BACKGROUND", (3, i), (3, i), ROJO_CL if h["grave"] else AMBAR_CL))
    t.setStyle(TableStyle(est))
    return t


NOTA_METODO = (
    "<b>Cómo se ha calculado.</b> Pico = tramo por encima de 180 mg/dL durante al menos 15 min (termina al bajar de 170). "
    "Comida anómala = pico superior a 180 mg/dL en las 2 h posteriores al inicio de la comida (ADA, Standards of Care 2023: "
    "pico posprandial < 180 a 1-2 h). Objetivos de tiempo en rango: consenso internacional de Battelino et al., Diabetes Care 2019. "
    "Pendiente previa y glucosa media de 2 h: Majithia et al., J Diabetes Sci Technol 2017. La respuesta a una misma comida "
    "es individual (Hall et al., PLOS Biology 2018), por eso la comida secundaria se basa primero en lo observado en el propio paciente "
    "y después en hidratos, fibra e índice glucémico del catalogo NutriBox (valores propuestos, pendientes de validar con BEDCA).<br/><br/>"
    "<b>Aviso.</b> Herramienta de apoyo para el dietista-nutricionista. No es un producto sanitario ni sustituye al médico. "
    "Los umbrales y el catalogo son propuestas que debe validar un profesional.")


def _pie(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(GRIS)
    canvas.drawString(18 * mm, 10 * mm, "NutriBox - informe glucémico de apoyo al dietista. No sustituye al criterio médico.")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Página {doc.page}")
    canvas.restoreState()


def _cabecera(pid, df, nombre):
    def dibujar(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(VERDE)
        canvas.rect(0, A4[1] - 24 * mm, A4[0], 24 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 16)
        canvas.drawString(18 * mm, A4[1] - 12 * mm, "NutriBox  |  Informe glucémico")
        canvas.setFont("Helvetica", 9)
        canvas.drawString(18 * mm, A4[1] - 18.5 * mm,
                          f"Paciente: {nombre}   |   Datos: {df.time.min():%d/%m/%Y} - {df.time.max():%d/%m/%Y}   |   "
                          f"Generado: {datetime.now():%d/%m/%Y %H:%M}")
        canvas.restoreState()
        _pie(canvas, doc)
    return dibujar


# ---------------------------------------------------------------- API
def generar_pdf(ruta: Path, pid: str, df: pd.DataFrame, tir: Dict, picos: List[Dict], hipos: List[Dict],
                comidas: List[Dict], alternativas: Dict[int, List[Dict]], revision: Dict[str, bool],
                umbral: float = 180.0, nombre: str = "") -> Path:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(ruta), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=30 * mm,
                            bottomMargin=17 * mm, title=f"NutriBox - informe glucémico {pid}", author="NutriBox")
    H, P = ESTILO["h1"], ESTILO["p"]
    s = []
    s += [Paragraph("Conclusiones", H),
          _bloque_conclusiones(conclusiones(tir, picos, hipos, comidas, alternativas, revision)),
          Spacer(1, 8), _tiles(tir, picos), Spacer(1, 4),
          Paragraph("Curva de glucosa, picos y comidas", H), _png(graf_curva(df, picos, comidas, umbral), ANCHO),
          Paragraph("Zona verde = 70-180 mg/dL. Franjas rojas = picos detectados. Líneas punteadas = comidas "
                    "(rojas si la comida fue anómala).", ESTILO["peq"])]
    if df.time.dt.date.nunique() >= 3:
        s += [Paragraph("Perfil diario (todos los días superpuestos)", H), _png(graf_agp(df, umbral), ANCHO),
              Paragraph("Permite ver a qué horas del dia se concentran las subidas.", ESTILO["peq"])]
    if comidas:
        s += [PageBreak(), Paragraph("Respuesta a cada comida", H), _tabla_comidas(comidas, alternativas), Spacer(1, 8)]
        marcadas = [(i, r) for i, r in enumerate(comidas) if r["clasificacion"].startswith("ANOMALA")]
        if marcadas:
            s.append(Paragraph("Comidas marcadas y comida secundaria propuesta", H))
            for i, r in marcadas:
                s += [KeepTogether([_callout(r, alternativas.get(i), revision.get(r["plato"]))]), Spacer(1, 5)]
        fig = graf_comidas(df, comidas, umbral)
        if fig:
            s += [Paragraph("Curvas de respuesta por comida", H), _png(fig, ANCHO),
                  Paragraph("Ventana de -30 a +180 min. Zona gris = 2 h evaluadas según la ADA. Rojo = comida anómala.",
                            ESTILO["peq"])]
    s += [PageBreak() if comidas else Spacer(1, 6), Paragraph(f"Picos detectados ({len(picos)})", H)]
    s += [_tabla_picos(picos, comidas)] if picos else [Paragraph("Ninguno por encima de 180 mg/dL.", P)]
    if hipos:
        s += [Paragraph(f"Glucosa baja ({len(hipos)} episodios)", H), _tabla_hipos(hipos),
              Paragraph("Derivar al médico responsable del tratamiento; la dieta por sí sola no se ajusta por hipoglucemias.",
                        ESTILO["peq"])]
    s += [Spacer(1, 14), Paragraph(NOTA_METODO, ESTILO["peq"])]
    dib = _cabecera(pid, df, nombre or pid)
    doc.build(s, onFirstPage=dib, onLaterPages=_pie)
    return ruta


def generar_txt(ruta: Path, pid: str, tir, picos, hipos, comidas, alternativas, revision) -> Path:
    """Version de texto plano (para subir tal cual o pegar en la ficha del paciente)."""
    cuerpo = [informe.AVISO, "", "CONCLUSIONES"]
    rot = {"ok": "[OK]", "atencion": "[ATENCION]", "alerta": "[ALERTA]", "info": "[INFO]"}
    cuerpo += [f"  {rot[c['nivel']]} {c['texto']}" for c in conclusiones(tir, picos, hipos, comidas, alternativas, revision)]
    cuerpo += ["", informe.texto_paciente(pid, tir, picos, hipos, comidas, alternativas, revision)]
    Path(ruta).write_text("\n".join(cuerpo), encoding="utf-8")
    return Path(ruta)
