"""Pruebas: python -m unittest discover -s tests   (desde la carpeta analisis)"""
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import comidas as cm  # noqa: E402
import lectores  # noqa: E402
import picos  # noqa: E402
import recomendador  # noqa: E402
from criterios import Criterios  # noqa: E402

T0 = pd.Timestamp("2026-01-10 08:00")


def serie(valores, paso=5, ini=T0):
    return pd.DataFrame({"time": [ini + pd.Timedelta(minutes=paso * i) for i in range(len(valores))], "gl": valores})


class TestPicos(unittest.TestCase):
    def test_pico_simple(self):
        v = [100] * 6 + [150, 190, 220, 210, 185, 160, 130] + [100] * 6
        p = picos.detectar_picos(serie(v))
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["glucosa_pico"], 220)
        self.assertEqual(p[0]["nivel"], 1)

    def test_nivel2(self):
        p = picos.detectar_picos(serie([100, 200, 260, 270, 220, 150, 100]))
        self.assertEqual(p[0]["nivel"], 2)

    def test_histeresis_une_picos_que_rozan_el_umbral(self):
        # 185,178,185: baja a 178 (> 170) -> un solo pico, no dos
        v = [100, 185, 190, 178, 186, 150, 100]
        self.assertEqual(len(picos.detectar_picos(serie(v))), 1)

    def test_pico_demasiado_corto_no_cuenta(self):
        # una sola lectura de 5 min por encima de 180 (< 15 min)
        self.assertEqual(len(picos.detectar_picos(serie([100, 100, 185, 100, 100]))), 0)

    def test_exactamente_180_no_es_pico(self):
        self.assertEqual(len(picos.detectar_picos(serie([100, 180, 180, 180, 100]))), 0)

    def test_hueco_de_sensor_separa_eventos(self):
        a = serie([100, 200, 210, 200, 190])
        b = serie([195, 200, 205, 100], ini=T0 + pd.Timedelta(hours=3))
        p = picos.detectar_picos(pd.concat([a, b], ignore_index=True))
        self.assertEqual(len(p), 2)

    def test_hipoglucemia_grave(self):
        h = picos.detectar_hipos(serie([100, 65, 52, 50, 60, 90]))
        self.assertEqual(len(h), 1)
        self.assertTrue(h[0]["grave"])

    def test_tir(self):
        m = picos.metricas_tir(serie([60] * 10 + [100] * 70 + [200] * 20))
        self.assertAlmostEqual(m["tir_70_180"], 70.0, delta=1.0)
        self.assertAlmostEqual(m["tbr_70"], 10.0, delta=1.0)
        self.assertAlmostEqual(m["tar_180"], 20.0, delta=1.0)


class TestComidas(unittest.TestCase):
    def _df(self):
        # base 100 hasta la comida (min 60), pico 230 a los 70 min, vuelve a 110
        v = [100] * 13 + [120, 150, 180, 205, 225, 230, 215, 190, 160, 130, 115, 110, 105, 100, 100] + [100] * 12
        return serie(v)

    def test_comida_anomala(self):
        r = cm.analizar_comida(self._df(), T0 + pd.Timedelta(minutes=60), [])
        self.assertEqual(r["clasificacion"], "ANOMALA")
        self.assertEqual(r["pico_2h"], 230)
        self.assertEqual(r["base"], 100)
        self.assertEqual(r["delta"], 130)

    def test_comida_normal(self):
        df = serie([100] * 13 + [105, 115, 125, 130, 128, 120, 115, 110, 105, 100, 100, 100, 100, 100, 100] + [100] * 12)
        r = cm.analizar_comida(df, T0 + pd.Timedelta(minutes=60), [])
        self.assertEqual(r["clasificacion"], "NORMAL")

    def test_sin_datos_suficientes(self):
        df = serie([100] * 13 + [200, 210])
        r = cm.analizar_comida(df, T0 + pd.Timedelta(minutes=60), [])
        self.assertEqual(r["clasificacion"], "SIN_DATOS")

    def test_base_alta_se_avisa(self):
        df = serie([190] * 13 + [200, 210, 220, 230, 225, 215, 205, 200, 195, 190, 190, 190, 190, 190, 190] + [190] * 12)
        r = cm.analizar_comida(df, T0 + pd.Timedelta(minutes=60), [])
        self.assertFalse(r["atribuible_a_comida"])


