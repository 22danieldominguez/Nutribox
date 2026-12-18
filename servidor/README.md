# Pasarela NutriBox (servidor unificado)

Un solo puerto (3000) para todo:

| Ruta | Qué hace |
|---|---|
| `GET /` | Sirve `NutriBox.html` (la app de Dani) |
| `GET/POST /api` | Contrato de Dani: estado con `rev`, clave de idempotencia, 409 si hay conflicto. Guarda en SQLite |
| `POST /interno/evento` | El servicio de análisis deja un mensaje + aviso «Pico de glucosa» en una persona (clave `CLAVE_INTERNA`) |
| `/api/cgm/*`, `/api/whatsapp/*` | Proxy al servicio de análisis (FastAPI, interno). Solo con enlace de coordinación; el webhook de Meta es público y se valida con HMAC en Python |

La lógica (catálogo, validaciones, `apply`) **se lee de `NutriBox.html`**: navegador y servidor ejecutan el mismo código.

## Arrancar sin Docker
```
cd servidor
$env:ANALISIS_URL="http://127.0.0.1:8000"; $env:CLAVE_INTERNA="una-clave-larga"; node servidor.js
```
(el análisis, en otra terminal: `cd backend; $env:PORT="8000"; $env:NOTIFICAR_URL="http://127.0.0.1:3000"; $env:NOTIFICAR_CLAVE="una-clave-larga"; python app.py`)

Los enlaces de sesión (coordinación y móvil) salen por consola y se guardan para que no cambien al reiniciar. Fijarlos: `TOKEN_STAFF`, `TOKEN_PHONE`.

## Pruebas
`npm test` (Node >= 22.13, sin dependencias): 11 pruebas con un servicio de análisis falso.

## Límites
HTTP sin cifrar (solo red de confianza). `paciente_id` del análisis debe acabar en el número de persona de la app (`persona-1`).
No hay Docker probado en esta sesión: el compose está comprobado como YAML válido, no ejecutado.
