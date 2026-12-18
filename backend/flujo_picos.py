"""
NutriBox - Flujo "archivo del sensor -> picos -> pregunta por WhatsApp -> decision".

El archivo CGM solo trae horas y glucosa (no trae comidas), asi que:
  1. La web sube el archivo (POST /api/cgm/archivo).
  2. Se detectan los picos (modulo analisis/) y se pregunta al paciente por WhatsApp que comio,
     de uno en uno, con la lista de platos de la caja NutriBox (1..N), "otra" y "no comi nada".
  3. La respuesta llega por el webhook de Meta (o por POST .../respuesta en modo demo).
  4. Con el plato elegido se mide la respuesta glucemica, se decide la accion y se contesta al paciente:
        pico > 180 tras el plato  -> propone comida secundaria (recomendador)
        >= 3 picos / 7 dias       -> revision por el dietista
        pico sin comida           -> derivar al medico
        plato fuera de catalogo   -> revision por el dietista
  5. GET .../informe.pdf devuelve el informe visual para el nutricionista.

Estado en memoria (MVP, igual que el resto del backend). Variables de entorno:
    WHATSAPP_VERIFY_TOKEN  token de verificacion del webhook (Meta)
    WHATSAPP_APP_SECRET    (opcional) valida la firma X-Hub-Signature-256 de los avisos de Meta
    CONSULTAS_MAX (6)      maximo de picos por los que se pregunta en cada archivo
    CONSULTAS_MAX_DIAS (3) solo se pregunta por picos de los ultimos N dias del archivo
    NOTIFICAR_URL / NOTIFICAR_CLAVE  pasarela (servidor/) a la que avisar de cada decision; paciente_id debe usar exactamente el
                           formato persona-0 a persona-4. Sin NOTIFICAR_URL no se avisa a nadie.
    ANALISIS_DIR           carpeta del modulo analisis/ (por defecto ../analisis o ./analisis)
    INFORMES_DIR           donde se guardan los PDF (por defecto backend/informes)
"""
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

log = logging.getLogger("nutribox.flujo")

# --------------------------------------------------------------------------- #
# Carga del modulo de analisis (modulos planos: se anade su carpeta al path)
# --------------------------------------------------------------------------- #
AQUI = Path(__file__).resolve().parent
_CANDIDATAS = [os.getenv("ANALISIS_DIR", ""), str(AQUI / "analisis"), str(AQUI.parent / "analisis")]
ANALISIS_DIR = next((Path(p) for p in _CANDIDATAS if p and (Path(p) / "picos.py").exists()), None)
ERROR_ANALISIS = None
try:
    if ANALISIS_DIR is None:
        raise ImportError("no encuentro la carpeta analisis/ (define ANALISIS_DIR)")
    sys.path.insert(0, str(ANALISIS_DIR))
    import numpy as np
    import pandas as pd
    import comidas as mod_comidas
    import lectores
    import picos as mod_picos
    import recomendador
    from criterios import Criterios
except ImportError as e:  # el backend sigue arrancando; los endpoints devuelven 503
    ERROR_ANALISIS = str(e)

MAX_BYTES = 10 * 1024 * 1024
CONSULTAS_MAX = int(os.getenv("CONSULTAS_MAX", "6"))
CONSULTAS_MAX_DIAS = int(os.getenv("CONSULTAS_MAX_DIAS", "3"))
INFORMES_DIR = Path(os.getenv("INFORMES_DIR", str(AQUI / "informes")))
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")

_lock = threading.RLock()
_casos: Dict[str, dict] = {}          # paciente_id -> caso
_tel_a_paciente: Dict[str, str] = {}  # +34600... -> paciente_id


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def _norm(texto: str) -> str:
    """Minusculas y sin acentos, para comparar respuestas del paciente."""
    s = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn").strip()


def _ser(o):
    """Convierte Timestamps/numpy/NaN a tipos JSON."""
    if isinstance(o, dict):
        return {str(k): _ser(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_ser(v) for v in o]
    if isinstance(o, pd.Timestamp):
        return o.isoformat(timespec="minutes")
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float) and o != o:
        return None
    return o