class TestRecomendador(unittest.TestCase):
    CAT = [
        {"id": "A", "nombre": "A", "momento": "comida", "carbs_g": 62, "fibra_g": 10, "ig": 55},
        {"id": "B", "nombre": "B", "momento": "comida", "carbs_g": 45, "fibra_g": 12, "ig": 30},
        {"id": "C", "nombre": "C", "momento": "comida", "carbs_g": 58, "fibra_g": 10, "ig": 50},   # solo 4 g menos
        {"id": "D", "nombre": "D", "momento": "cena", "carbs_g": 30, "fibra_g": 8, "ig": 30},     # otro momento
    ]

    def test_elige_menos_hidratos_mismo_momento(self):
        com = {"plato": "A", "momento": "comida", "pico_2h": 240, "hora": T0}
        alt = recomendador.proponer_alternativas(com, self.CAT, {})
        self.assertEqual([a["id"] for a in alt], ["B"])

    def test_plato_que_ya_dio_pico_solo_se_ofrece_como_ultimo_recurso_y_avisando(self):
        com = {"plato": "A", "momento": "comida", "pico_2h": 240, "hora": T0}
        alt = recomendador.proponer_alternativas(com, self.CAT, {"B": [210]})
        self.assertEqual(len(alt), 1)
        self.assertIn("aún supera 180", alt[0]["razones"][0])
        # si apenas mejora (< 20 mg/dL) no se ofrece
        self.assertEqual(recomendador.proponer_alternativas(com, self.CAT, {"B": [235]}), [])

    def test_evidencia_personal_gana(self):
        com = {"plato": "A", "momento": "comida", "pico_2h": 240, "hora": T0}
        alt = recomendador.proponer_alternativas(com, self.CAT, {"C": [150]})
        self.assertEqual(alt[0]["id"], "C")

    def test_revision_tras_3_picos_en_7_dias(self):
        res = [{"plato": "A", "hora": T0 + pd.Timedelta(days=d), "clasificacion": "ANOMALA"} for d in (0, 2, 5)]
        self.assertTrue(recomendador.requiere_revision(res, "A"))
        self.assertFalse(recomendador.requiere_revision(res[:2], "A"))


class TestLectores(unittest.TestCase):
    def _csv(self, texto):
        f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
        f.write(texto)
        f.close()
        return f.name

    def test_generico(self):
        r = lectores.leer_glucosa(self._csv("id,time,gl\nP1,2026-01-10 08:00:00,100\nP1,2026-01-10 08:05:00,110\n"))
        self.assertEqual(len(r), 2)

    def test_libre_sintetico_con_metadatos_y_coma(self):
        t = ("Datos de glucosa,Generado el,10-01-2026,Generado por,Test\n"
             "Dispositivo,Numero de serie,Marca de tiempo del dispositivo,Tipo de registro,Historial de glucosa mg/dL,Escaneo de glucosa mg/dL\n"
             "FreeStyle LibreLink,X,10-01-2026 08:00,0,100,\n"
             "FreeStyle LibreLink,X,10-01-2026 08:15,0,150,\n"
             "FreeStyle LibreLink,X,10-01-2026 08:20,1,,170\n")
        r = lectores.leer_glucosa(self._csv(t))
        self.assertEqual(list(r.gl), [100, 150, 170])
        self.assertEqual(r.time.iloc[0], pd.Timestamp("2026-01-10 08:00"))

    def test_dexcom_sintetico_low_high(self):
        t = ("Index,Timestamp (YYYY-MM-DDThh:mm:ss),Event Type,Event Subtype,Glucose Value (mg/dL),Carb Value (grams)\n"
             "1,2026-01-10T08:00:00,EGV,,Low,\n2,2026-01-10T08:05:00,EGV,,120,\n3,2026-01-10T08:05:00,Carbs,,,45\n")
        r = lectores.leer_glucosa(self._csv(t))
        self.assertEqual(list(r.gl), [40, 120])
        self.assertEqual(float(lectores.comidas_desde_archivo_cgm(self._csv(t)).carbs_g.iloc[0]), 45.0)

    def test_mmol(self):
        t = "Timestamp,Glucose Value (mmol/L)\n2026-01-10T08:00:00,5.5\n"
        self.assertAlmostEqual(lectores.leer_glucosa(self._csv(t)).gl.iloc[0], 99.1, delta=0.2)


if __name__ == "__main__":
    unittest.main()


class TestInformePDF(unittest.TestCase):
    def test_genera_pdf_y_txt(self):
        import informe_pdf
        v = [100] * 13 + [120, 150, 180, 205, 225, 230, 215, 190, 160, 130, 115, 110, 105, 100, 100] + [100] * 12
        df = serie(v)
        hora = T0 + pd.Timedelta(minutes=60)
        c = Criterios()
        r = cm.analizar_comida(df, hora, [], c)
        r.update(plato="A", carbs_g=None)
        tir = picos.metricas_tir(df, c)
        pk = picos.detectar_picos(df, c)
        with tempfile.TemporaryDirectory() as d:
            pdf = informe_pdf.generar_pdf(Path(d) / "t.pdf", "P1", df, tir, pk, [], [r], {}, {}, 180.0)
            txt = informe_pdf.generar_txt(Path(d) / "t.txt", "P1", tir, pk, [], [r], {}, {})
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
            self.assertIn("CONCLUSIONES", txt.read_text(encoding="utf-8"))
