"""
NutriBox - Backend FastAPI (archivo autocontenido)

Endpoints:
    POST /api/pacientes/login        Asocia ID de paciente <-> nombre <-> telefono
    POST /api/telemetria/glucosa     Ingesta de lecturas del CGM + motor de reglas
    GET  /api/telemetria/historial   Ultimas 50 lecturas (?paciente_id=)
    GET  /api/alertas                Eventos clinicos recientes (?paciente_id=)
    GET  /api/whatsapp/salidas       Registro de mensajes WhatsApp emitidos (?paciente_id=)
    GET  /api/caja                   Estado de la caja semanal de 14 comidas
    GET  /api/salud                  Healthcheck
    GET  /dashboard/dashboard.html   Sirve el dashboard por HTTP (si existe la carpeta web)

WhatsApp: Meta Graph API (WhatsApp Cloud API). Sin credenciales -> DRY-RUN en terminal.

Variables de entorno (opcional, archivo backend/.env):
    WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_API_VERSION (v21.0),
    WHATSAPP_TEMPLATE_NAME, WHATSAPP_TEMPLATE_LANG (es),
    PACIENTE_WHATSAPP_TO (telefono de respaldo), ALERTA_COOLDOWN_SEG (600), PORT (3000)

Ejecucion:
    pip install -r requirements.txt
    python app.py
"""

import inspect
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Deque, Dict, Literal, Optional, Tuple

import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
    load_dotenv()  # carga backend/.env si existe
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("nutribox")

HISTORIAL_MAX = 50
ALERTAS_MAX = 50
SALIDAS_MAX = 50


# =========================================================================== #
# 1. MOTOR DE REGLAS CLINICAS (PT 1.3)
# =========================================================================== #
UMBRAL_HIPO = 70.0
UMBRAL_NORMAL_MAX = 140.0
UMBRAL_PICO = 180.0


@dataclass(frozen=True)
class Evaluacion:
    """Resultado inmutable de evaluar una lectura de glucemia."""
    evento: str
    condicion: str
    estado: str
    umbral_excedido: Optional[float]
    accion: str
    requiere_whatsapp: bool
    flag_ajuste_menu: bool
    mensaje_sugerido: str

    def a_evento(self, paciente_id: str, valor: float) -> dict:
        """Evento con el esquema acordado en la hoja de contexto (seccion 3)."""
        return {
            "evento": self.evento,
            "paciente_id": paciente_id,
            "valor_actual": valor,
            "umbral_excedido": self.umbral_excedido,
            "accion": self.accion,
            "mensaje_sugerido": self.mensaje_sugerido,
        }


def evaluar(glucosa_mg_dl: float) -> Evaluacion:
    """Clasifica una lectura en uno de los 4 rangos clinicos."""
    valor = float(glucosa_mg_dl)

    if valor < UMBRAL_HIPO:
        return Evaluacion(
            "HIPOGLUCEMIA", "Hipoglucemia", "Critico bajo", UMBRAL_HIPO,
            "ALERTA_PRIORITARIA_WHATSAPP", True, False,
            f"Glucosa baja ({valor:.0f} mg/dL). Toma carbohidratos de accion rapida.",
        )
    if valor <= UMBRAL_NORMAL_MAX:
        return Evaluacion(
            "NORMOGLUCEMIA", "Normoglucemia", "Optimo", None,
            "REGISTRO_SILENCIOSO", False, False,
            "Glucosa en rango objetivo.",
        )
    if valor <= UMBRAL_PICO:
        return Evaluacion(
            "HIPERGLUCEMIA_LEVE", "Hiperglucemia leve", "Precaucion", UMBRAL_NORMAL_MAX,
            "NOTIFICACION_WEB_APP", False, False,
            f"Glucosa algo elevada ({valor:.0f} mg/dL). Mantente hidratado y activo.",
        )
    return Evaluacion(
        "PICO_POSTPRANDIAL_ALTO", "Pico critico", "Alerta clinica", UMBRAL_PICO,
        "ALERTA_WHATSAPP_FLAG_MENU", True, True,
        f"Pico de glucosa ({valor:.0f} mg/dL). Un nutricionista revisara tu pauta semanal.",
    )