def _requerir_analisis() -> None:
    if ERROR_ANALISIS:
        raise HTTPException(503, f"Modulo de analisis no disponible: {ERROR_ANALISIS}")


_STOP = {"de", "con", "y", "a", "la", "el", "en", "al", "del", "las", "los", "un", "una"}


def _tokens(texto: str) -> set:
    return {t for t in re.findall(r"[a-z0-9]+", _norm(texto)) if t not in _STOP and len(t) > 1}


# --------------------------------------------------------------------------- #
# Interpretacion de la respuesta del paciente
# --------------------------------------------------------------------------- #
def interpretar(texto: str, opciones: List[dict]) -> Optional[dict]:
    """
    Devuelve {tipo: PLATO|OTRA|NADA, plato?, texto?, hora?: (h, m)} o None si no se entiende.
    Acepta: "3", "3 a las 14:30", "lentejas", "otra: pizza", "no comi nada".
    """
    t = _norm(texto)
    hora = None
    m = re.search(r"\b([01]?\d|2[0-3])[:.h]([0-5]\d)\b", t)
    if m:
        hora = (int(m.group(1)), int(m.group(2)))
        t = (t[:m.start()] + " " + t[m.end():]).strip()

    n = len(opciones)
    num = re.match(r"^\s*(\d{1,2})\b", t)
    if num:
        k = int(num.group(1))
        resto = t[num.end():].strip(" :.-,")
        if 1 <= k <= n:
            return {"tipo": "PLATO", "plato": opciones[k - 1], "hora": hora}
        if k == n + 1:
            return {"tipo": "OTRA", "texto": re.sub(r"^(a las|sobre las)\s*", "", resto)[:120] or "sin detallar", "hora": hora}
        if k == n + 2:
            return {"tipo": "NADA", "hora": hora}
        return None

    if re.search(r"\b(no comi|nada|ayuno|sin comer|no he comido)\b", t):
        return {"tipo": "NADA", "hora": hora}

    mejor, puntos, empate = None, 0.0, False
    tt = _tokens(t)
    for o in opciones:
        tn = _tokens(o["nombre"])
        if not tn:
            continue
        p = len(tt & tn) / len(tn)
        if p > puntos:
            mejor, puntos, empate = o, p, False
        elif p == puntos and p > 0:
            empate = True
    if mejor and puntos >= 0.5 and not empate:
        return {"tipo": "PLATO", "plato": mejor, "hora": hora}

    if t.startswith("otra") or t.startswith("otro"):
        return {"tipo": "OTRA", "texto": t[4:].strip(" :.-,")[:120] or "sin detallar", "hora": hora}
    return None


# --------------------------------------------------------------------------- #
# Construccion del caso a partir del archivo
# --------------------------------------------------------------------------- #
def _estimar_inicio_comida(df, hora_pico, piso=None):
    """
    Inicio de la subida: minimo de glucosa en las 3 h previas al pico (si no, pico - 60 min).
    `piso` = fin del pico anterior: la comida no puede empezar antes (evita mezclar dos picos seguidos).
    """
    desde = hora_pico - pd.Timedelta(minutes=180)
    if piso is not None and piso > desde:
        desde = piso
    ventana = df[(df.time >= desde) & (df.time <= hora_pico)]
    por_defecto = max(hora_pico - pd.Timedelta(minutes=60), desde)
    if ventana.empty:
        return por_defecto
    t0 = ventana.time.loc[ventana.gl.idxmin()]
    if (hora_pico - t0) < pd.Timedelta(minutes=10):
        return por_defecto
    return t0


def _opciones_para(hora, catalogo: List[dict]) -> List[dict]:
    momento = mod_comidas.momento_del_dia(hora)
    return [p for p in catalogo if p["momento"] == momento]


