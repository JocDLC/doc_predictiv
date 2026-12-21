import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import run_laboratory_queue as lab
from laboratory_contracts import STATUS_APTO, STATUS_ENVIADO, STATUS_ERROR, STATUS_NO_ELEGIBLE
from laboratory_store import LaboratoryStore, STAGE_CLIC_RESERVADO, store_path_for

LEAD = {
    "lead_id": "00Q000000000001AAA",
    "engines": ["selenium"],
    "pais": "Argentina",
    "preferencia": "Vía WhatsApp",
}
CONFIG = {
    "browser": "edge",
    "profile_directory": "perfil",
    "debugger_address": "127.0.0.1:9222",
    "salesforce_url": "https://example.lightning.force.com",
    "timeouts": {"page_load_seconds": 5},
    "log_directory": "logs",
    "screenshot_directory": "screenshots",
    "lead_list_fields": {
        "pais": ["País"],
        "preferencia_contacto": ["Preferencia de contacto"],
    },
    "ui_output_directory": "ui_output",
    "queue_directory": "queues",
}


class FakeBrowser:
    engine = "selenium"

    def __init__(self, fields=None, clicks="clicked", toast=True, authenticated=True, opened=None, evidences=None):
        self.fields = fields or {}
        self.clicks = clicks
        self.toast = toast
        self.authenticated = authenticated
        self.opened = opened  # None => el lead abierto (identidad correcta)
        self.writes = []
        self.wa_clicks = 0
        self.armed = 0
        self.aborted = False
        self.reloads = 0
        self.related = {"state": "sin_lista"}  # fallback pestaña Relacionado
        self._evidences = list(evidences) if evidences else []

    def open_record(self, lead_id):
        self.lead_id = lead_id

    def is_authenticated(self):
        return self.authenticated

    def current_record_id(self):
        return self.opened if self.opened is not None else self.lead_id

    def field_text(self, labels):
        for label in labels:
            if label in self.fields:
                return self.fields[label]
        return ""

    def wait_field_text(self, labels, timeout):
        return self.field_text(labels)

    def whatsapp_button_present(self):
        return self.clicks != "sin_boton"

    def write_and_save_field(self, labels, display, text, timeout):
        self.writes.append(text)
        self.fields[labels[0]] = text

    def reload(self, timeout):
        self.reloads += 1

    def click_whatsapp(self):
        self.wa_clicks += 1
        return self.clicks

    def whatsapp_toast(self, timeout):
        return self.toast

    def arm_whatsapp_observation(self):
        self.armed += 1
        return {"armed": True, "baseline": []}

    def guarded_click_whatsapp(self, expected_lead_id):
        self.wa_clicks += 1
        if expected_lead_id != self.lead_id:
            return "id_mismatch"
        return self.clicks

    def collect_whatsapp_evidence(self, timeout):
        self.toast_timeouts = getattr(self, "toast_timeouts", [])
        self.toast_timeouts.append(timeout)
        if self._evidences:
            return self._evidences.pop(0)
        if self.toast:
            return {"outcome": "confirmado", "reason": "toast_positivo", "events": [{"norm": "enviado"}]}
        return {"outcome": "no_confirmado", "reason": "sin_senal", "events": []}

    def dispose_whatsapp_observation(self):
        pass

    def whatsapp_related_confirmation(self, timeout):
        # Lista congelada: una lista de dicts se consume por sondeo y la
        # última respuesta se repite — el relato "sin_lista" por defecto.
        if isinstance(self.related, list):
            return self.related.pop(0) if self.related else {"state": "sin_lista"}
        return self.related

    def close_whatsapp_toast(self):
        pass

    def release(self):
        pass

    def abort(self):
        self.aborted = True


def ar_fields(pais="Argentina", pref="Vía WhatsApp", otra=""):
    # país/preferencia ya vienen en la cola (BD); la ficha solo aporta
    # Otra información. Los args se conservan para claridad en los tests.
    return {"otra información": otra}