# =========================================================================== #
# 2. CLIENTE WHATSAPP (Meta Graph API) con fallback DRY-RUN
# =========================================================================== #
PLANTILLAS: Dict[str, str] = {
    "HIPOGLUCEMIA": (
        "NutriBox - ALERTA{saludo}: glucosa BAJA ({valor:.0f} mg/dL).\n"
        "Toma ahora 15 g de carbohidrato rapido (3 caramelos o medio vaso de zumo). "
        "Mide de nuevo en 15 min. Si no mejoras o te mareas, llama al 112."
    ),
    "PICO_POSTPRANDIAL_ALTO": (
        "NutriBox - AVISO{saludo}: glucosa ALTA ({valor:.0f} mg/dL).\n"
        "Bebe agua y da un paseo suave de 10-15 min. Evita mas carbohidratos ahora. "
        "Tu nutricionista revisara tu menu semanal. Si tienes sed intensa o malestar, "
        "contacta con tu medico."
    ),
}

REGEX_TELEFONO = re.compile(r"^\+[1-9]\d{7,14}$")
REGEX_ID_PACIENTE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def normalizar_telefono(texto: str) -> str:
    """Quita espacios/guiones/parentesis y convierte '00' inicial en '+'."""
    limpio = re.sub(r"[\s\-().]", "", texto or "")
    if limpio.startswith("00"):
        limpio = "+" + limpio[2:]
    return limpio


def enmascarar_telefono(telefono: str) -> str:
    """+34600123456 -> +34*****3456 (para logs y respuestas)."""
    if len(telefono) <= 7:
        return "***"
    return telefono[:3] + "*" * (len(telefono) - 7) + telefono[-4:]


def construir_mensaje(evento: str, valor: float, nombre: str) -> Optional[str]:
    plantilla = PLANTILLAS.get(evento)
    if plantilla is None:
        return None
    saludo = f" {nombre.split()[0]}" if nombre.strip() else ""
    return plantilla.format(valor=valor, saludo=saludo)


class ClienteWhatsApp:
    """Envio por WhatsApp Cloud API; DRY-RUN si faltan token o phone_number_id."""

    def __init__(self) -> None:
        self.token = os.getenv("WHATSAPP_TOKEN", "").strip()
        self.phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
        self.version = os.getenv("WHATSAPP_API_VERSION", "v21.0").strip()
        self.plantilla = os.getenv("WHATSAPP_TEMPLATE_NAME", "").strip()
        self.idioma = os.getenv("WHATSAPP_TEMPLATE_LANG", "es").strip()
        self.dry_run = not (self.token and self.phone_id)
        self.modo = "dry-run" if self.dry_run else "meta"

    def _payload(self, telefono: str, texto: str) -> dict:
        """Mensaje de texto libre, o plantilla aprobada con 1 variable si hay WHATSAPP_TEMPLATE_NAME.

        Nota: Meta solo permite texto libre dentro de las 24 h posteriores a un mensaje del
        usuario; fuera de esa ventana hay que usar una plantilla aprobada.
        """
        destino = telefono.lstrip("+")  # Meta exige solo digitos
        if self.plantilla:
            una_linea = " ".join(texto.split())  # las variables de plantilla no admiten saltos de linea
            return {
                "messaging_product": "whatsapp", "to": destino, "type": "template",
                "template": {
                    "name": self.plantilla, "language": {"code": self.idioma},
                    "components": [{"type": "body", "parameters": [{"type": "text", "text": una_linea}]}],
                },
            }
        return {
            "messaging_product": "whatsapp", "to": destino, "type": "text",
            "text": {"preview_url": False, "body": texto},
        }

    def enviar(self, telefono: str, texto: str) -> Tuple[str, str]:
        """Devuelve (estado, detalle): estado in {'enviado','simulado','error'}."""
        if self.dry_run:
            return "simulado", "Sin credenciales Meta: mensaje solo en terminal"

        url = f"https://graph.facebook.com/{self.version}/{self.phone_id}/messages"
        cabeceras = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        try:
            respuesta = requests.post(url, json=self._payload(telefono, texto), headers=cabeceras, timeout=10)
            cuerpo = respuesta.json() if respuesta.content else {}
            if respuesta.ok:
                mensajes = cuerpo.get("messages") or [{}]
                return "enviado", mensajes[0].get("id", "ok")
            detalle = (cuerpo.get("error") or {}).get("message", f"HTTP {respuesta.status_code}")
            return "error", detalle
        except (requests.RequestException, ValueError) as error:
            return "error", f"Fallo de red: {error}"


whatsapp = ClienteWhatsApp()
COOLDOWN_SEG = int(os.getenv("ALERTA_COOLDOWN_SEG", "600"))
TELEFONO_RESPALDO = normalizar_telefono(os.getenv("PACIENTE_WHATSAPP_TO", ""))