def crear_caso(paciente_id: str, telefono: str, df, nombre_archivo: str, maximo: Optional[int] = None) -> dict:
    maximo = maximo or CONSULTAS_MAX
    c = Criterios()
    catalogo = recomendador.cargar_catalogo(ANALISIS_DIR / "catalogo_comidas.json")
    picos = mod_picos.detectar_picos(df, c)
    hipos = mod_picos.detectar_hipos(df, c)
    tir = mod_picos.metricas_tir(df, c, "estandar")

    fin = df.time.max()
    recientes = [p for p in picos if p["hora_pico"] >= fin - pd.Timedelta(days=CONSULTAS_MAX_DIAS)]
    elegidos = sorted(recientes, key=lambda p: p["hora_pico"], reverse=True)[:maximo]
    ids_elegidos = {id(p) for p in elegidos}

    consultas = []
    for i, p in enumerate(picos, 1):
        est = _estimar_inicio_comida(df, p["hora_pico"], picos[i - 2]["fin"] if i > 1 else None)
        preguntar = id(p) in ids_elegidos
        consultas.append({
            "id": f"P{i}", "pico": p, "hora_comida": est, "hora_comida_estimada": True,
            "opciones": _opciones_para(est, catalogo),
            "estado": "PENDIENTE" if preguntar else "SIN_PREGUNTAR",
            "motivo": None if preguntar else ("pico antiguo (mas de %d dias antes del final del archivo)" % CONSULTAS_MAX_DIAS
                                              if p["hora_pico"] < fin - pd.Timedelta(days=CONSULTAS_MAX_DIAS)
                                              else "limite de %d consultas por archivo" % maximo),
            "respuesta": None, "decision": None,
        })
    consultas.sort(key=lambda q: q["pico"]["hora_pico"])
    return {"paciente_id": paciente_id, "telefono": telefono, "archivo": nombre_archivo, "creado": int(time.time()),
            "df": df, "picos": picos, "hipos": hipos, "tir": tir, "consultas": consultas,
            "esperando": None, "reintentos": 0, "c": c, "catalogo": catalogo, "chat": []}


# --------------------------------------------------------------------------- #
# Analisis de las comidas ya identificadas + decision
# --------------------------------------------------------------------------- #
def _analizar_respondidas(caso: dict):
    """Recalcula con todas las respuestas: devuelve (comidas, alternativas, revision, id_consulta -> indice)."""
    c, df, catalogo = caso["c"], caso["df"], caso["catalogo"]
    cons = [q for q in caso["consultas"] if q["respuesta"] and q["respuesta"]["tipo"] in ("PLATO", "OTRA")]
    horas = [q["hora_comida"] for q in cons]
    res, idx = [], {}
    for q in cons:
        r = mod_comidas.analizar_comida(df, q["hora_comida"], [h for h in horas if h != q["hora_comida"]], c)
        if q["respuesta"]["tipo"] == "PLATO":
            r["plato"], r["carbs_g"] = q["respuesta"]["plato"]["nombre"], q["respuesta"]["plato"].get("carbs_g")
        else:
            r["plato"], r["carbs_g"] = q["respuesta"]["texto"], None
        idx[q["id"]] = len(res)
        res.append(r)
    hist = recomendador.historial_personal(res)
    alternativas, revision = {}, {}
    for i, r in enumerate(res):
        if r["clasificacion"].startswith("ANOMALA"):
            alt = recomendador.proponer_alternativas(r, catalogo, hist, c)
            if alt:
                alternativas[i] = alt
            revision[r["plato"]] = recomendador.requiere_revision(res, r["plato"], c)
    return res, alternativas, revision, idx


