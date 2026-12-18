"""
NutriBox - Servicio de notificaciones WhatsApp (PT 1.2) via Twilio Sandbox.

- Plantillas clinicas breves para diabeticos tipo 2.
- Cooldown por paciente y tipo de evento (evita enviar un mensaje cada 2 s).
- Modo DRY-RUN automatico si faltan credenciales: registra el mensaje en logs
  y permite probar todo el flujo sin Twilio.

Variables de entorno (ver backend/.env.example):
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM,
    PACIENTE_WHATSAPP_TO, ALERTA_COOLDOWN_SEG
"""

import logging
import os
import threading
import time
from typing import Dict, Optional, Tuple

try:
    from twilio.rest import Client
except ImportError:  # twilio no instalado -> dry-run
    Client = None

log = logging.getLogger("nutribox.notificaciones")

# Plantillas por evento. Mensajes cortos y accionables.
PLANTILLAS: Dict[str, str] = {
    "HIPOGLUCEMIA": (
        "NutriBox - ALERTA: glucosa BAJA ({valor:.0f} mg/dL).\n"
        "Toma ahora 15 g de carbohidrato rapido (3 caramelos o medio vaso de zumo). "
        "Mide de nuevo en 15 min. Si no mejoras o te mareas, llama al 112."
    ),
    "PICO_POSTPRANDIAL_ALTO": (
        "NutriBox - AVISO: glucosa ALTA ({valor:.0f} mg/dL).\n"
        "Bebe agua y da un paseo suave de 10-15 min. Evita mas carbohidratos ahora. "
        "Tu nutricionista revisara tu menu semanal. Si tienes sed intensa o malestar, "
        "contacta con tu medico."
    ),
}


class Notificador:
    """Envio de alertas WhatsApp con control de frecuencia."""

    def __init__(self) -> None:
        self.sid = os.getenv("TWILIO_ACCOUNT_SID")
        self.token = os.getenv("TWILIO_AUTH_TOKEN")
        self.remitente = os.getenv("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")
        self.destino = self._normalizar(os.getenv("PACIENTE_WHATSAPP_TO", ""))
        self.cooldown = int(os.getenv("ALERTA_COOLDOWN_SEG", "600"))

        self._ultimos_envios: Dict[Tuple[str, str], float] = {}
        self._lock = threading.Lock()

        self.dry_run = not (Client and self.sid and self.token and self.destino)
        self._cliente = None if self.dry_run else Client(self.sid, self.token)
        log.info("Notificador iniciado en modo %s (cooldown %ss)",
                 "DRY-RUN" if self.dry_run else "TWILIO", self.cooldown)

    @staticmethod
    def _normalizar(numero: str) -> str:
        """Garantiza el prefijo 'whatsapp:' que exige Twilio."""
        numero = numero.strip()
        if numero and not numero.startswith("whatsapp:"):
            numero = f"whatsapp:{numero}"
        return numero

    def construir_mensaje(self, evento: str, valor: float) -> Optional[str]:
        """Devuelve el texto clinico del evento o None si no tiene plantilla."""
        plantilla = PLANTILLAS.get(evento)
        return plantilla.format(valor=valor) if plantilla else None

    def debe_enviar(self, paciente_id: str, evento: str) -> bool:
        """True si ha pasado el cooldown; en ese caso marca el envio."""
        clave = (paciente_id, evento)
        ahora = time.time()
        with self._lock:
            if ahora - self._ultimos_envios.get(clave, 0.0) < self.cooldown:
                return False
            self._ultimos_envios[clave] = ahora
            return True

    def enviar_alerta(self, paciente_id: str, evento: str, valor: float) -> Optional[str]:
        """Envia la alerta. Devuelve el SID del mensaje (o 'dry-run')."""
        mensaje = self.construir_mensaje(evento, valor)
        if mensaje is None:
            return None

        if self.dry_run:
            log.warning("[DRY-RUN] WhatsApp para %s:\n%s", paciente_id, mensaje)
            return "dry-run"

        try:
            resultado = self._cliente.messages.create(
                from_=self.remitente, to=self.destino, body=mensaje
            )
            log.info("WhatsApp enviado a %s (sid %s)", paciente_id, resultado.sid)
            return resultado.sid
        except Exception as error:  # noqa: BLE001 - un fallo de red no debe tumbar la API
            log.error("Fallo al enviar WhatsApp a %s: %s", paciente_id, error)
            # Permite reintentar en la siguiente lectura
            with self._lock:
                self._ultimos_envios.pop((paciente_id, evento), None)
            return None