# =========================================================================== #
# 3. ESTADO EN MEMORIA (MVP; sustituible por SQLite/Redis sin tocar endpoints)
# =========================================================================== #
_lock = threading.Lock()
_historial: Dict[str, Deque[dict]] = {}
_alertas: Deque[dict] = deque(maxlen=ALERTAS_MAX)
_salidas: Deque[dict] = deque(maxlen=SALIDAS_MAX)
_pacientes: Dict[str, dict] = {}
_ultimo_evento: Dict[str, str] = {}
_ultimo_envio: Dict[Tuple[str, str], float] = {}
_ultimo_paciente: Optional[str] = None
_contador_salidas = 0


def _reservar_envio(paciente_id: str, evento: str) -> bool:
    """True si ha pasado el cooldown para (paciente, evento); marca el envio."""
    clave, ahora = (paciente_id, evento), time.time()
    with _lock:
        if ahora - _ultimo_envio.get(clave, 0.0) < COOLDOWN_SEG:
            return False
        _ultimo_envio[clave] = ahora
        return True


def _liberar_envio(paciente_id: str, evento: str) -> None:
    """Permite reintentar en la siguiente lectura (fallo o paciente sin telefono)."""
    with _lock:
        _ultimo_envio.pop((paciente_id, evento), None)


def _registrar_salida(registro: dict) -> None:
    global _contador_salidas
    with _lock:
        _contador_salidas += 1
        registro["id"] = _contador_salidas
        _salidas.appendleft(registro)


def enviar_alerta_whatsapp(paciente_id: str, evento: str, valor: float) -> None:
    """Tarea en segundo plano: resuelve destinatario, envia y registra la salida."""
    with _lock:
        paciente = dict(_pacientes.get(paciente_id) or {})
    nombre = paciente.get("nombre", "")
    telefono = paciente.get("telefono") or TELEFONO_RESPALDO
    mensaje = construir_mensaje(evento, valor, nombre)
    if mensaje is None:
        return

    registro = {
        "timestamp": int(time.time()), "paciente_id": paciente_id, "nombre": nombre,
        "destino": enmascarar_telefono(telefono) if telefono else "",
        "evento": evento, "glucosa_mg_dl": valor, "modo": whatsapp.modo, "mensaje": mensaje,
    }

    if not telefono:
        registro.update(estado="sin_telefono",
                        detalle="Paciente sin telefono: usa POST /api/pacientes/login")
        log.warning("Alerta %s para %s NO enviada: sin telefono asociado", evento, paciente_id)
    else:
        estado, detalle = whatsapp.enviar(telefono, mensaje)
        registro.update(estado=estado, detalle=detalle)
        if estado == "simulado":
            log.warning("[DRY-RUN WhatsApp] -> %s (%s)\n%s", paciente_id, registro["destino"], mensaje)
        elif estado == "enviado":
            log.info("WhatsApp enviado a %s (%s) id=%s", paciente_id, registro["destino"], detalle)
        else:
            _liberar_envio(paciente_id, evento)
            log.error("WhatsApp FALLIDO para %s: %s", paciente_id, detalle)

    _registrar_salida(registro)


# =========================================================================== #
# 4. APLICACION Y CORS
# =========================================================================== #
app = FastAPI(title="NutriBox API", version="2.0.0")

# allow_origins=["*"] acepta cualquier origen, incluido 'null' (HTML abierto con file://)
# y localhost/127.0.0.1 en cualquier puerto. No se usan cookies -> credentials desactivado.
_opciones_cors = dict(
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
    max_age=600,
)

# Chrome envia un preflight "Private Network Access" al llamar a localhost desde file://.
# Starlette recientes lo gestionan con allow_private_network=True (sin ello responden 400).
_cors_soporta_pna = "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters
if _cors_soporta_pna:
    app.add_middleware(CORSMiddleware, allow_private_network=True, **_opciones_cors)
else:
    app.add_middleware(CORSMiddleware, **_opciones_cors)

    @app.middleware("http")
    async def permitir_red_privada(request: Request, call_next):
        """Respaldo para Starlette antiguo: anade la cabecera PNA (capa exterior al CORS)."""
        respuesta = await call_next(request)
        if request.headers.get("access-control-request-private-network") == "true":
            respuesta.headers["Access-Control-Allow-Private-Network"] = "true"
        return respuesta