def _decidir(caso: dict, q: dict) -> None:
    """Rellena q['decision'] = {accion, mensaje, ...} segun la respuesta del paciente."""
    tipo, pico = q["respuesta"]["tipo"], q["pico"]["glucosa_pico"]
    if tipo == "NO_ENTENDIDO":
        q["decision"] = {"accion": "REVISAR_DIETISTA", "resumen": "El paciente no concreto la comida: contactar con el.",
                         "mensaje": "No he podido entender tu respuesta. Tu nutricionista te contactará para anotar qué comiste."}
        return
    if tipo == "NADA":
        q["decision"] = {"accion": "DERIVAR_MEDICO", "resumen": "Pico sin comida previa: valorar medicacion, estres, actividad o fenomeno del alba.",
                         "mensaje": "Gracias, anotado: pico de %.0f mg/dL sin comida previa. Si te ocurre a menudo "
                                    "coméntalo con tu médico; la dieta por sí sola no lo explica." % pico}
        return
    res, alts, rev, idx = _analizar_respondidas(caso)
    i = idx[q["id"]]
    r = res[i]
    plato = r["plato"]
    d: dict = {"plato": plato, "clasificacion": r["clasificacion"], "pico_2h": r.get("pico_2h"), "revision_dietista": False}

    if tipo == "OTRA":
        d.update(accion="REVISAR_DIETISTA", resumen="Plato fuera del catalogo NutriBox: el dietista debe valorarlo.",
                 mensaje="Gracias, anotado «%s» (pico de %.0f mg/dL). Tu nutricionista valorará ese plato y te dirá si "
                         "conviene cambiarlo." % (plato, pico), revision_dietista=True)
        return _guardar(q, d)

    if r["clasificacion"] == "SIN_DATOS":
        d.update(accion="DATOS_INSUFICIENTES", resumen=r.get("motivo", "Datos insuficientes."),
                 mensaje="Gracias. No hay suficientes lecturas del sensor tras esa comida para valorarla.")
    elif r["clasificacion"] == "NORMAL":
        d.update(accion="SIN_CAMBIO", resumen="En las 2 h tras el plato la glucosa no superó 180; el pico pudo deberse a otra causa.",
                 mensaje="Gracias, anotado. Tras «%s» tu glucosa no pasó de 180 en las 2 horas siguientes (máx. %.0f), "
                         "así que el plato no parece el causante. Se lo indicamos a tu nutricionista." % (plato, r["pico_2h"]))
    else:
        alt = alts.get(i) or []
        d["alternativa"] = alt[0] if alt else None
        d["alternativas"] = alt
        d["revision_dietista"] = bool(rev.get(plato)) or not alt
        partes = ["Gracias, anotado. Tras «%s» tu glucosa llegó a %.0f mg/dL (el objetivo es no pasar de 180)." % (plato, r["pico_2h"])]
        if r.get("base", 0) > caso["c"].umbral_pico:
            partes.append("Ya estabas por encima de 180 antes de comer, así que no todo se debe al plato.")
        if alt:
            partes.append("Para la próxima vez te proponemos «%s»: %s." % (alt[0]["plato"], alt[0]["razones"][0] if alt[0]["razones"] else "mejor respuesta esperada"))
        else:
            partes.append("Tu nutricionista te propondrá una alternativa.")
        if rev.get(plato):
            partes.append("Es un plato que ya te ha subido la glucosa varias veces esta semana: tu nutricionista lo revisará.")
        if r["clasificacion"] == "ANOMALA_NIVEL2":
            partes.append("Si tienes sed intensa o malestar, contacta con tu médico.")
        d.update(accion="CAMBIAR_PLATO" if alt else "REVISAR_DIETISTA",
                 resumen="Pico de %.0f mg/dL tras «%s»%s." % (r["pico_2h"], plato, "; propuesta: " + alt[0]["plato"] if alt else "; sin alternativa fiable"),
                 mensaje=" ".join(partes))
    _guardar(q, d)


def _guardar(q: dict, d: dict) -> None:
    q["decision"] = d


# --------------------------------------------------------------------------- #
# Aviso a la pasarela: la decision aparece en el chat y en los avisos de la app de coordinacion
# --------------------------------------------------------------------------- #
NOTIFICAR_URL = os.getenv("NOTIFICAR_URL", "")
NOTIFICAR_CLAVE = os.getenv("NOTIFICAR_CLAVE", "")