def tmp_store(tmp):
    return LaboratoryStore(store_path_for(Path(tmp) / "ui_output"))


class VerifyLeadTests(unittest.TestCase):
    def test_apto_returns_next_attempt_line(self):
        browser = FakeBrowser(ar_fields(otra="1 INT Llamada 01/01/2026 10:00"))
        outcome = lab.verify_lead(browser, LEAD, CONFIG)
        self.assertEqual(outcome["status"], STATUS_APTO)
        self.assertTrue(outcome["attempt_line"].startswith("2 INT Se envía WhatsApp "))

    def test_no_elegible_filters_pais_and_preferencia(self):
        browser = FakeBrowser(ar_fields())
        lead_colombia = {**LEAD, "pais": "Colombia"}
        self.assertEqual(
            lab.verify_lead(browser, lead_colombia, CONFIG)["status"],
            STATUS_NO_ELEGIBLE,
        )
        lead_llamada = {**LEAD, "preferencia": "Llamada"}
        self.assertEqual(
            lab.verify_lead(browser, lead_llamada, CONFIG)["status"],
            STATUS_NO_ELEGIBLE,
        )
        # El lead no elegible ni siquiera abre la ficha.
        self.assertFalse(hasattr(browser, "lead_id"))

    def test_pais_vacio_se_interpreta_argentina(self):
        browser = FakeBrowser(ar_fields())
        lead_sin_pais = {k: v for k, v in LEAD.items() if k != "pais"}
        outcome = lab.verify_lead(browser, lead_sin_pais, CONFIG)
        self.assertEqual(outcome["status"], STATUS_APTO)

    def test_preferencia_vacia_elegible_solo_con_opcion(self):
        lead_vacio = {**LEAD, "preferencia": ""}
        browser = FakeBrowser(ar_fields())
        outcome = lab.verify_lead(
            browser, lead_vacio, CONFIG, permitir_sin_preferencia=True
        )
        self.assertEqual(outcome["status"], STATUS_APTO)
        # Sin la opción el vacío sigue bloqueado y ni abre la ficha.
        browser_sin_opcion = FakeBrowser(ar_fields())
        outcome = lab.verify_lead(browser_sin_opcion, lead_vacio, CONFIG)
        self.assertEqual(outcome["status"], STATUS_NO_ELEGIBLE)
        self.assertFalse(hasattr(browser_sin_opcion, "lead_id"))

    def test_preferencia_no_whatsapp_sigue_bloqueada_con_opcion(self):
        # La opción solo habilita el campo vacío: "Llamada" sigue fuera.
        lead_llamada = {**LEAD, "preferencia": "Llamada"}
        browser = FakeBrowser(ar_fields())
        outcome = lab.verify_lead(
            browser, lead_llamada, CONFIG, permitir_sin_preferencia=True
        )
        self.assertEqual(outcome["status"], STATUS_NO_ELEGIBLE)
        self.assertFalse(hasattr(browser, "lead_id"))

    def test_preferencia_placeholder_elegible_con_opcion(self):
        # El parser deja "-" como placeholder de celda vacía: con la opción
        # habilitada vale igual que el vacío real.
        for placeholder in ("-", "--", " - ", ""):
            lead_vacio = {**LEAD, "preferencia": placeholder}
            browser = FakeBrowser(ar_fields())
            outcome = lab.verify_lead(
                browser, lead_vacio, CONFIG, permitir_sin_preferencia=True
            )
            self.assertEqual(outcome["status"], STATUS_APTO, placeholder)
        # Sin la opción el placeholder sigue bloqueado.
        browser_sin_opcion = FakeBrowser(ar_fields())
        outcome = lab.verify_lead(
            browser_sin_opcion, {**LEAD, "preferencia": "-"}, CONFIG
        )
        self.assertEqual(outcome["status"], STATUS_NO_ELEGIBLE)