# =========================================================================== #
# 5. ESQUEMAS
# =========================================================================== #
class LecturaGlucosa(BaseModel):
    """Contrato de telemetria del sensor (hoja de contexto, seccion 3)."""
    paciente_id: str = Field(min_length=1, max_length=64)
    timestamp: int = Field(gt=0)
    glucosa_mg_dl: float = Field(ge=20, le=600)
    tendencia: Literal["SUBIENDO_RAPIDO", "SUBIENDO", "ESTABLE", "BAJANDO"] = "ESTABLE"
    bateria_sensor: int = Field(default=100, ge=0, le=100)


class LoginPaciente(BaseModel):
    """Campos como str para devolver mensajes de validacion claros al dashboard."""
    paciente_id: str = ""
    nombre: str = ""
    telefono: str = ""


# =========================================================================== #
# 6. ENDPOINTS
# =========================================================================== #
@app.post("/api/pacientes/login")
def login_paciente(datos: LoginPaciente) -> dict:
    """Asocia el telefono del paciente a su ID para las alertas WhatsApp."""
    paciente_id = datos.paciente_id.strip()
    nombre = datos.nombre.strip()
    telefono = normalizar_telefono(datos.telefono)

    if not REGEX_ID_PACIENTE.match(paciente_id):
        raise HTTPException(422, "ID de paciente invalido: usa letras, numeros, '_' o '-' (max. 64).")
    if not (1 <= len(nombre) <= 80):
        raise HTTPException(422, "El nombre es obligatorio (max. 80 caracteres).")
    if not REGEX_TELEFONO.match(telefono):
        raise HTTPException(422, "Telefono invalido: usa prefijo internacional, p. ej. +34600123456.")

    with _lock:
        _pacientes[paciente_id] = {"paciente_id": paciente_id, "nombre": nombre, "telefono": telefono}
    log.info("Paciente %s (%s) asociado al telefono %s", paciente_id, nombre, enmascarar_telefono(telefono))

    return {
        "ok": True,
        "paciente": {"paciente_id": paciente_id, "nombre": nombre,
                     "telefono": enmascarar_telefono(telefono)},
        "whatsapp_modo": whatsapp.modo,
    }


@app.post("/api/telemetria/glucosa")
def ingestar_glucosa(lectura: LecturaGlucosa, tareas: BackgroundTasks) -> dict:
    """Ingiere una lectura, la evalua y dispara WhatsApp si procede."""
    global _ultimo_paciente
    evaluacion = evaluar(lectura.glucosa_mg_dl)
    pid = lectura.paciente_id

    registro = {
        "timestamp": lectura.timestamp,
        "glucosa_mg_dl": lectura.glucosa_mg_dl,
        "tendencia": lectura.tendencia,
        "bateria_sensor": lectura.bateria_sensor,
        "evento": evaluacion.evento,
        "condicion": evaluacion.condicion,
        "estado": evaluacion.estado,
        "flag_ajuste_menu": evaluacion.flag_ajuste_menu,
    }

    with _lock:
        _historial.setdefault(pid, deque(maxlen=HISTORIAL_MAX)).append(registro)
        _ultimo_paciente = pid
        # Alerta Web: solo al CAMBIAR de evento (evita duplicados cada 2 s)
        cambio = _ultimo_evento.get(pid) != evaluacion.evento
        _ultimo_evento[pid] = evaluacion.evento
        if cambio and evaluacion.evento != "NORMOGLUCEMIA":
            alerta = evaluacion.a_evento(pid, lectura.glucosa_mg_dl)
            alerta.update(timestamp=lectura.timestamp, flag_ajuste_menu=evaluacion.flag_ajuste_menu)
            _alertas.appendleft(alerta)

    notificacion_programada = False
    if evaluacion.requiere_whatsapp and _reservar_envio(pid, evaluacion.evento):
        tareas.add_task(enviar_alerta_whatsapp, pid, evaluacion.evento, lectura.glucosa_mg_dl)
        notificacion_programada = True

    return {
        "recibido": True,
        "evaluacion": evaluacion.a_evento(pid, lectura.glucosa_mg_dl),
        "notificacion_programada": notificacion_programada,
    }


@app.get("/api/telemetria/historial")
def obtener_historial(paciente_id: Optional[str] = Query(default=None)) -> dict:
    """Ultimas 50 lecturas (cronologico). Sin parametro: ultimo paciente con telemetria."""
    with _lock:
        pid = paciente_id or _ultimo_paciente
        lecturas = list(_historial.get(pid, [])) if pid else []
    return {"paciente_id": pid, "total": len(lecturas), "lecturas": lecturas}