def _persona_de(paciente_id: str) -> Optional[int]:
    """Solo admite los cinco identificadores explícitos de la demo."""
    m = re.fullmatch(r"persona-([0-4])", paciente_id) if isinstance(paciente_id, str) else None
    return int(m.group(1)) if m else None


def _notificar(caso: dict, q: dict) -> None:
    """POST a la pasarela en un hilo aparte: un fallo de red nunca debe romper la respuesta al paciente."""
    persona = _persona_de(caso["paciente_id"])
    if not NOTIFICAR_URL or not NOTIFICAR_CLAVE or persona is None or not q.get("decision"):
        return
    d = q["decision"]
    texto = "Pico de %.0f mg/dL: %s" % (q["pico"]["glucosa_pico"], d.get("resumen") or d.get("accion", ""))
    cuerpo = json.dumps({"persona": persona, "texto": texto[:300], "aviso": "Pico de glucosa"}).encode("utf-8")

    def enviar() -> None:
        try:
            peticion = urllib.request.Request(NOTIFICAR_URL.rstrip("/") + "/interno/evento", data=cuerpo, method="POST",
                                              headers={"Content-Type": "application/json", "X-Interno": NOTIFICAR_CLAVE})
            urllib.request.urlopen(peticion, timeout=3).close()
        except Exception as e:  # noqa: BLE001 - solo se registra
            log.warning("No se pudo avisar a la pasarela: %s", e)

    threading.Thread(target=enviar, daemon=True).start()


