#!/usr/bin/env python3
"""
NutriBox - Simulador CGM (Continuous Glucose Monitor)

Genera una curva glucemica continua con tres fases:
  1. BASAL     : 90-120 mg/dL (deriva senoidal lenta + ruido del sensor).
  2. INGESTA   : pico rapido > 180 mg/dL (curva gamma: sube rapido, baja lento).
  3. RECUPERACION: retorno exponencial a basal (parte de la misma curva gamma).

Con --hipo, cada 3er episodio es una hipoglucemia (< 70 mg/dL) en lugar de un pico.

Uso:
    pip install -r requirements.txt
    python simulador_cgm.py
    python simulador_cgm.py --url http://localhost:3000/api/telemetria/glucosa --hipo
"""

import argparse
import logging
import math
import random
import signal
import sys
import time
from collections import deque
from pathlib import Path

import requests

# --------------------------------------------------------------------------- #
# Parametros del modelo fisiologico simulado
# --------------------------------------------------------------------------- #
BASAL_CENTRO = 105.0        # mg/dL, centro de la deriva basal
BASAL_AMPLITUD = 15.0       # mg/dL -> basal oscila entre 90 y 120
BASAL_PERIODO_TICKS = 180   # ticks por ciclo de la deriva senoidal
TP_TICKS = 18               # ticks hasta el pico tras la ingesta
FIN_EPISODIO_X = 8.0        # el episodio termina cuando t/TP > 8 (efecto ~0)
PICO_OBJETIVO = (190.0, 220.0)   # rango del pico postprandial (> 180 garantizado)
HIPO_OBJETIVO = (55.0, 66.0)     # rango del minimo en hipoglucemia (< 70)
RUIDO_SIGMA = 0.8           # desviacion del ruido gaussiano del sensor
RUIDO_INERCIA = 0.6         # autocorrelacion del ruido (sensor suavizado)
VENTANA_TENDENCIA = 4       # lecturas usadas para calcular la pendiente
UMBRAL_SUBIENDO = 2.0       # mg/dL por lectura -> SUBIENDO_RAPIDO
UMBRAL_BAJANDO = -1.0       # mg/dL por lectura -> BAJANDO
# Modo forzado (lo activa forzar_alerta.py mediante el archivo de control)
PASO_SUBIDA = 8.0           # mg/dL que sube cada lectura en modo 'subida'
TOPE_SUBIDA = 130.0         # desplazamiento maximo sobre el basal
PASO_BAJADA = 5.0           # mg/dL que baja cada lectura en modo 'bajada'
TOPE_BAJADA = -70.0         # desplazamiento minimo sobre el basal
RELAJACION = 0.85           # vuelta al basal en modo 'normal'
ARCHIVO_CONTROL = Path(__file__).with_name("control_cgm.txt")