@app.get("/api/alertas")
def obtener_alertas(paciente_id: Optional[str] = Query(default=None)) -> dict:
    """Eventos clinicos recientes, el mas nuevo primero."""
    with _lock:
        alertas = [a for a in _alertas if not paciente_id or a["paciente_id"] == paciente_id]
    return {"total": len(alertas), "alertas": alertas}


@app.get("/api/whatsapp/salidas")
def obtener_salidas(paciente_id: Optional[str] = Query(default=None)) -> dict:
    """Registro de mensajes WhatsApp emitidos (enviado / simulado / error / sin_telefono)."""
    with _lock:
        salidas = [s for s in _salidas if not paciente_id or s["paciente_id"] == paciente_id]
    return {"total": len(salidas), "modo": whatsapp.modo, "salidas": salidas}


# Caja semanal de 14 comidas (datos demo hasta conectar con logistica, PT 2.x)
_MENU_SEMANAL = [
    ("Lun", "Comida", "Lentejas estofadas con verduras"),
    ("Lun", "Cena", "Merluza al horno con calabacin"),
    ("Mar", "Comida", "Pollo al limon con quinoa"),
    ("Mar", "Cena", "Crema de calabaza y tortilla de espinacas"),
    ("Mie", "Comida", "Garbanzos con espinacas"),
    ("Mie", "Cena", "Salmon a la plancha con brocoli"),
    ("Jue", "Comida", "Pavo guisado con judias verdes"),
    ("Jue", "Cena", "Ensalada templada de legumbres"),
    ("Vie", "Comida", "Arroz integral con verduras y atun"),
    ("Vie", "Cena", "Revuelto de setas y esparragos"),
    ("Sab", "Comida", "Ternera con pisto sin sal anadida"),
    ("Sab", "Cena", "Dorada al horno con ensalada"),
    ("Dom", "Comida", "Estofado de pavo con verduras"),
    ("Dom", "Cena", "Gazpacho y pechuga a la plancha"),
]


@app.get("/api/caja")
def obtener_caja() -> dict:
    """Estado de la caja: las 4 primeras consumidas, el resto entregadas (demo)."""
    comidas = [
        {"id": i + 1, "dia": dia, "momento": momento, "plato": plato,
         "estado": "consumida" if i < 4 else "entregada"}
        for i, (dia, momento, plato) in enumerate(_MENU_SEMANAL)
    ]
    consumidas = sum(1 for c in comidas if c["estado"] == "consumida")
    return {"total": len(comidas), "consumidas": consumidas, "comidas": comidas}


@app.get("/api/salud")
def salud() -> dict:
    return {"ok": True, "hora": int(time.time()), "whatsapp_modo": whatsapp.modo}


# =========================================================================== #
# 6b. FLUJO ARCHIVO CGM -> PICOS -> PREGUNTA POR WHATSAPP -> DECISION (flujo_picos.py)
# =========================================================================== #
import flujo_picos

app.include_router(flujo_picos.crear_router(
    whatsapp,
    telefono_de=lambda pid: (_pacientes.get(pid) or {}).get("telefono") or TELEFONO_RESPALDO,
    registrar_salida=_registrar_salida,
    enmascarar=enmascarar_telefono,
    normalizar=normalizar_telefono,
))


# =========================================================================== #
# 7. DASHBOARD POR HTTP (opcional): http://127.0.0.1:3000/dashboard/dashboard.html
# =========================================================================== #
def _localizar_web() -> Optional[Path]:
    """Busca la carpeta con dashboard.html junto a backend/ (admite 'web' o 'web html')."""
    base = Path(__file__).resolve().parent.parent
    for nombre in ("web", "web html", "Web"):
        candidata = base / nombre
        if (candidata / "dashboard.html").is_file():
            return candidata
    return None


_DIR_WEB = _localizar_web()
if _DIR_WEB:
    app.mount("/dashboard", StaticFiles(directory=str(_DIR_WEB)), name="dashboard")

    @app.get("/", include_in_schema=False)
    def raiz() -> RedirectResponse:
        return RedirectResponse("/dashboard/dashboard.html")


if __name__ == "__main__":
    import uvicorn

    puerto = int(os.getenv("PORT", "3000"))
    log.info("WhatsApp en modo %s | cooldown %s s", whatsapp.modo.upper(), COOLDOWN_SEG)
    if _DIR_WEB:
        log.info("Dashboard HTTP: http://127.0.0.1:%s/dashboard/dashboard.html", puerto)
    uvicorn.run(app, host="0.0.0.0", port=puerto, log_level="info")
