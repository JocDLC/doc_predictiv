"""Store JSONL del historial del monitor: append best-effort, lectura por
rango tolerante a líneas rotas y agregados para la API."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from monitor_history import aggregate, append_event, iter_events, make_origen


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class AppendIterTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "monitor_history"

    def test_append_crea_jsonl_del_dia_con_contrato(self):
        event = append_event(self.dir, "power", origen=make_origen("Ana", "1.6.1"), estado="on", motivo="toggle")
        self.assertIsNotNone(event)
        self.assertEqual(event["schema_version"], 1)
        self.assertEqual(event["tipo"], "power")
        self.assertEqual(event["origen"]["usuario"], "Ana")
        self.assertEqual(event["origen"]["equipo"], __import__("socket").gethostname())
        files = list(self.dir.glob("monitor_*.jsonl"))
        self.assertEqual(len(files), 1)
        loaded = json.loads(files[0].read_text(encoding="utf-8").strip())
        self.assertEqual(loaded["estado"], "on")

    def test_append_best_effort_devuelve_none_sin_romper(self):
        with patch("pathlib.Path.open", side_effect=OSError("disco lleno")):
            self.assertIsNone(append_event(self.dir, "cycle", ok=True))
        # Y tampoco rompe sobre un directorio imposible.
        self.assertIsNone(append_event(Path(r"Z:\inexistente\x"), "cycle"))

    def test_iter_omite_lineas_rotas_y_filtra_rango(self):
        _write(
            self.dir / "monitor_20261130.jsonl",
            [
                json.dumps({"tipo": "cycle", "at": "2026-11-30T10:00:00+00:00", "ok": True}),
                "{linea rota",
                json.dumps({"tipo": "lead", "at": "2026-11-30T10:01:00+00:00", "status": "tomado"}),
            ],
        )
        _write(
            self.dir / "monitor_20261201.jsonl",
            [json.dumps({"tipo": "cycle", "at": "2026-12-01T10:00:00+00:00", "ok": True})],
        )
        todos = list(iter_events(self.dir))
        self.assertEqual(len(todos), 3)
        solo_30 = list(iter_events(self.dir, desde="2026-11-30", hasta="2026-11-30"))
        self.assertEqual(len(solo_30), 2)
        self.assertEqual(list(iter_events(self.dir, desde="2026-12-05")), [])

    def test_iter_sin_directorio_devuelve_vacio(self):
        self.assertEqual(list(iter_events(self.dir)), [])


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "monitor_history"

    def _seed(self):
        lines = [
            {"tipo": "power", "at": "2026-11-30T10:00:00+00:00", "estado": "on", "motivo": "toggle"},
            {"tipo": "power", "at": "2026-11-30T12:00:00+00:00", "estado": "off", "motivo": "toggle"},
            {
                "tipo": "cycle",
                "at": "2026-11-30T10:02:00+00:00",
                "ok": True,
                "en_franja": True,
                "dur_s": 12.0,
                "bandejas": [{"bandeja": "AR", "rows": 30, "sin_asignar": 2}],
            },
            {
                "tipo": "cycle",
                "at": "2026-11-30T10:04:00+00:00",
                "ok": True,
                "en_franja": True,
                "dur_s": 9.0,
                "bandejas": [{"bandeja": "AR", "rows": 30, "sin_asignar": 0}],
            },
            {
                "tipo": "cycle",
                "at": "2026-11-30T10:06:00+00:00",
                "ok": False,
                "en_franja": True,
                "error": "TimeoutException",
            },
            {
                "tipo": "lead",
                "at": "2026-11-30T10:03:00+00:00",
                "lead_id": "00Q1",
                "bandeja": "AR",
                "status": "tomado",
                "created_at": "2026-11-30T09:50:00",
                "latencia_s": 780.0,
            },
            {
                "tipo": "lead",
                "at": "2026-11-30T10:05:00+00:00",
                "lead_id": "00Q2",
                "bandeja": "AR",
                "status": "detectado",
                "created_at": "2026-11-30T10:04:00",
            },
            {
                "tipo": "error",
                "at": "2026-11-30T10:06:00+00:00",
                "clase": "TimeoutException",
                "bandeja": "AR",
                "mensaje": "x",
            },
        ]
        _write(self.dir / "monitor_20261130.jsonl", [json.dumps(e) for e in lines])

    def test_agregados_basicos(self):
        self._seed()
        out = aggregate(self.dir, desde="2026-11-30", hasta="2026-11-30")
        self.assertEqual(out["uptime_seconds"], 2 * 3600)  # on 10:00 → off 12:00
        self.assertEqual(out["ciclos"], {"ok": 2, "error": 1})
        self.assertEqual(out["leads"]["total"], 2)
        self.assertEqual(out["leads"]["tomados"], 1)
        self.assertEqual(out["leads"]["por_estado"], {"tomado": 1, "detectado": 1})
        self.assertEqual(out["latencia_s"]["mediana"], 780.0)
        self.assertEqual(out["errores"]["por_tipo"], {"TimeoutException": 1})
        self.assertEqual(len(out["errores"]["ultimos"]), 1)
        self.assertEqual(out["dias"]["2026-11-30"]["uptime_s"], 7200.0)
        self.assertEqual(out["dias"]["2026-11-30"]["tomados"], 1)
        self.assertEqual(out["dias"]["2026-11-30"]["ciclos_ok"], 2)
        self.assertEqual(out["dias"]["2026-11-30"]["errores"], 1)
        # uptime en franja: tramo 10:02→10:04 + 1 intervalo de 120s = 240s
        self.assertEqual(out["uptime_franja_seconds"], 240)

    def test_heatmap_por_dia_y_hora_de_creacion(self):
        self._seed()
        out = aggregate(self.dir)
        # 2026-11-30 es lunes (weekday 0); created 09:50 y 10:04.
        self.assertEqual(out["heatmap"]["0:09"]["entrantes"], 1)
        self.assertEqual(out["heatmap"]["0:10"]["entrantes"], 1)
        self.assertEqual(out["heatmap"]["0:09"]["tomados"], 1)
        self.assertEqual(out["heatmap"]["0:10"]["tomados"], 0)

    def test_power_on_sin_off_cuenta_hasta_ahora(self):
        _write(
            self.dir / "monitor_20261130.jsonl",
            [json.dumps({"tipo": "power", "at": "2026-11-30T10:00:00+00:00", "estado": "on"})],
        )
        out = aggregate(self.dir)
        self.assertGreater(out["uptime_seconds"], 0)

    def test_rango_vacio_devuelve_ceros(self):
        out = aggregate(self.dir, desde="2026-01-01", hasta="2026-01-02")
        self.assertEqual(out["leads"]["total"], 0)
        self.assertEqual(out["uptime_seconds"], 0)
        self.assertIsNone(out["latencia_s"]["mediana"])


if __name__ == "__main__":
    unittest.main()