class SimuladorCGM:
    """Maquina de estados que produce una lectura de glucosa por llamada."""

    def __init__(self, con_hipoglucemias: bool = False, semilla: int | None = None,
                 con_episodios: bool = True):
        self.rng = random.Random(semilla)
        self.con_hipoglucemias = con_hipoglucemias
        self.tick = 0
        self.bateria = 95.0
        self.ruido = 0.0
        self.lecturas = deque(maxlen=VENTANA_TENDENCIA)  # historial para tendencia
        self.episodios = 0
        # Fase inicial corta para que el primer pico aparezca pronto en la demo
        self.en_episodio = False
        self.ticks_hasta_episodio = self.rng.randint(10, 20) if con_episodios else 10**9
        self.con_episodios = con_episodios
        self.t_episodio = 0
        self.amplitud = 0.0
        self.offset = 0.0           # desplazamiento forzado sobre la curva
        self.modo_forzado = "normal"

    # -- Componentes de la curva ------------------------------------------- #
    def _basal(self) -> float:
        """Deriva basal senoidal entre 90 y 120 mg/dL."""
        fase = 2 * math.pi * self.tick / BASAL_PERIODO_TICKS
        return BASAL_CENTRO + BASAL_AMPLITUD * math.sin(fase)

    def _contribucion_episodio(self) -> float:
        """Curva gamma normalizada x*exp(1-x): maximo = 1 en x = 1 (t = TP)."""
        x = self.t_episodio / TP_TICKS
        return self.amplitud * x * math.exp(1 - x)

    def _iniciar_episodio(self, basal_actual: float) -> None:
        """Define amplitud para que el extremo caiga en el rango objetivo."""
        self.episodios += 1
        es_hipo = self.con_hipoglucemias and self.episodios % 3 == 0
        objetivo = self.rng.uniform(*(HIPO_OBJETIVO if es_hipo else PICO_OBJETIVO))
        self.amplitud = objetivo - basal_actual  # negativa en hipoglucemia
        self.t_episodio = 0
        self.en_episodio = True

    def _ruido_sensor(self) -> float:
        """Ruido gaussiano autocorrelado (evita saltos bruscos irreales)."""
        self.ruido = RUIDO_INERCIA * self.ruido + self.rng.gauss(0, RUIDO_SIGMA)
        return self.ruido

    def forzar(self, modo: str) -> None:
        """modo: 'subida' | 'bajada' | 'normal' (vuelve poco a poco al basal)."""
        self.modo_forzado = modo if modo in ("subida", "bajada") else "normal"

    def _avanzar_forzado(self) -> float:
        if self.modo_forzado == "subida":
            self.offset = min(self.offset + PASO_SUBIDA, TOPE_SUBIDA)
        elif self.modo_forzado == "bajada":
            self.offset = max(self.offset - PASO_BAJADA, TOPE_BAJADA)
        else:
            self.offset *= RELAJACION
            if abs(self.offset) < 0.5:
                self.offset = 0.0
        return self.offset

    # -- Tendencia ---------------------------------------------------------- #
    def _calcular_tendencia(self) -> str:
        """Pendiente media (mg/dL por lectura) sobre la ventana reciente."""
        if len(self.lecturas) < VENTANA_TENDENCIA:
            return "ESTABLE"
        pendiente = (self.lecturas[-1] - self.lecturas[0]) / (VENTANA_TENDENCIA - 1)
        if pendiente >= UMBRAL_SUBIENDO:
            return "SUBIENDO_RAPIDO"
        if pendiente <= UMBRAL_BAJANDO:
            return "BAJANDO"
        return "ESTABLE"

    # -- API publica -------------------------------------------------------- #
    def siguiente_lectura(self) -> dict:
        """Avanza un tick y devuelve {glucosa_mg_dl, tendencia, bateria_sensor}."""
        basal = self._basal()

        if not self.en_episodio:
            self.ticks_hasta_episodio -= 1
            if self.ticks_hasta_episodio <= 0:
                self._iniciar_episodio(basal)
        else:
            self.t_episodio += 1
            if self.t_episodio / TP_TICKS > FIN_EPISODIO_X:
                self.en_episodio = False
                self.ticks_hasta_episodio = self.rng.randint(30, 60)
                self.amplitud = 0.0

        valor = basal + (self._contribucion_episodio() if self.en_episodio else 0.0)
        valor += self._avanzar_forzado()
        valor += self._ruido_sensor()
        valor = round(min(max(valor, 40.0), 400.0), 1)  # rango fisico del sensor

        self.lecturas.append(valor)
        self.tick += 1
        self.bateria = max(5.0, self.bateria - 0.01)

        return {
            "glucosa_mg_dl": valor,
            "tendencia": self._calcular_tendencia(),
            "bateria_sensor": int(self.bateria),
        }


# --------------------------------------------------------------------------- #
# Transmision de telemetria
# --------------------------------------------------------------------------- #
def enviar_lectura(sesion: requests.Session, url: str, payload: dict) -> bool:
    """POST JSON a la API. Devuelve True si la API acepto la lectura."""
    try:
        respuesta = sesion.post(url, json=payload, timeout=3)
        respuesta.raise_for_status()
        return True
    except requests.RequestException as error:
        logging.warning("API no disponible (%s). Reintento en el siguiente ciclo.", error)
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulador CGM NutriBox")
    parser.add_argument("--url", default="http://localhost:3000/api/telemetria/glucosa")
    parser.add_argument("--paciente", default="usr_77a9", help="ID de paciente")
    parser.add_argument("--intervalo", type=float, default=2.0, help="Segundos entre lecturas")
    parser.add_argument("--hipo", action="store_true", help="Incluye episodios de hipoglucemia")
    parser.add_argument("--basal", action="store_true", help="Solo valores normales (sin episodios espontaneos)")
    parser.add_argument("--semilla", type=int, default=None, help="Semilla para reproducibilidad")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    signal.signal(signal.SIGINT, lambda *_: (print("\nSimulador detenido."), sys.exit(0)))

    simulador = SimuladorCGM(con_hipoglucemias=args.hipo, semilla=args.semilla,
                              con_episodios=not args.basal)
    sesion = requests.Session()

    logging.info("CGM simulado -> %s (paciente %s)", args.url, args.paciente)
    while True:
        try:
            simulador.forzar(ARCHIVO_CONTROL.read_text(encoding="utf-8").strip())
        except OSError:
            simulador.forzar("normal")
        lectura = simulador.siguiente_lectura()
        payload = {
            "paciente_id": args.paciente,
            "timestamp": int(time.time()),
            **lectura,
        }
        enviado = enviar_lectura(sesion, args.url, payload)
        logging.info(
            "[CGM] %6.1f mg/dL | %-15s | bat %d%% | %-6s | %s",
            payload["glucosa_mg_dl"], payload["tendencia"],
            payload["bateria_sensor"], simulador.modo_forzado, "OK" if enviado else "SIN ENVIAR",
        )
        time.sleep(args.intervalo)


if __name__ == "__main__":
    main()
