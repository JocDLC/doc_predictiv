"""Fallback de confirmación WhatsApp por la pestaña Relacionado.

El toast verde puede perderse (shadow DOM, contexto no observado); la
fila fresca en la lista "Lead Whatsapp Details" prueba el envío.
"""

import unittest
from datetime import datetime
from unittest.mock import patch

import whatsapp_related
from whatsapp_related import (
    related_row_confirms,
    confirm_whatsapp_by_related,
)


def fresh_row(status="Waiting Whatsapp Confirmation"):
    sent = datetime.now().strftime("%d/%m/%Y %H:%M")
    return ["a4n000001", "Jose Manuel de la Colina", sent, status]


class RelatedRowConfirmsTests(unittest.TestCase):
    def test_waiting_status_confirms(self):
        self.assertTrue(related_row_confirms(fresh_row()))

    def test_waiting_status_without_date_confirms(self):
        # Sin fecha parseable vale el estado solo (regla: fila = enviado).
        self.assertTrue(related_row_confirms(["a4n000001", "Jose", "Waiting Whatsapp Confirmation"]))

    def test_stale_row_does_not_confirm(self):
        self.assertFalse(
            related_row_confirms(["a4n000001", "Jose", "5/12/2020 10:00", "Waiting Whatsapp Confirmation"])
        )

    def test_negative_status_rejected(self):
        self.assertFalse(related_row_confirms(fresh_row("Failed to send")))
        self.assertFalse(related_row_confirms(["a4n000001", "Jose", "No enviado"]))

    def test_row_without_send_status_rejected(self):
        self.assertFalse(related_row_confirms(["a4n000001", "Jose", "5/12/2026 10:00", "Lead hijo"]))

    def test_us_date_format_confirms(self):
        sent = datetime.now().strftime("%m/%d/%Y, %I:%M %p")
        self.assertTrue(related_row_confirms(["a4n000001", "Jose", sent, "Waiting Whatsapp Confirmation"]))


class ConfirmWhatsappByRelatedTests(unittest.TestCase):
    def evals(self, responses):
        calls = []

        def fake(body):
            calls.append(body)
            return responses.pop(0) if responses else None

        return fake, calls

    def test_confirms_on_fresh_row(self):
        fake, _ = self.evals(["clicked", {"rows": [{"cells": fresh_row()}]}])
        result = confirm_whatsapp_by_related(fake, timeout_seconds=5)
        self.assertEqual(result["state"], "confirmado")
        self.assertIn("Waiting Whatsapp Confirmation", result["row"])

    def test_ya_activo_tambien_prosigue(self):
        fake, _ = self.evals(["ya_activo", {"rows": [{"cells": fresh_row("Enviado")}]}])
        self.assertEqual(confirm_whatsapp_by_related(fake, timeout_seconds=5)["state"], "confirmado")

    def test_sin_tab(self):
        fake, _ = self.evals([None])
        self.assertEqual(confirm_whatsapp_by_related(fake, timeout_seconds=5)["state"], "sin_tab")

    def test_sin_lista(self):
        fake, _ = self.evals(["clicked", None, None])
        result = confirm_whatsapp_by_related(fake, timeout_seconds=0)
        self.assertEqual(result["state"], "sin_lista")

    def test_filas_sin_estado_fresco(self):
        fake, _ = self.evals(["clicked", {"rows": [{"cells": ["a", "b", "c"]}]}])
        result = confirm_whatsapp_by_related(fake, timeout_seconds=0.05, poll_seconds=0)
        self.assertEqual(result["state"], "sin_fila_fresca")
        self.assertTrue(result["rows"])

    def test_eval_error_es_outcome(self):
        def boom(_body):
            raise RuntimeError("boom")

        result = confirm_whatsapp_by_related(boom, timeout_seconds=5)
        self.assertEqual(result["state"], "error:RuntimeError")

    def test_fila_tardia_se_espera(self):
        # La fila puede aparecer unos segundos después del clic: sondea.
        fake, calls = self.evals(["clicked", None, {"rows": [{"cells": fresh_row()}]}])
        with patch.object(whatsapp_related.time, "sleep", lambda *_: None):
            result = confirm_whatsapp_by_related(fake, timeout_seconds=30, poll_seconds=0)
        self.assertEqual(result["state"], "confirmado")
        self.assertEqual(len(calls), 3)


class SendWhatsappFallbackTests(unittest.TestCase):
    def test_fallback_relacionado_confirma(self):
        from lead_monitor import SEND_WHATSAPP_CLICK_SCRIPT, send_whatsapp

        def fake_exec(_driver, script, *args):
            if "return waRelRowsPayload" in script:
                return {"rows": [{"cells": fresh_row()}]}
            if "return waRelTabClick" in script:
                return "clicked"
            if script is SEND_WHATSAPP_CLICK_SCRIPT:
                return "clicked"
            return "missing"  # toast nunca aparece

        with (
            patch("lead_monitor.execute_in_any_frame", side_effect=fake_exec),
            patch("lead_monitor.WA_TOAST_WAIT_SECONDS", 0.02),
            patch("lead_monitor.WA_RELATED_WAIT_SECONDS", 0.2),
            patch("lead_monitor.POLL_SECONDS", 0.01),
            patch("lead_monitor.time.sleep"),
        ):
            self.assertEqual(send_whatsapp(object()), "wa_ok_relacionado")

    def test_fallback_sin_evidencia_no_confirmado(self):
        from lead_monitor import SEND_WHATSAPP_CLICK_SCRIPT, send_whatsapp

        def fake_exec(_driver, script, *args):
            if "return waRelTabClick" in script:
                return None  # la pestaña Relacionado tampoco existe
            if script is SEND_WHATSAPP_CLICK_SCRIPT:
                return "clicked"
            return "missing"

        with (
            patch("lead_monitor.execute_in_any_frame", side_effect=fake_exec),
            patch("lead_monitor.WA_TOAST_WAIT_SECONDS", 0.02),
            patch("lead_monitor.WA_RELATED_WAIT_SECONDS", 0.2),
            patch("lead_monitor.POLL_SECONDS", 0.01),
            patch("lead_monitor.time.sleep"),
        ):
            self.assertEqual(send_whatsapp(object()), "wa_no_confirmado")


if __name__ == "__main__":
    unittest.main()