# --------------------------------------------------------------------------- #
# Envio de mensajes (usa el cliente WhatsApp de app.py)
# --------------------------------------------------------------------------- #
def crear_router(whatsapp, telefono_de: Callable[[str], str], registrar_salida: Callable[[dict], None],
                 enmascarar: Callable[[str], str], normalizar: Callable[[str], str]) -> APIRouter:
    router = APIRouter(tags=["cgm"])

    def _enviar(caso: dict, texto: str, evento: str, libre: bool, estado_forzado: Optional[str] = None,
                valor: float = 0.0) -> None:
        """libre=True -> texto libre (ventana de 24 h abierta por la respuesta del paciente)."""
        tel = caso["telefono"]
        registro = {"timestamp": int(time.time()), "paciente_id": caso["paciente_id"], "nombre": "",
                    "destino": enmascarar(tel) if tel else "", "evento": evento, "glucosa_mg_dl": valor,
                    "modo": whatsapp.modo, "mensaje": texto}
        if estado_forzado:                                # mensaje entrante (no se envia nada)
            registro.update(estado=estado_forzado, detalle="Respuesta del paciente")
        elif not tel:
            registro.update(estado="sin_telefono", detalle="Paciente sin telefono")
        else:
            cliente = copy.copy(whatsapp)
            if libre:
                cliente.plantilla = ""
            estado, detalle = cliente.enviar(tel, texto)
            registro.update(estado=estado, detalle=detalle)
            log.info("[%s] %s -> %s (%s)", evento, caso["paciente_id"], registro["destino"], estado)
        registrar_salida(registro)
        with _lock:   # conversacion completa para la demo del chat (independiente del tope de salidas)
            caso["chat"].append({"ts": registro["timestamp"], "dir": "in" if estado_forzado else "out",
                                 "evento": evento, "texto": texto, "estado": registro.get("estado")})

    def _texto_pregunta(q: dict) -> str:
        p = q["pico"]
        lineas = ["NutriBox: el %s tu sensor marcó un pico de %.0f mg/dL." % (p["hora_pico"].strftime("%d/%m a las %H:%M"), p["glucosa_pico"]),
                  "¿Qué comiste antes (hacia las %s)? Responde con el número:" % q["hora_comida"].strftime("%H:%M")]
        for k, o in enumerate(q["opciones"], 1):
            lineas.append("%d) %s" % (k, o["nombre"]))
        n = len(q["opciones"])
        lineas += ["%d) Otra comida (escríbela)" % (n + 1), "%d) No comí nada" % (n + 2),
                   "Si la hora es distinta, añádela: «%d a las 14:30»." % min(1, n + 1)]
        return "\n".join(lineas)

    def preguntar_siguiente(pid: str) -> None:
        with _lock:
            caso = _casos.get(pid)
            if not caso:
                return
            q = next((x for x in caso["consultas"] if x["estado"] == "PENDIENTE"), None)
            if q is None:
                caso["esperando"] = None
                hubo = any(x["estado"] == "RESPONDIDA" for x in caso["consultas"])
                texto, valor, evento, libre = ("Gracias, ya no tengo más preguntas. Tu nutricionista recibirá el informe.", 0.0, "CONSULTA_FIN", True) if hubo else (None, 0, "", True)
            else:
                q["estado"], caso["esperando"], caso["reintentos"] = "PREGUNTADA", q["id"], 0
                texto, valor, evento = _texto_pregunta(q), q["pico"]["glucosa_pico"], "CONSULTA_PICO"
                libre = any(x["estado"] == "RESPONDIDA" for x in caso["consultas"])  # ya hay ventana abierta
        if texto:
            _enviar(caso, texto, evento, libre, valor=valor)

    def procesar_respuesta(pid: str, texto: str) -> dict:
        with _lock:
            caso = _casos.get(pid)
            if not caso:
                raise HTTPException(404, "Paciente sin archivo analizado")
            qid = caso["esperando"]
            q = next((x for x in caso["consultas"] if x["id"] == qid), None)
        if q is None:
            return {"estado": "sin_pregunta_pendiente"}
        _enviar(caso, texto, "RESPUESTA_PACIENTE", True, estado_forzado="recibido", valor=q["pico"]["glucosa_pico"])

        with _lock:
            interp = interpretar(texto, q["opciones"])
            if interp is None:
                caso["reintentos"] += 1
                if caso["reintentos"] <= 1:
                    n = len(q["opciones"])
                    aviso = "No te he entendido. Responde solo con el número de la lista (1 a %d)." % (n + 2)
                    interp = False
                else:
                    interp = {"tipo": "NO_ENTENDIDO", "hora": None}
            if interp:
                if interp.get("hora"):
                    h, m = interp["hora"]
                    t = q["pico"]["hora_pico"].replace(hour=h, minute=m, second=0)
                    if t > q["pico"]["hora_pico"]:
                        t -= pd.Timedelta(days=1)
                    if pd.Timedelta(0) < q["pico"]["hora_pico"] - t <= pd.Timedelta(hours=6):
                        q["hora_comida"], q["hora_comida_estimada"] = t, False
                interp["texto_original"] = texto.strip()[:200]
                q["respuesta"], q["estado"] = interp, "RESPONDIDA"
                _decidir(caso, q)
                mensaje = q["decision"]["mensaje"]
                caso["esperando"] = None
        if interp is False:
            _enviar(caso, aviso, "CONSULTA_REINTENTO", True)
            return {"estado": "no_entendido"}
        _enviar(caso, mensaje, "DECISION_COMIDA", True, valor=q["pico"]["glucosa_pico"])
        _notificar(caso, q)
        preguntar_siguiente(pid)
        return {"estado": "respondida", "consulta": q["id"], "decision": _ser(q["decision"])}

    # ----------------------------------------------------------------------- #
    def _iniciar(paciente_id: str, df, nombre: str, telefono: str, tareas: BackgroundTasks, maximo: Optional[int]) -> dict:
        """Crea el caso, lo registra y encola la primera pregunta por WhatsApp."""
        tel = normalizar(telefono) if (telefono or "").strip() else telefono_de(paciente_id)
        caso = crear_caso(paciente_id, tel, df, nombre, maximo)
        with _lock:
            _casos[paciente_id] = caso
            if tel:
                _tel_a_paciente[tel] = paciente_id
        tareas.add_task(preguntar_siguiente, paciente_id)
        return {"ok": True, "paciente_id": paciente_id, "lecturas": len(df), "picos": len(caso["picos"]),
                "consultas": sum(q["estado"] == "PENDIENTE" for q in caso["consultas"]),
                "modo_whatsapp": whatsapp.modo, "telefono": enmascarar(tel) if tel else ""}

    class DatosDemo(BaseModel):
        paciente_id: str = Field(default="demo", pattern=r"^[A-Za-z0-9_\-]{1,64}$")
        telefono: str = Field(default="", max_length=30)
        consultas: int = Field(default=3, ge=1, le=10)

    @router.post("/api/cgm/demo")
    def archivo_demo(datos: DatosDemo, tareas: BackgroundTasks) -> dict:
        """Analiza el archivo de ejemplo incluido (paciente real del estudio de Hall 2018) para la demo."""
        _requerir_analisis()
        ruta = ANALISIS_DIR / "datos_ejemplo" / "hall_glucosa.csv"
        glu = lectores.leer_glucosa(ruta)
        df = glu[glu.id == "2133-018"][["time", "gl"]].reset_index(drop=True)
        return _iniciar(datos.paciente_id, df, "hall_glucosa.csv (ejemplo)", datos.telefono, tareas, datos.consultas)

    @router.post("/api/cgm/archivo")
    async def subir_archivo(tareas: BackgroundTasks, archivo: UploadFile = File(...), paciente_id: str = Form(...),
                            telefono: str = Form(default=""), mes_primero: bool = Form(default=False)) -> dict:
        _requerir_analisis()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", paciente_id):
            raise HTTPException(422, "paciente_id invalido")
        datos = await archivo.read(MAX_BYTES + 1)
        if len(datos) > MAX_BYTES:
            raise HTTPException(413, "Archivo demasiado grande (max. 10 MB)")
        suf = ".csv" if not (archivo.filename or "").lower().endswith(".txt") else ".txt"
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / ("sensor" + suf)
            ruta.write_bytes(datos)
            try:
                glu = lectores.leer_glucosa(ruta, dayfirst=not mes_primero)
            except (ValueError, OSError) as e:
                raise HTTPException(422, f"No se pudo leer el archivo: {e}")
        ids = list(glu.id.unique())
        if len(ids) > 1:
            if paciente_id not in ids:
                raise HTTPException(422, f"El archivo trae varios pacientes {ids[:10]}; usa uno de esos ids")
            glu = glu[glu.id == paciente_id]
        df = glu[["time", "gl"]].reset_index(drop=True)
        if len(df) < 12:
            raise HTTPException(422, "Muy pocas lecturas para analizar")

        return _iniciar(paciente_id, df, archivo.filename or "archivo.csv", telefono, tareas, None)

    def _vista(caso: dict) -> dict:
        df = caso["df"]
        return _ser({
            "paciente_id": caso["paciente_id"], "archivo": caso["archivo"], "modo_whatsapp": whatsapp.modo,
            "resumen": {"lecturas": len(df), "desde": df.time.min(), "hasta": df.time.max(),
                        "tir_70_180": caso["tir"]["tir_70_180"], "tar_180": caso["tir"]["tar_180"],
                        "picos": len(caso["picos"]), "hipoglucemias": len(caso["hipos"])},
            "esperando": caso["esperando"], "chat": caso["chat"],
            "consultas": [{"id": q["id"], "estado": q["estado"], "motivo": q["motivo"],
                           "hora_pico": q["pico"]["hora_pico"], "glucosa_pico": q["pico"]["glucosa_pico"],
                           "nivel": q["pico"]["nivel"], "hora_comida": q["hora_comida"],
                           "opciones": [{"n": k, "nombre": o["nombre"], "carbs_g": o.get("carbs_g")} for k, o in enumerate(q["opciones"], 1)],
                           "respuesta": None if not q["respuesta"] else {k: (v["nombre"] if k == "plato" else v) for k, v in q["respuesta"].items() if k != "hora"},
                           "decision": q["decision"]} for q in caso["consultas"]],
        })

    @router.get("/api/cgm/{paciente_id}")
    def estado_caso(paciente_id: str) -> dict:
        _requerir_analisis()
        with _lock:
            caso = _casos.get(paciente_id)
            if not caso:
                raise HTTPException(404, "Paciente sin archivo analizado")
            return _vista(caso)

    class RespuestaSimulada(BaseModel):
        texto: str = Field(min_length=1, max_length=500)

    @router.post("/api/cgm/{paciente_id}/respuesta")
    def responder_simulado(paciente_id: str, datos: RespuestaSimulada) -> dict:
        """Equivale a que el paciente conteste por WhatsApp (modo demo sin Meta)."""
        _requerir_analisis()
        return procesar_respuesta(paciente_id, datos.texto)

    def _generar_informe(pid: str, formato: str) -> Path:
        _requerir_analisis()
        with _lock:
            caso = _casos.get(pid)
            if not caso:
                raise HTTPException(404, "Paciente sin archivo analizado")
            res, alts, rev, _ = _analizar_respondidas(caso)
            df, picos, hipos, tir, c = caso["df"], caso["picos"], caso["hipos"], caso["tir"], caso["c"]
        INFORMES_DIR.mkdir(parents=True, exist_ok=True)
        base = INFORMES_DIR / f"NutriBox_informe_{pid}_{time.strftime('%Y%m%d_%H%M%S')}"
        try:
            import informe_pdf
        except ImportError as e:
            raise HTTPException(501, f"Falta reportlab/matplotlib para el informe: {e}")
        if formato == "pdf":
            return informe_pdf.generar_pdf(base.with_suffix(".pdf"), pid, df, tir, picos, hipos, res, alts, rev, c.umbral_pico)
        return informe_pdf.generar_txt(base.with_suffix(".txt"), pid, tir, picos, hipos, res, alts, rev)

    @router.get("/api/cgm/{paciente_id}/informe.pdf")
    def informe_pdf_(paciente_id: str):
        ruta = _generar_informe(paciente_id, "pdf")
        return FileResponse(ruta, media_type="application/pdf", filename=ruta.name)

    @router.get("/api/cgm/{paciente_id}/informe.txt")
    def informe_txt(paciente_id: str):
        ruta = _generar_informe(paciente_id, "txt")
        return FileResponse(ruta, media_type="text/plain; charset=utf-8", filename=ruta.name)

    # ----------------------------------------------------------------------- #
    # Webhook de Meta (WhatsApp Cloud API)
    # ----------------------------------------------------------------------- #
    @router.get("/api/whatsapp/webhook")
    def verificar_webhook(modo: str = Query(default="", alias="hub.mode"), token: str = Query(default="", alias="hub.verify_token"),
                          reto: str = Query(default="", alias="hub.challenge")):
        if modo == "subscribe" and VERIFY_TOKEN and hmac.compare_digest(token, VERIFY_TOKEN):
            return PlainTextResponse(reto)
        raise HTTPException(403, "Token de verificacion incorrecto o WHATSAPP_VERIFY_TOKEN sin definir")

    @router.post("/api/whatsapp/webhook")
    async def recibir_webhook(peticion: Request) -> dict:
        cuerpo = await peticion.body()
        if APP_SECRET:
            firma = peticion.headers.get("x-hub-signature-256", "")
            esperada = "sha256=" + hmac.new(APP_SECRET.encode(), cuerpo, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(firma, esperada):
                raise HTTPException(403, "Firma invalida")
        try:
            datos = await peticion.json()
        except ValueError:
            return {"ok": True}
        mensajes: List[Tuple[str, str]] = []
        for entrada in datos.get("entry", []):
            for cambio in entrada.get("changes", []):
                for m in (cambio.get("value") or {}).get("messages", []):
                    if m.get("type") == "text":
                        mensajes.append(("+" + str(m.get("from", "")), (m.get("text") or {}).get("body", "")))
        for tel, texto in mensajes:
            with _lock:
                pid = _tel_a_paciente.get(tel)
            if pid and texto:
                try:
                    procesar_respuesta(pid, texto)
                except HTTPException:
                    pass
            else:
                log.info("Mensaje de %s ignorado (sin consulta asociada)", enmascarar(tel))
        return {"ok": True}

    return router
