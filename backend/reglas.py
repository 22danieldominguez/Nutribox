"""
NutriBox - Motor de reglas clinicas (PT 1.3)

Modulo puro (sin I/O): recibe un valor de glucemia y devuelve la evaluacion.
Desacoplado de FastAPI y Twilio para poder testearlo de forma aislada.

Rangos (mg/dL):
    < 70        Hipoglucemia      -> Critico bajo  -> alerta prioritaria WhatsApp
    70 - 140    Normoglucemia     -> Optimo        -> registro silencioso
    > 140 - 180 Hiperglucemia leve-> Precaucion    -> notificacion Web/App
    > 180       Pico critico      -> Alerta clinica-> WhatsApp + flag ajuste de menu
"""

from dataclasses import dataclass, asdict
from typing import Optional

# Umbrales clinicos (mg/dL)
UMBRAL_HIPO = 70.0
UMBRAL_NORMAL_MAX = 140.0
UMBRAL_PICO = 180.0


@dataclass(frozen=True)
class Evaluacion:
    """Resultado inmutable de evaluar una lectura."""
    evento: str                      # Identificador del evento (contrato con el motor/WhatsApp)
    condicion: str                   # Hipoglucemia | Normoglucemia | ...
    estado: str                      # Critico bajo | Optimo | Precaucion | Alerta clinica
    umbral_excedido: Optional[float]  # Umbral cruzado (None si es normal)
    accion: str                      # Accion automatica disparada
    requiere_whatsapp: bool          # True si debe enviarse WhatsApp
    flag_ajuste_menu: bool           # True si se marca el menu semanal para revision
    mensaje_sugerido: str            # Texto corto para Web/App

    def a_dict(self) -> dict:
        return asdict(self)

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
            evento="HIPOGLUCEMIA",
            condicion="Hipoglucemia",
            estado="Critico bajo",
            umbral_excedido=UMBRAL_HIPO,
            accion="ALERTA_PRIORITARIA_WHATSAPP",
            requiere_whatsapp=True,
            flag_ajuste_menu=False,
            mensaje_sugerido=(
                f"Glucosa baja ({valor:.0f} mg/dL). Toma carbohidratos de accion rapida."
            ),
        )

    if valor <= UMBRAL_NORMAL_MAX:
        return Evaluacion(
            evento="NORMOGLUCEMIA",
            condicion="Normoglucemia",
            estado="Optimo",
            umbral_excedido=None,
            accion="REGISTRO_SILENCIOSO",
            requiere_whatsapp=False,
            flag_ajuste_menu=False,
            mensaje_sugerido="Glucosa en rango objetivo.",
        )

    if valor <= UMBRAL_PICO:
        return Evaluacion(
            evento="HIPERGLUCEMIA_LEVE",
            condicion="Hiperglucemia leve",
            estado="Precaucion",
            umbral_excedido=UMBRAL_NORMAL_MAX,
            accion="NOTIFICACION_WEB_APP",
            requiere_whatsapp=False,
            flag_ajuste_menu=False,
            mensaje_sugerido=(
                f"Glucosa algo elevada ({valor:.0f} mg/dL). Mantente hidratado y activo."
            ),
        )

    return Evaluacion(
        evento="PICO_POSTPRANDIAL_ALTO",
        condicion="Pico critico",
        estado="Alerta clinica",
        umbral_excedido=UMBRAL_PICO,
        accion="ALERTA_WHATSAPP_FLAG_MENU",
        requiere_whatsapp=True,
        flag_ajuste_menu=True,
        mensaje_sugerido=(
            f"Pico de glucosa ({valor:.0f} mg/dL). Un nutricionista revisara tu pauta semanal."
        ),
    )
