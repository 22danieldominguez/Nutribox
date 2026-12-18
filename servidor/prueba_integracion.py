"""
Prueba de integración HTTP de NutriBox (solo biblioteca estándar de Python 3.8+).

Comprueba, contra la pasarela ya arrancada: sesiones y permisos, aislamiento del móvil, flujo completo
archivo -> picos -> pregunta -> respuesta -> aviso en la app, informes PDF y persistencia tras reiniciar.

Con Docker (desde la raíz del repo, con CLAVE_INTERNA definida al hacer `docker compose up`):
    python servidor/prueba_integracion.py --docker --reinicia
Sin Docker (dos procesos locales; tokens que imprime la pasarela):
    python servidor/prueba_integracion.py --staff TOKEN --phone TOKEN
Si arrancaste SIN CLAVE_INTERNA, añade --sin-clave (no se esperan avisos en la app).
El webhook de Meta no se prueba aquí: en Docker el backend no carga credenciales.
"""
import argparse
import csv
import io
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

FALLOS = []


def http(metodo, url, cab=None, cuerpo=None, timeout=30):
    """Devuelve (estado, bytes, cabeceras). Los 4xx/5xx no lanzan excepción."""
    peticion = urllib.request.Request(url, data=cuerpo, method=metodo, headers=cab or {})
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def jget(url, tok):
    est, cuerpo, _ = http("GET", url, {"X-Demo": tok})
    return est, (json.loads(cuerpo) if cuerpo[:1] in (b"{", b"[") else None)


def jpost(url, tok, datos):
    est, cuerpo, _ = http("POST", url, {"X-Demo": tok, "Content-Type": "application/json"}, json.dumps(datos).encode())
    return est, (json.loads(cuerpo) if cuerpo[:1] in (b"{", b"[") else None)


def comprobar(nombre, ok, detalle=""):
    print(("OK    " if ok else "FALLA ") + nombre + (("  -> " + str(detalle)) if (detalle and not ok) else ""))
    if not ok:
        FALLOS.append(nombre)


def tokens_de_docker():
    """Los enlaces salen en el log de la pasarela; se toman los dos últimos (coordinación y móvil)."""
    salida = subprocess.run(["docker", "compose", "logs", "--no-color", "pasarela"], capture_output=True, text=True, encoding="utf-8").stdout
    hallados = re.findall(r"/#([0-9a-f]{32,})", salida)
    if len(hallados) < 2:
        sys.exit("No encuentro los enlaces en `docker compose logs pasarela`. Pásalos con --staff y --phone.")
    return hallados[-2], hallados[-1]


def esperar_salud(base, segundos=60):
    fin = time.time() + segundos
    while time.time() < fin:
        try:
            if http("GET", base + "/api/salud", timeout=3)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def un_paciente_csv(ruta_hall, pid="2133-018"):
    """Extrae un solo paciente del CSV de ejemplo para subirlo como archivo del sensor."""
    sal = io.StringIO()
    w = csv.writer(sal)
    w.writerow(["time", "gl"])
    with open(ruta_hall, newline="", encoding="utf-8") as f:
        for fila in csv.DictReader(f):
            if fila["id"] == pid:
                w.writerow([fila["time"], fila["gl"]])
    return sal.getvalue().encode()


