import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from laboratory_contracts import (
    LAB_OPERATION,
    LEAD_TIMEOUT_SECONDS,
    argentina_now,
    build_queue,
    canonical_lead_id,
    is_argentina,
    is_progress_stale,
    lead_timeout_seconds,
    progress_path_for,
    validate_laboratory_queue,
    wants_whatsapp,
    whatsapp_attempt_line,
)

LEAD = {"lead_id": "00Q000000000001AAA"}


class ContractTests(unittest.TestCase):
    def test_validates_basic_queue(self):
        queue = validate_laboratory_queue(
            {
                "operation": LAB_OPERATION,
                "mode": "prueba",
                "engine": "agent_browser",
                "campaign_id": "lab_x",
                "leads": [LEAD],
            }
        )
        self.assertEqual(queue["mode"], "prueba")
        self.assertEqual(queue["engine"], "agent_browser")
        self.assertEqual(queue["leads"][0]["engines"], ["agent_browser"])

    def test_comparacion_only_in_prueba(self):
        with self.assertRaises(ValueError):
            validate_laboratory_queue(
                {
                    "operation": LAB_OPERATION,
                    "mode": "real",
                    "engine": "comparacion",
                    "leads": [LEAD],
                }
            )
        queue = validate_laboratory_queue(
            {
                "operation": LAB_OPERATION,
                "mode": "prueba",
                "engine": "comparacion",
                "leads": [LEAD],
            }
        )
        self.assertEqual(queue["leads"][0]["engines"], ["selenium", "agent_browser"])

    def test_rejects_duplicates_bad_ids_and_empty(self):
        with self.assertRaises(ValueError):
            validate_laboratory_queue({"operation": LAB_OPERATION, "leads": [LEAD, LEAD]})
        with self.assertRaises(ValueError):
            validate_laboratory_queue({"operation": LAB_OPERATION, "leads": []})
        with self.assertRaises(ValueError):
            validate_laboratory_queue({"operation": LAB_OPERATION, "leads": [{"lead_id": "123"}]})
        with self.assertRaises(ValueError):
            validate_laboratory_queue({"operation": "otra", "leads": [LEAD]})

    def test_canonical_lead_id(self):
        self.assertEqual(canonical_lead_id(" 00Q000000000001AAA "), "00Q000000000001AAA")
        self.assertEqual(canonical_lead_id("00Q000000000001"), "00Q000000000001")
        with self.assertRaises(ValueError):
            canonical_lead_id("abc")

    def test_permitir_sin_preferencia_viaja_por_el_contrato(self):
        queue = validate_laboratory_queue(
            {
                "operation": LAB_OPERATION,
                "mode": "prueba",
                "engine": "selenium",
                "leads": [LEAD],
                "permitir_sin_preferencia": True,
            }
        )
        self.assertTrue(queue["permitir_sin_preferencia"])

    def test_permitir_sin_preferencia_default_apagado(self):
        queue = validate_laboratory_queue(
            {
                "operation": LAB_OPERATION,
                "mode": "prueba",
                "engine": "selenium",
                "leads": [LEAD],
            }
        )
        self.assertFalse(queue["permitir_sin_preferencia"])

    def test_country_and_preference_matching(self):
        self.assertTrue(is_argentina("Argentina"))
        self.assertTrue(is_argentina("argentina "))
        self.assertFalse(is_argentina("Colombia"))
        self.assertTrue(wants_whatsapp("Vía WhatsApp"))
        self.assertTrue(wants_whatsapp("WHATSAPP"))
        self.assertFalse(wants_whatsapp("Llamada"))
        self.assertFalse(wants_whatsapp(""))

    def test_attempt_line_format_and_argentina_time(self):
        # 2026-11-17 12:00 UTC → 09:00 Argentina (UTC-3).
        line = whatsapp_attempt_line(3, datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(line, "3 INT Se envía WhatsApp 17/11/2026 09:00")
        self.assertEqual(argentina_now(datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc)).hour, 23)
        with self.assertRaises(ValueError):
            whatsapp_attempt_line(0)

    def test_build_queue_roundtrip(self):
        queue = build_queue(
            [{"lead_id": "00Q000000000001AAA", "nombre": "Ana"}],
            mode="real",
            engine="selenium",
            campaign_id="lab_test",
        )
        self.assertEqual(queue["leads"][0]["nombre"], "Ana")
        self.assertEqual(queue["batch_size"], 10)


if __name__ == "__main__":
    unittest.main()


class AuditAndComparisonTests(unittest.TestCase):
    def test_auditoria_mode_accepted(self):
        queue = build_queue(
            [{"lead_id": "00Q000000000001AAA"}],
            mode="auditoria",
            engine="agent_browser",
            campaign_id="audit",
        )
        self.assertEqual(queue["mode"], "auditoria")

    def test_comparacion_alternates_engine_order(self):
        queue = build_queue(
            [{"lead_id": "00Q000000000001AAA"}, {"lead_id": "00Q000000000002AAA"}],
            mode="prueba",
            engine="comparacion",
            campaign_id="lab",
        )
        self.assertEqual(queue["leads"][0]["engines"], ["selenium", "agent_browser"])
        self.assertEqual(queue["leads"][1]["engines"], ["agent_browser", "selenium"])


class WatchdogContractTests(unittest.TestCase):
    def test_lead_timeout_seconds_defaults_and_overrides(self):
        self.assertEqual(lead_timeout_seconds({}), LEAD_TIMEOUT_SECONDS)
        self.assertEqual(lead_timeout_seconds({"laboratory": {"lead_timeout_seconds": 120}}), 120)
        # Valores inválidos caen al default, nunca a cero (mataría todo lead).
        self.assertEqual(lead_timeout_seconds({"laboratory": {"lead_timeout_seconds": -5}}), LEAD_TIMEOUT_SECONDS)
        self.assertEqual(lead_timeout_seconds({"laboratory": {"lead_timeout_seconds": "x"}}), LEAD_TIMEOUT_SECONDS)

    def test_progress_path_for_derives_name(self):
        path = progress_path_for(Path("queues/cola_laboratorio_activa.resultado.json"))
        self.assertEqual(path.name, "cola_laboratorio_activa.progreso.json")
        path = progress_path_for(Path("queues/otro.json"))
        self.assertEqual(path.name, "otro.json.progreso.json")

    def test_is_progress_stale(self):
        fresh = datetime.now(timezone.utc).isoformat()
        old = (datetime.now(timezone.utc) - timedelta(seconds=999)).isoformat()
        self.assertFalse(is_progress_stale(fresh, timeout_seconds=600))
        self.assertTrue(is_progress_stale(old, timeout_seconds=600))
        self.assertTrue(is_progress_stale(""))
        self.assertTrue(is_progress_stale(None))
