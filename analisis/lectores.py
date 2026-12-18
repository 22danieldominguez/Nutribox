"""
Lectura de archivos de exportacion CGM y de registro de comidas.

Formatos reconocidos (deteccion automatica de columnas):
  - Generico:        id, time, gl            (el de los datos de ejemplo)
  - LibreView/Libre: "Device Timestamp" / "Marca de tiempo del dispositivo",
                     "Historic Glucose mg/dL" / "Historial de glucosa mg/dL", "Scan Glucose mg/dL"
  - Dexcom Clarity:  "Timestamp (YYYY-MM-DDThh:mm:ss)", "Glucose Value (mg/dL)", "Event Type", "Carb Value (grams)"
AVISO: el soporte de Libre y Dexcom se basa en el formato publicado de sus exportaciones y en
archivos sinteticos de prueba; NO se ha probado con un archivo real de esos fabricantes.
Si un archivo no se reconoce, usar --col-tiempo y --col-glucosa.
"""
import csv
import io
from pathlib import Path
from typing import Optional

import pandas as pd

MMOL_A_MGDL = 18.0182
_TIEMPO = ["time", "timestamp", "device timestamp", "marca de tiempo del dispositivo", "fecha", "datetime",
           "timestamp (yyyy-mm-ddthh:mm:ss)", "hora"]
_GLUCOSA = ["gl", "glucose", "glucosa", "glucose value (mg/dl)", "historic glucose mg/dl",
            "historial de glucosa mg/dl", "valor de glucosa (mg/dl)"]
_GLUCOSA_ESCANEO = ["scan glucose mg/dl", "escaneo de glucosa mg/dl"]
_GLUCOSA_MMOL = ["glucose value (mmol/l)", "historic glucose mmol/l", "historial de glucosa mmol/l"]
_ID = ["id", "paciente_id", "patient", "subject", "paciente"]


def _leer_tabla(ruta: Path) -> pd.DataFrame:
    """Lee un CSV localizando la fila de cabecera (Libre/Dexcom traen filas de metadatos antes)."""
    texto = ruta.read_text(encoding="utf-8-sig", errors="replace")
    lineas = texto.splitlines()
    clave = ("timestamp", "marca de tiempo", "time", "fecha")
    inicio = 0
    for i, linea in enumerate(lineas[:10]):
        if any(k in linea.lower() for k in clave) and linea.count(",") + linea.count(";") >= 2:
            inicio = i
            break
    muestra = "\n".join(lineas[inicio:inicio + 5])
    try:
        sep = csv.Sniffer().sniff(muestra, delimiters=",;\t").delimiter
    except csv.Error:
        sep = ","
    return pd.read_csv(io.StringIO("\n".join(lineas[inicio:])), sep=sep, dtype=str)


def _buscar(columnas, candidatas, forzada: Optional[str] = None) -> Optional[str]:
    if forzada:
        if forzada not in columnas:
            raise ValueError(f"No existe la columna '{forzada}'. Columnas: {list(columnas)}")
        return forzada
    bajo = {c.lower().strip(): c for c in columnas}
    for cand in candidatas:
        if cand in bajo:
            return bajo[cand]
    return None


def _num(serie: pd.Series) -> pd.Series:
    """Numero con coma o punto decimal; 'Low' / 'High' (Dexcom) -> 40 / 400."""
    s = serie.astype(str).str.strip().str.replace(",", ".", regex=False)
    s = s.replace({"Low": "40", "LOW": "40", "High": "400", "HIGH": "400", "Bajo": "40", "Alto": "400"})
    return pd.to_numeric(s, errors="coerce")


def _fechas(serie: pd.Series, dayfirst: bool) -> pd.Series:
    """ISO si lo es; si no, dia/mes/anio por defecto (Espana). Cambiar con --mes-primero."""
    s = serie.astype(str).str.strip()
    iso = s.str.match(r"^\d{4}-\d{2}-\d{2}")
    if iso.all():
        return pd.to_datetime(s, errors="coerce")
    return pd.to_datetime(s, errors="coerce", dayfirst=dayfirst)


