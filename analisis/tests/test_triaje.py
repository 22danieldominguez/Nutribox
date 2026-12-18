"""Pruebas del triaje y del banco de pruebas: python -m unittest discover -s tests   (desde la carpeta analisis)"""
import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import banco_pruebas as bp  # noqa: E402
import picos  # noqa: E402
from criterios import Criterios  # noqa: E402
from triaje import AMARILLO, ROJO, VERDE, triaje_semanal  # noqa: E402

C = Criterios()
T0 = pd.Timestamp("2026-01-05 00:00")


def serie(valores, paso=15):
    return pd.DataFrame({"time": [T0 + pd.Timedelta(minutes=paso * i) for i in range(len(valores))], "gl": valores})


def nivel(df):
    return triaje_semanal(picos.metricas_tir(df, C), picos.detectar_picos(df, C), picos.detectar_hipos(df, C), C)["nivel"]


class TestTriaje(unittest.TestCase):
    def test_faltan_datos(self):
        for datos in ({}, {"dias_datos":4}, {"dias_datos":float("nan")}):
            self.assertEqual(triaje_semanal(datos, [], [], C)["nivel"], AMARILLO)

    def test_evento_con_pocos_datos(self):
        self.assertEqual(triaje_semanal({}, [], [{"grave":True}], C)["nivel"], ROJO)

    def test_semana_plana_es_verde(self):
        self.assertEqual(nivel(serie([100] * 4 * 24 * 7)), VERDE)

    def test_hipoglucemia_grave_es_roja(self):
        v = [100] * 400 + [50] * 6 + [100] * 200          # 90 min por debajo de 54
        self.assertEqual(nivel(serie(v)), ROJO)

    def test_margen_de_ruido_marca_roja_un_minimo_de_57(self):
        v = [100] * 400 + [57] * 4 + [100] * 200
        d = serie(v)
        con_margen = triaje_semanal(picos.metricas_tir(d, C), [], picos.detectar_hipos(d, C), C)["nivel"]
        exacto = triaje_semanal(picos.metricas_tir(d, C), [], picos.detectar_hipos(d, C), C, margen=0)["nivel"]
        self.assertEqual(con_margen, ROJO)
        self.assertNotEqual(exacto, ROJO)

    def test_pocos_datos_exige_humano(self):
        self.assertEqual(nivel(serie([100] * 4 * 24 * 2)), AMARILLO)   # 2 dias

    def test_tiempo_en_rango_bajo_es_amarillo(self):
        v = ([100] * 40 + [200] * 20) * 11                  # ~33 % del tiempo sobre 180, sin pasar de 250
        self.assertEqual(nivel(serie(v)), AMARILLO)


class TestBancoPruebas(unittest.TestCase):
    def test_reproducible_con_semilla(self):
        a, b = bp.ejecutar(20, 5), bp.ejecutar(20, 5)
        self.assertEqual(a["deteccion"], b["deteccion"])

    def test_deteccion_y_triaje_minimos(self):
        r = bp.ejecutar(80, 7)
        self.assertGreater(r["deteccion"]["precision"], 0.8)
        self.assertGreater(r["deteccion"]["recall"], 0.85)
        self.assertLessEqual(r["triaje"]["rojo_clasificado_verde"], 1)
        self.assertAlmostEqual(sum(r["triaje"]["reparto_con_ruido"].values()), 1.0, places=6)

    def test_evento_pregunta_menos_que_recordatorio_fijo(self):
        q = bp.ejecutar(60, 7)["preguntas_por_paciente_semana"]
        self.assertLess(q["evento_7_dias_max6"], q["recordatorio_fijo"])


if __name__ == "__main__":
    unittest.main()
