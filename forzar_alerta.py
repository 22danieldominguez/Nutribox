#!/usr/bin/env python3
"""
Controla el simulador CGM que esta corriendo en OTRA terminal.

    python forzar_alerta.py subida    -> la glucosa empieza a subir hasta pico (> 180) y salta el WhatsApp
    python forzar_alerta.py bajada    -> la glucosa baja hasta hipoglucemia (< 70)
    python forzar_alerta.py normal    -> vuelve poco a poco a valores normales
"""
import sys
from pathlib import Path

ARCHIVO = Path(__file__).with_name("control_cgm.txt")
modo = sys.argv[1] if len(sys.argv) > 1 else ""
if modo not in ("subida", "bajada", "normal"):
    sys.exit("Uso: python forzar_alerta.py subida|bajada|normal")
ARCHIVO.write_text(modo, encoding="utf-8")
print(f"Modo forzado: {modo}")