def leer_glucosa(ruta, col_tiempo=None, col_glucosa=None, col_id=None, dayfirst=True) -> pd.DataFrame:
    """Devuelve DataFrame ordenado con columnas [id, time, gl] (mg/dL). Sin duplicados."""
    ruta = Path(ruta)
    tabla = _leer_tabla(ruta)
    ct = _buscar(tabla.columns, _TIEMPO, col_tiempo)
    cg = _buscar(tabla.columns, _GLUCOSA, col_glucosa)
    cm = None if cg else _buscar(tabla.columns, _GLUCOSA_MMOL)
    ce = None if (cg or cm) else _buscar(tabla.columns, _GLUCOSA_ESCANEO)
    if not ct or not (cg or cm or ce):
        raise ValueError(f"No reconozco las columnas de {ruta.name}: {list(tabla.columns)}. "
                         "Usa --col-tiempo y --col-glucosa.")
    gl = _num(tabla[cg]) if cg else (_num(tabla[cm]) * MMOL_A_MGDL if cm else _num(tabla[ce]))
    # Libre: completar los huecos del historial con los escaneos manuales
    esc = _buscar(tabla.columns, _GLUCOSA_ESCANEO)
    if cg and esc and not col_glucosa:
        gl = gl.fillna(_num(tabla[esc]))
    cid = _buscar(tabla.columns, _ID, col_id)
    df = pd.DataFrame({
        "id": tabla[cid].astype(str) if cid else ruta.stem,
        "time": _fechas(tabla[ct], dayfirst),
        "gl": gl,
    }).dropna(subset=["time", "gl"])
    df = df[(df.gl > 0) & (df.gl < 1000)]
    return df.drop_duplicates(["id", "time"]).sort_values(["id", "time"]).reset_index(drop=True)


def leer_comidas(ruta, dayfirst=True) -> pd.DataFrame:
    """
    CSV de comidas con columnas: [id] , hora (mealtime|time|timestamp|fecha), plato (meal|plato|id_plato),
    [carbs_g]. Devuelve [id, mealtime, plato, carbs_g].
    """
    tabla = _leer_tabla(Path(ruta))
    ch = _buscar(tabla.columns, ["mealtime", "time", "timestamp", "fecha", "hora"])
    cp = _buscar(tabla.columns, ["meal", "plato", "id_plato", "comida"])
    cc = _buscar(tabla.columns, ["carbs_g", "carbs", "hidratos_g", "carbohydrates (grams)"])
    cid = _buscar(tabla.columns, _ID)
    if not ch:
        raise ValueError(f"El archivo de comidas necesita una columna de hora: {list(tabla.columns)}")
    out = pd.DataFrame({
        "id": tabla[cid].astype(str) if cid else None,
        "mealtime": _fechas(tabla[ch], dayfirst),
        "plato": tabla[cp].astype(str) if cp else "sin_nombre",
        "carbs_g": _num(tabla[cc]) if cc else float("nan"),
    }).dropna(subset=["mealtime"])
    return out.sort_values("mealtime").reset_index(drop=True)


def comidas_desde_archivo_cgm(ruta, dayfirst=True) -> pd.DataFrame:
    """Extrae eventos de hidratos (Libre 'Carbohydrates (grams)' / Dexcom 'Carb Value (grams)') si existen."""
    tabla = _leer_tabla(Path(ruta))
    ct = _buscar(tabla.columns, _TIEMPO)
    cc = _buscar(tabla.columns, ["carb value (grams)", "carbohydrates (grams)", "hidratos de carbono (gramos)"])
    if not ct or not cc:
        return pd.DataFrame(columns=["id", "mealtime", "plato", "carbs_g"])
    g = _num(tabla[cc])
    m = g.notna() & (g > 0)
    return pd.DataFrame({"id": None, "mealtime": _fechas(tabla.loc[m, ct], dayfirst),
                         "plato": "registro_del_sensor", "carbs_g": g[m]}).dropna(subset=["mealtime"]).reset_index(drop=True)
