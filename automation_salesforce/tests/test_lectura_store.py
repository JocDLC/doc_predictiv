import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from lectura_store import (
    LECTURA_QUEUE_OPERATION,
    STATUS_LEIDO,
    count_attempts,
    last_attempt_line,
    lectura_result_entry,
    load_lectura_queue_file,
    record_result,
    results_path_for,
    validate_lectura_queue,
)

VALID_LECTURA_LEAD = {"lead_id": "00Q000000000001AAA"}


def queue_payload(leads=None):
    return {
        "operation": LECTURA_QUEUE_OPERATION,
        "generated_at": "t",
        "leads": [VALID_LECTURA_LEAD] if leads is None else leads,
    }


class ValidateLecturaQueueTests(unittest.TestCase):
    def test_valid_queue_returns_leads(self):
        leads = validate_lectura_queue(queue_payload([VALID_LECTURA_LEAD]))
        self.assertEqual(leads, [VALID_LECTURA_LEAD])

    def test_rejects_missing_operation(self):
        with self.assertRaisesRegex(ValueError, "operation"):
            validate_lectura_queue({"leads": [VALID_LECTURA_LEAD]})

    def test_rejects_wrong_operation(self):
        with self.assertRaisesRegex(ValueError, "operation"):
            validate_lectura_queue({**queue_payload(), "operation": "close_leads"})

    def test_rejects_empty_leads(self):
        with self.assertRaisesRegex(ValueError, "Leads"):
            validate_lectura_queue(queue_payload([]))

    def test_rejects_invalid_lead_id(self):
        bad = {"lead_id": "abc"}
        with self.assertRaisesRegex(ValueError, "Lead ID"):
            validate_lectura_queue(queue_payload([bad]))

    def test_rejects_duplicate_lead_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicado"):
            validate_lectura_queue(queue_payload([VALID_LECTURA_LEAD, dict(VALID_LECTURA_LEAD)]))

    def test_rejects_unknown_country(self):
        with self.assertRaisesRegex(ValueError, "país"):
            validate_lectura_queue({**queue_payload(), "country": "peru"})

    def test_lead_without_reason_is_valid(self):
        # A diferencia de la cola de cierre, la lectura no exige motivo.
        leads = validate_lectura_queue(queue_payload())
        self.assertNotIn("reason", leads[0])


class LoadLecturaQueueFileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.queue_directory = Path(self.temporary.name) / "queues"
        self.queue_directory.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_rejects_queue_outside_queues_directory(self):
        outside = Path(self.temporary.name) / "lectura.json"
        outside.write_text(json.dumps(queue_payload()), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "queues"):
            load_lectura_queue_file(str(outside), self.queue_directory)

    def test_reads_run_id(self):
        path = self.queue_directory / "lectura_run_x.json"
        path.write_text(json.dumps({**queue_payload(), "run_id": "run_x"}), encoding="utf-8")
        queue_file = load_lectura_queue_file(str(path), self.queue_directory)
        self.assertEqual(queue_file["run_id"], "run_x")
        self.assertEqual(len(queue_file["leads"]), 1)

    def test_reads_country_and_defaults_legacy_to_argentina(self):
        path = self.queue_directory / "lectura_run_x.json"
        path.write_text(
            json.dumps({**queue_payload(), "run_id": "run_x", "country": "colombia_mexico"}),
            encoding="utf-8",
        )
        self.assertEqual(load_lectura_queue_file(str(path), self.queue_directory)["country"], "colombia_mexico")

        legacy = self.queue_directory / "lectura_run_y.json"
        legacy.write_text(json.dumps(queue_payload()), encoding="utf-8")
        self.assertEqual(load_lectura_queue_file(str(legacy), self.queue_directory)["country"], "argentina")


class AttemptParsingTests(unittest.TestCase):
    FIELD = (
        "1 INT Envío WhatsApp 14/11/2026 11:35\n"
        "2 INT Llamada no conecta 20/11/2026 17:32 1795213900.1122443\n"
        "3 INT TIMEOUTACW 23/11/2026 16:00 1795467620.184712"
    )

    def test_count_attempts_uses_max_int_number(self):
        self.assertEqual(count_attempts(self.FIELD), 3)

    def test_count_attempts_empty_or_missing_int(self):
        self.assertEqual(count_attempts(""), 0)
        self.assertEqual(count_attempts("notas sin numerar"), 0)

    def test_count_attempts_ignores_non_int_numbers(self):
        self.assertEqual(count_attempts("importe 150000\n2 INT No contesta"), 2)

    def test_last_attempt_line_returns_last_int_line(self):
        self.assertEqual(
            last_attempt_line(self.FIELD),
            "3 INT TIMEOUTACW 23/11/2026 16:00 1795467620.184712",
        )

    def test_last_attempt_line_empty(self):
        self.assertEqual(last_attempt_line("sin intentos"), "")


class LecturaResultsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.results_path = Path(self.temporary.name) / "queues" / "cola_lectura_activa.resultado.json"
        self.results_path.parent.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_result_entry_carries_run_id_and_times(self):
        entry = lectura_result_entry(
            "00Q000000000001AAA",
            STATUS_LEIDO,
            "run_x",
            elapsed_seconds=12.3456,
            stage_seconds={"field_read": 1.2345},
            extra={"country": "argentina", "n_intentos": 3, "ultimo_intento": "3 INT x"},
        )
        self.assertEqual(entry["status"], STATUS_LEIDO)
        self.assertEqual(entry["run_id"], "run_x")
        self.assertEqual(entry["elapsed_seconds"], 12.3)
        self.assertEqual(entry["stage_seconds"], {"field_read": 1.2})
        self.assertEqual(entry["n_intentos"], 3)

    def test_record_result_replaces_previous_entry_of_same_lead(self):
        record_result(
            self.results_path,
            lectura_result_entry("00Q000000000001AAA", "error", "run_1"),
        )
        record_result(
            self.results_path,
            lectura_result_entry("00Q000000000001AAA", STATUS_LEIDO, "run_2", extra={"n_intentos": 2}),
        )
        results = json.loads(self.results_path.read_text(encoding="utf-8"))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], STATUS_LEIDO)
        self.assertEqual(results[0]["run_id"], "run_2")

    def test_record_result_tolerates_corrupt_file(self):
        self.results_path.write_text("{roto", encoding="utf-8")
        record_result(
            self.results_path,
            lectura_result_entry("00Q000000000001AAA", "error", "run_1"),
        )
        results = json.loads(self.results_path.read_text(encoding="utf-8"))
        self.assertEqual(len(results), 1)

    def test_results_path_mirrors_queue_name(self):
        self.assertEqual(
            results_path_for("queues/lectura_run_x.json").name,
            "lectura_run_x.resultado.json",
        )


if __name__ == "__main__":
    unittest.main()