class SendForLeadTests(unittest.TestCase):
    def test_send_preferencia_vacia_envia_con_opcion(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields())
            outcome = lab.send_for_lead(
                browser,
                {**LEAD, "preferencia": ""},
                CONFIG,
                store,
                "camp",
                permitir_sin_preferencia=True,
            )
            self.assertEqual(outcome["status"], STATUS_ENVIADO)
            self.assertEqual(browser.wa_clicks, 1)

    def test_documents_history_and_sends(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(otra="3 INT Contacto previo"))
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], STATUS_ENVIADO)
            self.assertEqual(browser.wa_clicks, 1)
            written = browser.writes[0]
            self.assertIn("3 INT Contacto previo", written)
            self.assertTrue(
                written.rstrip().endswith(
                    "INT Se envía WhatsApp " + written.rsplit(" ", 2)[-2] + " " + written.rsplit(" ", 1)[-1]
                )
            )
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "confirmado")
            self.assertEqual(op["next_int"], 4)

    def test_no_toast_blocks_retry_forever(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
            blocked, _ = store.is_blocked("camp", LEAD["lead_id"])
            self.assertTrue(blocked)
            # Reanudar: el lead bloqueado sigue bloqueado tras releer el diario.
            blocked2, reason = store.is_blocked("camp", LEAD["lead_id"])
            self.assertTrue(blocked2)

    def test_related_fallback_confirms_when_toast_missing(self):
        """Sin toast, una fila fresca en "Lead Whatsapp Details" (pestaña
        Relacionado) confirma el envío — evidencia objetiva de Salesforce."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            browser.related = {
                "state": "confirmado",
                "row": ["a4n000001", "Jose", "5/12/2026 10:00", "Waiting Whatsapp Confirmation"],
            }
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], STATUS_ENVIADO)
            self.assertEqual(browser.wa_clicks, 1)
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "confirmado")
            self.assertIn("related", op.get("evidence") or {})

    def test_related_fallback_sin_lista_sigue_no_confirmado(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            browser.related = {"state": "sin_lista"}
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "no_confirmado")
            self.assertIn("related", op.get("evidence") or {})

    def test_click_reservado_crash_is_indeterminate(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            store.begin_operation("camp", LEAD["lead_id"], "selenium", 1, "1 INT Se envía WhatsApp 17/11/2026 09:00")
            store.advance("camp", LEAD["lead_id"], STAGE_CLIC_RESERVADO)
            blocked, reason = store.is_blocked("camp", LEAD["lead_id"])
            self.assertTrue(blocked)
            self.assertEqual(reason, "indeterminado")

    def test_verification_failure_blocks_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)

            class FailVerify(FakeBrowser):
                def write_and_save_field(self, labels, display, text, timeout):
                    # Simula un save que Salesforce nunca confirma en UI.
                    self.writes.append(text)

            config = {**CONFIG, "timeouts": {"page_load_seconds": 5, "save_verify_seconds": 0}}
            browser = FailVerify(ar_fields())
            outcome = lab.send_for_lead(browser, LEAD, config, store, "camp")
            self.assertEqual(outcome["status"], "error_documentacion")
            self.assertEqual(browser.wa_clicks, 0)  # nunca envía sin doc confirmada

    def test_missing_identity_blocks_before_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), opened="")
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "bloqueado")
            self.assertIn("id_invalido", outcome["detail"])
            self.assertEqual(browser.wa_clicks, 0)
            self.assertEqual(browser.writes, [])

    def test_wrong_identity_blocks_before_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), opened="00Q000000000099AAA")
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "bloqueado")
            self.assertEqual(browser.wa_clicks, 0)

    def test_expired_session_blocks_before_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), authenticated=False)
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "bloqueado")
            self.assertIn("sesion", outcome["detail"])
            self.assertEqual(browser.wa_clicks, 0)

    def test_verify_blocks_on_empty_identity(self):
        browser = FakeBrowser(ar_fields(), opened="")
        outcome = lab.verify_lead(browser, LEAD, CONFIG)
        self.assertEqual(outcome["status"], "bloqueado")

    def test_evidence_and_reservation_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields())
            lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            op = store.get_operation("camp", LEAD["lead_id"])
            evidence = json.loads(op["evidence"])
            self.assertEqual(evidence["confirmation"]["outcome"], "confirmado")
            self.assertEqual(evidence["click"], "clicked")
            self.assertEqual(evidence["expected_lead_id"], LEAD["lead_id"])
            reservation = store.reservation_for(LEAD["lead_id"])
            self.assertIsNotNone(reservation)
            self.assertEqual(reservation["state"], "confirmado")

    def test_reservation_blocks_other_campaigns(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            lab.send_for_lead(browser, LEAD, CONFIG, store, "camp1")
            # Otra campaña/importación del mismo lead: la reserva bloquea.
            blocked, reason = store.is_blocked("camp2", LEAD["lead_id"])
            self.assertTrue(blocked)
            self.assertIn("reserva:", reason)

    def test_guarded_click_failure_is_indeterminate(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), clicks="cubierto")
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "documentado_wa_error")
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "indeterminado")
            self.assertEqual(op["review_reason"], "cubierto")


class SendRetryLadderTests(unittest.TestCase):
    """Escalera de confirmación: toast → Relacionado → recarga + Relacionado
    → un solo reintento. La recarga rompe la lista congelada (ventana del
    bot sin repintar) y la doble ausencia habilita un reenvío sin riesgo de
    duplicar el mensaje."""

    def test_related_congelada_confirma_tras_recarga(self):
        """La pestaña Relacionado puede quedar con el contenido de antes del
        envío: tras recargar la página y releerla, la fila fresca prueba el
        envío — no se reenvía nada."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            browser.related = [
                {"state": "sin_lista"},
                {
                    "state": "confirmado",
                    "row": ["a4n", "Jose", "17/12/2026 11:00", "Waiting Whatsapp Confirmation"],
                },
            ]
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], STATUS_ENVIADO)
            self.assertEqual(browser.reloads, 1)
            self.assertEqual(browser.wa_clicks, 1)
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "confirmado")
            self.assertIn("related_post_recarga", op.get("evidence") or {})

    def test_doble_ausencia_dispara_un_solo_reintento(self):
        """Sin toast ni fila ni tras recargar: el envío se reintenta UNA vez
        y el segundo intento confirma por toast."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(
                ar_fields(),
                evidences=[
                    {"outcome": "no_confirmado", "reason": "sin_senal", "events": []},
                    {"outcome": "confirmado", "reason": "toast_positivo", "events": [{"norm": "enviado"}]},
                ],
            )
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], STATUS_ENVIADO)
            self.assertEqual(browser.reloads, 1)
            self.assertEqual(browser.wa_clicks, 2)
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "confirmado")
            self.assertIn("reintento", op.get("evidence") or {})

    def test_reintento_fallido_es_terminal_sin_tercer_clic(self):
        """Doble silencio también en el reintento → terminal no_confirmado:
        nunca un tercer clic a ciegas."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields(), toast=False)
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
            self.assertEqual(browser.wa_clicks, 2)
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "no_confirmado")
            blocked, _ = store.is_blocked("camp", LEAD["lead_id"])
            self.assertTrue(blocked)

    def test_indeterminado_no_reintenta(self):
        """Señales contradictorias: el re-chequeo post-recarga puede
        confirmar, pero un 'indeterminado' jamás dispara un reenvío."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(
                ar_fields(),
                evidences=[
                    {"outcome": "indeterminado", "reason": "senales_contradictorias", "events": []}
                ],
            )
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
            self.assertEqual(browser.wa_clicks, 1)
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "indeterminado")

    def test_reintento_releva_identidad_antes_del_clic(self):
        """Si la recarga dejó otra ficha activa, el reintento no clickea:
        queda indeterminado, jamás un envío en el registro equivocado."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)

            class SwapOnReload(FakeBrowser):
                def reload(self, timeout):
                    super().reload(timeout)
                    self.opened = "00Q000000000099AAA"

            browser = SwapOnReload(ar_fields(), toast=False)
            outcome = lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(browser.wa_clicks, 1)
            self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
            op = store.get_operation("camp", LEAD["lead_id"])
            self.assertEqual(op["send_status"], "indeterminado")

    def test_presupuesto_toast_no_supera_15s(self):
        """La latencia real del toast medía hasta ~11s y la escalera
        (Relacionado → recarga → reintento) revalida lo que el toast no
        alcance: esperar 45s solo quemaba ~30s extra por fallo real."""
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields())
            lab.send_for_lead(browser, LEAD, CONFIG, store, "camp")
            self.assertEqual(browser.toast_timeouts, [15])


