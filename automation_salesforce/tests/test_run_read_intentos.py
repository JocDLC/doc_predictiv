import itertools
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import run_read_intentos_queue
from run_read_intentos_queue import read_one_lead, wait_field_ready

LEAD = {"lead_id": "00Q000000000001AAA"}
CONFIG = {
    "salesforce_url": "https://sf.example",
    "record_object_api_name": "Lead",
    "timeouts": {"page_load_seconds": 5, "authentication_seconds": 5},
}
FIELD_TEXT = (
    "1 INT Envío WhatsApp 14/11/2026 11:35\n"
    "2 INT Llamada no conecta 20/11/2026 17:32 1795213900.1122443\n"
    "3 INT TIMEOUTACW 23/11/2026 16:00 1795467620.184712"
)


class FakeSwitchTo:
    def default_content(self):
        pass


class FakeDriver:
    def __init__(self):
        self.urls = []

    def get(self, url):
        self.urls.append(url)

    switch_to = FakeSwitchTo()

    def save_screenshot(self, path):
        Path(path).write_bytes(b"png")


class ReadOneLeadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.results_path = Path(self.temporary.name) / "cola_lectura.resultado.json"
        self.screenshots = Path(self.temporary.name) / "capturas"
        self.driver = FakeDriver()
        self.logger = Mock()

    def tearDown(self):
        self.temporary.cleanup()

    def run_lead(self, field_results, field_text="", **overrides):
        patches = {
            "wait_for_lightning_ready": Mock(),
            "field_result_if_found": Mock(
                side_effect=itertools.chain(
                    field_results,
                    itertools.repeat(field_results[-1] if field_results else False),
                )
            ),
            "find_field_text": overrides.get("find_field_text", Mock(return_value=field_text)),
            "capture_failure": Mock(return_value=Path("cap.png")),
        }
        with patch.multiple(run_read_intentos_queue, **patches), patch("run_read_intentos_queue.time.sleep"):
            entry = read_one_lead(
                self.driver,
                LEAD,
                CONFIG,
                self.results_path,
                self.screenshots,
                self.logger,
                "run_x",
                overrides.get("country", "argentina"),
            )
        return entry, patches

    def test_lead_with_intents_reports_count_and_last_attempt(self):
        entry, _ = self.run_lead([{"found": True, "text": FIELD_TEXT}], field_text=FIELD_TEXT)
        self.assertEqual(entry["status"], "leido")
        self.assertEqual(entry["n_intentos"], 3)
        self.assertEqual(entry["ultimo_intento"], "3 INT TIMEOUTACW 23/11/2026 16:00 1795467620.184712")
        self.assertEqual(entry["field_value"], FIELD_TEXT)
        self.assertEqual(entry["field"], "otra_informacion")
        self.assertEqual(entry["country"], "argentina")

    def test_empty_field_reads_zero_attempts(self):
        entry, _ = self.run_lead([{"found": True, "text": ""}], field_text="")
        self.assertEqual(entry["status"], "leido")
        self.assertEqual(entry["n_intentos"], 0)
        self.assertEqual(entry["ultimo_intento"], "")

    def test_missing_field_marks_sin_campo(self):
        entry, patches = self.run_lead([False])
        self.assertEqual(entry["status"], "sin_campo")
        patches["capture_failure"].assert_called_once()
        self.assertNotIn("field_value", entry)

    def test_field_arriving_after_first_poll_still_reads(self):
        # El registro renderiza asíncrono tras el shell: la primera lectura
        # vacía no es "sin_campo" si el campo llega en el sondeo siguiente.
        entry, _ = self.run_lead(
            [False, False, {"found": True, "text": FIELD_TEXT}],
            field_text=FIELD_TEXT,
        )
        self.assertEqual(entry["status"], "leido")
        self.assertEqual(entry["n_intentos"], 3)

    def test_colombia_mexico_reads_comentario(self):
        entry, _ = self.run_lead(
            [{"found": True, "text": FIELD_TEXT}], field_text=FIELD_TEXT, country="colombia_mexico"
        )
        self.assertEqual(entry["status"], "leido")
        self.assertEqual(entry["field"], "comentario")
        self.assertEqual(entry["country"], "colombia_mexico")

    def test_result_is_recorded_in_results_file(self):
        self.run_lead([{"found": True, "text": FIELD_TEXT}], field_text=FIELD_TEXT)
        results = json.loads(self.results_path.read_text(encoding="utf-8"))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["lead_id"], LEAD["lead_id"])
        self.assertEqual(results[0]["n_intentos"], 3)

    def test_stage_seconds_cover_navigation_and_field_read(self):
        entry, _ = self.run_lead([{"found": True, "text": FIELD_TEXT}], field_text=FIELD_TEXT)
        self.assertIn("navigation", entry["stage_seconds"])
        self.assertIn("field_read", entry["stage_seconds"])

    def test_result_never_contains_attempts_to_write(self):
        # Solo lectura: el resultado no declara ninguna acción de escritura.
        entry, _ = self.run_lead([{"found": True, "text": FIELD_TEXT}], field_text=FIELD_TEXT)
        for forbidden in ("reason", "documented_call_ids", "added_call_ids"):
            self.assertNotIn(forbidden, entry)


class WaitFieldReadyTests(unittest.TestCase):
    def test_returns_true_when_field_exists_even_if_empty(self):
        driver = FakeDriver()
        with patch.multiple(
            run_read_intentos_queue,
            field_result_if_found=Mock(return_value={"found": True, "text": ""}),
        ):
            self.assertTrue(wait_field_ready(driver, ("campo",), 5))

    def test_returns_false_after_deadline_without_field(self):
        driver = FakeDriver()
        with (
            patch.multiple(
                run_read_intentos_queue,
                field_result_if_found=Mock(return_value=False),
            ),
            patch("run_read_intentos_queue.time.sleep"),
            patch("run_read_intentos_queue.time.monotonic", side_effect=itertools.count(0, 10)),
        ):
            self.assertFalse(wait_field_ready(driver, ("campo",), 3))


if __name__ == "__main__":
    unittest.main()