def multipart(campos, archivo):
    """Cuerpo multipart/form-data con un archivo y campos de texto."""
    limite = uuid.uuid4().hex
    partes = [b"--" + limite.encode() + b"\r\nContent-Disposition: form-data; name=\"" + k.encode() + b"\"\r\n\r\n" + v.encode() + b"\r\n" for k, v in campos.items()]
    nombre, contenido = archivo
    partes.append(b"--" + limite.encode() + b"\r\nContent-Disposition: form-data; name=\"archivo\"; filename=\"" + nombre.encode()
                  + b"\"\r\nContent-Type: text/csv\r\n\r\n" + contenido + b"\r\n")
    partes.append(b"--" + limite.encode() + b"--\r\n")
    return b"".join(partes), "multipart/form-data; boundary=" + limite


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:3000")
    ap.add_argument("--staff")
    ap.add_argument("--phone")
    ap.add_argument("--docker", action="store_true", help="leer los enlaces del log de docker compose")
    ap.add_argument("--reinicia", action="store_true", help="con --docker: reinicia la pasarela y comprueba que el estado persiste")
    ap.add_argument("--sin-clave", action="store_true", help="la pasarela se arrancó sin CLAVE_INTERNA")
    ap.add_argument("--hall", default="analisis/datos_ejemplo/hall_glucosa.csv")
    a = ap.parse_args()
    base = a.url.rstrip("/")
    staff, phone = (tokens_de_docker() if a.docker else (a.staff, a.phone))
    if not staff or not phone:
        sys.exit("Faltan los enlaces: usa --docker o --staff y --phone.")

    comprobar("la pasarela responde", esperar_salud(base))
    est, cuerpo, _ = http("GET", base + "/")
    comprobar("GET / sirve NutriBox.html", est == 200 and b"<!DOCTYPE" in cuerpo[:200].upper())
    comprobar("/api sin enlace -> 403", http("GET", base + "/api")[0] == 403)
    comprobar("/api con ?token= -> 403 (solo cabecera)", http("GET", base + "/api?token=" + staff)[0] == 403)
    est, s = jget(base + "/api", staff)
    comprobar("coordinación ve 5 personas", est == 200 and len(s["people"]) == 5 and s["role"] == "staff")
    if est != 200 or not s:
        sys.exit("ABORTO: el enlace de coordinación no vale (¿reiniciaste la pasarela? los enlaces cambian al reiniciar).")
    est, m = jget(base + "/api", phone)
    comprobar("el móvil solo ve 1 persona", est == 200 and len(m["people"]) == 1 and m["role"] == "phone")
    comprobar("el móvil no puede usar el análisis", jpost(base + "/api/cgm/demo", phone, {})[0] == 403)
    comprobar("sin enlace no se usa el análisis", http("POST", base + "/api/cgm/demo", {"Content-Type": "application/json"}, b"{}")[0] == 403)
    comprobar("evento interno sin clave -> 403", http("POST", base + "/interno/evento", {"Content-Type": "application/json"}, b'{"persona":0,"texto":"x"}')[0] == 403)

    # Cambio de la app con clave anti-duplicado y conflicto
    est, s0 = jget(base + "/api", staff)
    paquete = {"rev": s0["rev"], "key": "prueba-" + uuid.uuid4().hex[:10], "action": {"type": "log", "id": 0, "slot": 0, "choice": 1, "detail": "Prueba integracion"}}
    e1, r1 = jpost(base + "/api", staff, paquete)
    e2, r2 = jpost(base + "/api", staff, paquete)
    comprobar("POST /api aplica el cambio", e1 == 200 and r1["rev"] == s0["rev"] + 1, (e1, r1 and r1.get("error")))
    comprobar("reintento con la misma clave no duplica", e2 == 200 and r2["rev"] == r1["rev"])
    paquete2 = dict(paquete, key="prueba-" + uuid.uuid4().hex[:10])
    comprobar("revisión antigua -> 409", jpost(base + "/api", staff, paquete2)[0] == 409)

    # Flujo completo con el análisis
    est, r = jpost(base + "/api/cgm/demo", staff, {"paciente_id": "persona-4", "consultas": 2})
    comprobar("demo: el análisis detecta picos", est == 200 and r and r.get("picos", 0) > 0, (est, r))
    est, caso = jget(base + "/api/cgm/persona-4", staff)
    comprobar("hay una pregunta pendiente", est == 200 and caso.get("esperando"), caso and caso.get("esperando"))
    est, dec = jpost(base + "/api/cgm/persona-4/respuesta", staff, {"texto": "1"})
    comprobar("la respuesta produce una decisión", est == 200 and dec and dec.get("decision", {}).get("accion"), (est, dec))
    if a.sin_clave:
        print("      (--sin-clave: no se comprueba el aviso en la app)")
    else:
        visto = False
        for _ in range(10):
            _, s = jget(base + "/api", staff)
            if "Pico de glucosa" in s["people"][4]["flags"]:
                visto = True
                break
            time.sleep(0.5)
        comprobar("el aviso llega a la app (flag 'Pico de glucosa')", visto, "¿arrancaste con CLAVE_INTERNA en los dos servicios?")
    est, cuerpo, cab = http("GET", base + "/api/cgm/persona-4/informe.pdf", {"X-Demo": staff})
    comprobar("el informe PDF se descarga con cabecera", est == 200 and cuerpo[:5] == b"%PDF-" and len(cuerpo) > 10000, (est, len(cuerpo)))
    comprobar("el PDF por URL con ?token= -> 403", http("GET", base + "/api/cgm/persona-4/informe.pdf?token=" + staff)[0] == 403)

    # Subida de archivo (multipart) a través de la pasarela
    try:
        datos = un_paciente_csv(a.hall)
        cuerpo, tipo = multipart({"paciente_id": "persona-3"}, ("sensor.csv", datos))
        est, c, _ = http("POST", base + "/api/cgm/archivo", {"X-Demo": staff, "Content-Type": tipo}, cuerpo)
        comprobar("subida de archivo del sensor (%d KB) por la pasarela" % (len(datos) // 1024), est == 200 and json.loads(c).get("picos", 0) > 0, (est, c[:200]))
    except FileNotFoundError:
        print("      (no encuentro %s: ejecuta desde la raíz del repo o usa --hall)" % a.hall)

    # Persistencia
    _, antes = jget(base + "/api", staff)
    if a.docker and a.reinicia:
        print("      reiniciando la pasarela...")
        subprocess.run(["docker", "compose", "restart", "pasarela"], capture_output=True)
        comprobar("la pasarela vuelve a estar sana", esperar_salud(base, 90))
        time.sleep(1)
        staff2, _ = tokens_de_docker()
        comprobar("el enlace antiguo ya no vale", http("GET", base + "/api", {"X-Demo": staff})[0] == 403)
        _, despues = jget(base + "/api", staff2)
        comprobar("el estado persiste tras reiniciar (misma revisión)", despues and despues["rev"] == antes["rev"], (antes["rev"], despues and despues["rev"]))
    elif not a.docker:
        print("      (persistencia: reinicia la pasarela a mano y repite; o usa --docker --reinicia)")

    print("\n%s: %d fallos" % ("ERROR" if FALLOS else "TODO OK", len(FALLOS)))
    for f in FALLOS:
        print("  -", f)
    sys.exit(1 if FALLOS else 0)


if __name__ == "__main__":
    main()