class AuditLeadTests(unittest.TestCase):
    def _store_with_op(self, tmp, field="1 INT Se envía WhatsApp 17/11/2026 09:00"):
        store = tmp_store(tmp)
        store.begin_operation("camp", LEAD["lead_id"], "selenium", 1, field)
        return store

    def test_audit_ok_single_occurrence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store_with_op(tmp)
            browser = FakeBrowser(ar_fields(otra="1 INT Se envía WhatsApp 17/11/2026 09:00"))
            outcome = lab.audit_lead(browser, LEAD, CONFIG, store)
            self.assertEqual(outcome["status"], "auditada")

    def test_audit_discrepancia_double_occurrence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store_with_op(tmp)
            browser = FakeBrowser(
                ar_fields(otra="1 INT Se envía WhatsApp 17/11/2026 09:00\n1 INT Se envía WhatsApp 17/11/2026 09:00")
            )
            outcome = lab.audit_lead(browser, LEAD, CONFIG, store)
            self.assertEqual(outcome["status"], "audit_discrepancia")
            self.assertIn("ocurrencias:2", outcome["detail"])

    def test_audit_sin_reserva(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = tmp_store(tmp)
            browser = FakeBrowser(ar_fields())
            outcome = lab.audit_lead(browser, LEAD, CONFIG, store)
            self.assertEqual(outcome["status"], "audit_sin_reserva")

    def test_audit_wrong_identity_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store_with_op(tmp)
            browser = FakeBrowser(ar_fields(), opened="00Q000000000099AAA")
            outcome = lab.audit_lead(browser, LEAD, CONFIG, store)
            self.assertEqual(outcome["status"], "bloqueado")


class RunQueueTests(unittest.TestCase):
    def test_prueba_mode_writes_nothing_and_real_resumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            queues = tmp_path / "queues"
            queues.mkdir()
            queue_path = queues / "lab.json"
            queue_path.write_text(
                json.dumps(
                    {
                        "operation": "laboratorio_whatsapp",
                        "mode": "prueba",
                        "engine": "selenium",
                        "campaign_id": "camp_x",
                        "leads": [{"lead_id": "00Q000000000001AAA", "preferencia": "Vía WhatsApp"}],
                    }
                ),
                encoding="utf-8",
            )
            results_path = queues / "res.jsonl"
            metrics_path = queues / "met.json"
            browser = FakeBrowser(ar_fields())
            output = io.StringIO()
            with (
                patch.object(
                    lab,
                    "load_config",
                    return_value={
                        **CONFIG,
                        "queue_directory": str(queues),
                        "ui_output_directory": str(tmp_path / "ui_output"),
                    },
                ),
                patch.object(lab, "make_browser", return_value=browser),
                patch.object(lab, "create_logger", return_value=__import__("logging").getLogger("t")),
                redirect_stdout(output),
            ):
                code = lab.run_queue(str(queue_path), "run_test", results_path, metrics_path)
            self.assertEqual(code, 0)
            entries = lab.read_results(results_path)
            self.assertEqual(entries[0]["status"], STATUS_APTO)
            self.assertEqual(browser.wa_clicks, 0)
            self.assertEqual(browser.writes, [])
            self.assertTrue(metrics_path.exists())
            # El resumen de consola y las métricas reportan el tiempo total.
            self.assertIn("Tiempo total:", output.getvalue())
            self.assertIn(
                "cycle_elapsed_seconds",
                json.loads(metrics_path.read_text(encoding="utf-8")),
            )


class HangingBrowser(FakeBrowser):
    """Simula el hang del daemon: open_record no vuelve hasta que el
    watchdog aborta (en producción, la llamada CLI es asesinada por árbol)."""

    def open_record(self, lead_id):
        while not self.aborted:
            time.sleep(0.02)
        raise TimeoutError("sesión abortada por el watchdog")


class LeadWatchdogTests(unittest.TestCase):
    def _write_queue(self, queues, leads):
        queue_path = queues / "lab.json"
        queue_path.write_text(
            json.dumps(
                {
                    "operation": "laboratorio_whatsapp",
                    "mode": "prueba",
                    "engine": "selenium",
                    "campaign_id": "camp_watchdog",
                    "leads": leads,
                }
            ),
            encoding="utf-8",
        )
        return queue_path

    def test_lead_timeout_marks_error_and_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            queues = tmp_path / "queues"
            queues.mkdir()
            leads = [
                {"lead_id": "00Q000000000001AAA", "preferencia": "Vía WhatsApp"},
                {"lead_id": "00Q000000000002AAA", "preferencia": "Vía WhatsApp"},
            ]
            queue_path = self._write_queue(queues, leads)
            results_path = queues / "res.jsonl"
            metrics_path = queues / "met.json"
            hanging = HangingBrowser(ar_fields())
            healthy = FakeBrowser(ar_fields())
            with (
                patch.object(
                    lab,
                    "load_config",
                    return_value={
                        **CONFIG,
                        "queue_directory": str(queues),
                        "ui_output_directory": str(tmp_path / "ui_output"),
                    },
                ),
                patch.object(lab, "lead_timeout_seconds", return_value=0.5),
                patch.object(lab, "make_browser", side_effect=[hanging, healthy]),
                patch.object(lab, "create_logger", return_value=__import__("logging").getLogger("t")),
                redirect_stdout(io.StringIO()),
            ):
                code = lab.run_queue(str(queue_path), "run_wd", results_path, metrics_path)

            self.assertEqual(code, 0)
            entries = lab.read_results(results_path)
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["status"], STATUS_ERROR)
            self.assertTrue(entries[0]["detail"].startswith("timeout:"))
            self.assertTrue(hanging.aborted)
            # El engine abortado se descarta: el segundo lead usa uno nuevo.
            self.assertEqual(entries[1]["status"], STATUS_APTO)

    def test_progress_file_records_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            queues = tmp_path / "queues"
            queues.mkdir()
            queue_path = self._write_queue(queues, [{"lead_id": "00Q000000000001AAA", "preferencia": "Vía WhatsApp"}])
            results_path = queues / "res.jsonl"
            metrics_path = queues / "met.json"
            browser = FakeBrowser(ar_fields())
            with (
                patch.object(
                    lab,
                    "load_config",
                    return_value={
                        **CONFIG,
                        "queue_directory": str(queues),
                        "ui_output_directory": str(tmp_path / "ui_output"),
                    },
                ),
                patch.object(lab, "make_browser", return_value=browser),
                patch.object(lab, "create_logger", return_value=__import__("logging").getLogger("t")),
                redirect_stdout(io.StringIO()),
            ):
                lab.run_queue(str(queue_path), "run_hb", results_path, metrics_path)

            progress_path = lab.progress_path_for(results_path)
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
            self.assertEqual(progress["run_id"], "run_hb")
            self.assertEqual(progress["state"], "completado")
            self.assertTrue(progress["updated_at"])
            # lead_id viaja enmascarado en el heartbeat, nunca crudo.
            self.assertNotIn("00Q000000000001AAA", progress["lead_id"])


if __name__ == "__main__":
    unittest.main()
