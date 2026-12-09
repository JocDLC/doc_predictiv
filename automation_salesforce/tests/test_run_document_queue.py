import inspect
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import run_document_queue

try:
    import sinteticos as sim
except ImportError:  # corrida por id: python -m unittest tests.test_run_document_queue
    from tests import sinteticos as sim
from run_document_queue import (
    ask_lead_action,
    fail_lead,
    parse_queue_args,
    print_lead_summary,
    record_result,
    result_entry,
    results_path_for,
    verify_saved_value,
    wait_for_manual_decision,
)


class RunDocumentQueueTests(unittest.TestCase):
    def test_mexico_existing_opaque_ids_skip_editor_and_save_in_both_modes(self):
        ids = ["178000001.000002.123456.01", "MX-lote_0001", "000001"]
        attempts = [
            {"result": "Fallo de línea", "date": "5/10/2026", "time": "17:38", "call_id": value} for value in ids
        ]
        field = "\n".join(
            f"{number} INT Fallo de línea 5/10/2026 17:38 {value}" for number, value in enumerate(ids, start=4)
        )
        for auto in (True, False):
            with self.subTest(auto=auto), TemporaryDirectory() as directory:
                root = Path(directory)
                queue_directory = root / "queues"
                queue_directory.mkdir()
                queue_path = queue_directory / "synthetic.json"
                queue_path.write_text(
                    json.dumps(
                        {
                            "country": "colombia_mexico",
                            "run_id": "synthetic",
                            "leads": [{"lead_id": "00Q000000000001AAA", "attempts": attempts}],
                        }
                    ),
                    encoding="utf-8",
                )
                config = {
                    "browser": "edge",
                    "profile_directory": str(root / "profile"),
                    "salesforce_url": "https://synthetic.example",
                    "log_directory": "logs",
                    "screenshot_directory": "screenshots",
                    "queue_directory": "queues",
                    "timeouts": {"page_load_seconds": 5},
                }
                mocks = {
                    "load_config": Mock(return_value=config),
                    "create_logger": Mock(),
                    "detect_browser": Mock(return_value=("edge", root / "edge.exe")),
                    "create_driver": Mock(),
                    "release_driver": Mock(),
                    "prompt_for_manual_authentication": Mock(),
                    "wait_for_lightning_ready": Mock(),
                    "find_field_text": Mock(return_value=""),
                    "find_field_value": Mock(return_value=field),
                    "find_other_information": Mock(),
                    "prepare_other_information": Mock(),
                    "save_edit_form": Mock(),
                    "ask_lead_action": Mock(),
                }
                output = io.StringIO()
                with (
                    patch.object(run_document_queue, "ROOT", root),
                    patch.multiple(run_document_queue, **mocks),
                    redirect_stdout(output),
                ):
                    result = run_document_queue.main((["--auto"] if auto else []) + [str(queue_path)])
                self.assertEqual(result, 0)
                # El resumen de consola reporta el tiempo total del ciclo.
                self.assertIn("Tiempo total:", output.getvalue())
                mocks["find_field_value"].assert_called_once_with(
                    mocks["create_driver"].return_value, 5, ("comentario",)
                )
                for name in (
                    "prepare_other_information",
                    "save_edit_form",
                    "find_other_information",
                    "ask_lead_action",
                ):
                    mocks[name].assert_not_called()
                saved = json.loads(queue_path.with_suffix(".resultado.json").read_text(encoding="utf-8"))[0]
                self.assertEqual(saved["status"], "ya_documentado")
                self.assertEqual(saved["documented_call_ids"], ids)
                self.assertEqual(saved["next_int"], 7)
                snapshot = json.loads((root / "ui_output" / "synthetic.snapshots.json").read_text(encoding="utf-8"))[0]
                self.assertEqual(snapshot["field_value"], field)
                self.assertEqual(set(snapshot["call_ids"]), set(ids))
                self.assertEqual(snapshot["field"], "comentario")

    def test_summary_prints_metrics_without_comment_content(self):
        output = io.StringIO()
        with redirect_stdout(output):
            print_lead_summary("00Q000000000001AAA", 35, 4, 2, 120)

        text = output.getvalue()
        self.assertIn("00Q000000000001AAA", text)
        self.assertIn("35", text)
        self.assertIn("Próximo INT: 4", text)
        self.assertIn("Intentos nuevos: 2", text)
        self.assertIn("120", text)
        self.assertNotIn("No contesta", text)

    def test_ask_lead_action_maps_operator_responses(self):
        cases = {"preparar": "preparar", "s": "omitir", "q": "terminar"}
        for answer, expected in cases.items():
            with patch("builtins.input", return_value=answer):
                self.assertEqual(ask_lead_action(), expected)

    def test_ask_lead_action_reprompts_on_invalid_input(self):
        answers = iter(["x", "PREPARAR"])
        with patch("builtins.input", lambda _: next(answers)):
            self.assertEqual(ask_lead_action(), "preparar")

    def test_fail_lead_logs_the_exception_type_not_just_the_message(self):
        import logging
        from selenium.common.exceptions import TimeoutException

        class FakeDriver:
            def save_screenshot(self, path):
                Path(path).write_bytes(b"png")

        logger = logging.getLogger("test_fail_lead")
        logger.setLevel(logging.ERROR)
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

        with TemporaryDirectory() as tmp:
            fail_lead(
                FakeDriver(),
                Path(tmp),
                logger,
                Path(tmp) / "r.json",
                "00Q000000000001AAA",
                3,
                2,
                TimeoutException(""),
            )

        self.assertIn("TimeoutException", stream.getvalue())

    def test_fail_lead_records_the_motive_in_the_result(self):
        """El motivo viaja al *.resultado.json para que la UI lo muestre sin
        abrir el log (diagnóstico del 'no permite documentar' remoto)."""
        import logging
        from selenium.common.exceptions import StaleElementReferenceException

        class FakeDriver:
            def save_screenshot(self, path):
                Path(path).write_bytes(b"png")

        logger = logging.getLogger("test_fail_lead_motivo")
        logger.addHandler(logging.NullHandler())

        with TemporaryDirectory() as tmp:
            results_path = Path(tmp) / "r.json"
            fail_lead(
                FakeDriver(),
                Path(tmp),
                logger,
                results_path,
                "00Q000000000001AAA",
                2,
                1,
                StaleElementReferenceException("stale element not found"),
            )
            entry = json.loads(results_path.read_text(encoding="utf-8"))[0]

        self.assertEqual(entry["status"], "error")
        self.assertIn("StaleElementReferenceException", entry["motivo"])

    def test_results_path_sits_next_to_the_queue_file(self):
        path = results_path_for("queues/cola_predictivo_20260917_101500.json")

        self.assertEqual(path.name, "cola_predictivo_20260917_101500.resultado.json")
        self.assertEqual(path.parent.name, "queues")

    def test_result_entry_records_only_operational_elapsed_time(self):
        entry = result_entry("00Q000000000001AAA", "guardado", 4, 2, 12.35)

        self.assertEqual(entry["elapsed_seconds"], 12.4)
        self.assertEqual(set(entry), {"lead_id", "status", "next_int", "attempts", "elapsed_seconds", "at"})
        self.assertNotIn("comment", entry)
        self.assertNotIn("phone", entry)

    def test_result_entry_records_stage_durations_without_content(self):
        entry = result_entry(
            "00Q000000000001AAA",
            "guardado",
            4,
            2,
            15.55,
            {"navigation": 4.24, "comment_check": 1.16},
            verify_reloads=1,
        )

        self.assertEqual(entry["elapsed_seconds"], 15.6)
        self.assertEqual(entry["stage_seconds"], {"navigation": 4.2, "comment_check": 1.2})
        self.assertEqual(entry["verify_reloads"], 1)
        self.assertNotIn("comment", entry)
        self.assertNotIn("field", entry)

    def test_record_result_writes_and_deduplicates_by_lead(self):
        with TemporaryDirectory() as temporary_directory:
            results_path = Path(temporary_directory) / "cola.resultado.json"

            record_result(results_path, result_entry("00Q000000000001AAA", "preparado", 4, 2))
            record_result(results_path, result_entry("00Q000000000002AAA", "omitido", 1, 1))
            record_result(results_path, result_entry("00Q000000000001AAA", "error", 4, 2))

            results = json.loads(results_path.read_text(encoding="utf-8"))

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["status"], "error")
        self.assertEqual(results[1]["status"], "omitido")

    def test_wait_for_manual_decision_insists_while_editor_is_open(self):
        answers = iter(["", ""])
        editors = iter([object(), None])
        with (
            patch("builtins.input", lambda _: next(answers)),
            patch.object(run_document_queue, "find_editor_control", lambda *_args: next(editors)),
        ):
            wait_for_manual_decision(object())

    def test_parse_queue_args_detects_auto_flag_and_queue_path(self):
        self.assertEqual(parse_queue_args(["queues/cola.json"]), ("queues/cola.json", False, {}))
        self.assertEqual(parse_queue_args(["--auto", "queues/cola.json"]), ("queues/cola.json", True, {}))
        self.assertEqual(parse_queue_args([]), ("", False, {}))

    def test_parse_queue_args_accepts_run_id_and_output_overrides(self):
        queue_path, auto_mode, options = parse_queue_args(
            [
                "--auto",
                "--run-id",
                "run_20261001T000000Z_abc123",
                "--results",
                "queues/cola_activa.resultado.json",
                "--snapshots",
                "ui_output/cola_activa.snapshots.json",
                "--metrics",
                "queues/cola_activa.metricas.json",
                "queues/run_x.json",
            ]
        )

        self.assertEqual(queue_path, "queues/run_x.json")
        self.assertTrue(auto_mode)
        self.assertEqual(options["run_id"], "run_20261001T000000Z_abc123")
        self.assertEqual(options["results"], "queues/cola_activa.resultado.json")
        self.assertEqual(options["snapshots"], "ui_output/cola_activa.snapshots.json")
        self.assertEqual(options["metrics"], "queues/cola_activa.metricas.json")

    def test_result_entry_keeps_call_level_identity(self):
        entry = result_entry(
            "00Q000000000001AAA",
            "guardado",
            4,
            2,
            extra={
                "run_id": "run_x",
                "request_call_ids": ["1790709220.356411"],
                "documented_call_ids": ["1790709220.356411"],
                "added_call_ids": ["1790709220.356411"],
            },
        )

        self.assertEqual(entry["run_id"], "run_x")
        self.assertEqual(entry["documented_call_ids"], ["1790709220.356411"])
        self.assertNotIn("comment", entry)

    def test_verify_saved_value_reloads_and_compares_rstripped(self):
        class FakeDriver:
            def __init__(self):
                self.urls = []

            def get(self, url):
                self.urls.append(url)

        driver = FakeDriver()
        with (
            patch.object(run_document_queue, "wait_for_lightning_ready"),
            patch.object(run_document_queue, "find_other_information", return_value="1 INT A\n\n"),
        ):
            saved, persisted_length, reloads = verify_saved_value(driver, "https://sf/lead/1", "1 INT A", 5)
            self.assertTrue(saved)
            self.assertEqual(persisted_length, len("1 INT A\n\n"))
            self.assertEqual(reloads, 0)

        # La primera verificación lee la misma página: no recarga.
        self.assertEqual(driver.urls, [])

        driver.urls.clear()
        with (
            patch.object(run_document_queue, "wait_for_lightning_ready"),
            patch.object(run_document_queue, "find_other_information", return_value="1 INT B"),
            patch.object(run_document_queue.time, "sleep"),
        ):
            saved, persisted_length, reloads = verify_saved_value(driver, "https://sf/lead/1", "1 INT A", 5)
            self.assertFalse(saved)
            self.assertEqual(persisted_length, len("1 INT B"))
            self.assertEqual(reloads, 1)

        # Solo recarga una vez cuando la primera lectura no coincide.
        self.assertEqual(driver.urls, ["https://sf/lead/1"])

    def test_verify_saved_value_tolerates_display_whitespace(self):
        class FakeDriver:
            def get(self, _url):
                raise AssertionError("no debe recargar cuando la lectura ya coincide")

        # En modo lectura Salesforce muestra cada TAB como un espacio.
        with patch.object(run_document_queue, "find_other_information", return_value="2 INT Llamada 16/09/2026"):
            saved, _, reloads = verify_saved_value(FakeDriver(), "https://sf/lead/1", "2 INT\tLlamada\t16/09/2026", 5)

        self.assertTrue(saved)
        self.assertEqual(reloads, 0)

    def test_verify_saved_value_retries_until_value_propagates(self):
        class FakeDriver:
            def __init__(self):
                self.urls = []

            def get(self, url):
                self.urls.append(url)

        driver = FakeDriver()
        reads = iter(["valor anterior", "1 INT A"])
        with (
            patch.object(run_document_queue, "wait_for_lightning_ready"),
            patch.object(run_document_queue, "find_other_information", side_effect=lambda *_: next(reads)),
            patch.object(run_document_queue.time, "sleep"),
        ):
            saved, _, reloads = verify_saved_value(driver, "https://sf/lead/1", "1 INT A", 5, retries=2)

        self.assertTrue(saved)
        self.assertEqual(reloads, 1)
        self.assertEqual(driver.urls, ["https://sf/lead/1"])

    def test_runner_checks_duplicates_before_opening_the_editor(self):
        source = inspect.getsource(run_document_queue)

        self.assertLess(source.index("is_duplicate_lead(find_field_text"), source.index("prepare_other_information("))
        self.assertIn('"duplicado"', source)

    def test_runner_records_each_stage_of_the_flow(self):
        source = inspect.getsource(run_document_queue)

        for stage in (
            "navigation",
            "comment_check",
            "field_read",
            "editor",
            "save_settle",
            "verification",
            "snapshot",
        ):
            self.assertIn(f'"{stage}"', source)

    def test_runner_source_has_no_business_action_automation(self):
        source = inspect.getsource(run_document_queue)

        self.assertNotIn(".click(", source)
        self.assertNotIn("send_keys", source)
        self.assertNotIn("SaveEdit", source)
        self.assertNotIn("save_record", source)
        self.assertNotIn("updateRecord", source)


class MainReviveAdversarialTests(unittest.TestCase):
    """Réplica de N08 (documentación): un revive fallido no reusa la sesión.

    Marcada ``@pendiente(fase=1, tarea="1.6")``: hoy es un fallo esperado y
    pasa cuando el runner use ``revive_driver_or_none`` — los leads restantes
    quedan ``pendiente`` y la corrida sale distinto de cero (ver
    ``openspec/changes/resiliencia-navegador-turnos/PRUEBAS_ADVERSARIALES.md``).
    """

    def _run_main(self, root: Path, leads=None, drivers=None, lightning=None, mocks=None):
        queue_directory = root / "queues"
        queue_directory.mkdir(parents=True, exist_ok=True)
        queue_path = queue_directory / "cola_documentacion_activa.json"
        results_path = queue_directory / "cola_documentacion_activa.resultado.json"
        config = {
            "browser": "edge",
            "profile_directory": str(root / "perfil"),
            "salesforce_url": "https://sf.example",
            "log_directory": str(root / "logs"),
            "screenshot_directory": str(root / "capturas"),
            "queue_directory": "queues",
            "ui_output_directory": "ui_output",
            "timeouts": {"page_load_seconds": 5},
        }
        queue_payload = {
            "country": "argentina",
            "run_id": "test-run",
            "source_file": "sintetico.csv",
            "leads": leads if leads is not None else [{"lead_id": "00QSYN000000001AAA", "attempts": []}],
        }
        mocks = {
            "load_config": Mock(return_value=config),
            "queue_directory_from_config": Mock(return_value=queue_directory),
            "load_queue_file": Mock(return_value=queue_payload),
            "create_logger": Mock(),
            "detect_browser": Mock(return_value=("edge", root / "edge.exe")),
            "local_path": Mock(return_value=root / "perfil"),
            "create_driver": Mock(side_effect=drivers) if drivers else Mock(),
            "release_driver": Mock(),
            "prompt_for_manual_authentication": Mock(),
            "wait_for_lightning_ready": lightning if lightning is not None else Mock(),
            "find_field_text": Mock(return_value=""),
            "find_field_value": Mock(return_value=""),
            "find_other_information": Mock(return_value=""),
            "capture_failure": Mock(return_value=Path("cap.png")),
            "record_snapshot": Mock(),
            **(mocks or {}),
        }
        output = io.StringIO()
        try:
            with (
                patch.object(run_document_queue, "ROOT", root),
                patch.multiple(run_document_queue, **mocks),
                redirect_stdout(output),
            ):
                exit_code = run_document_queue.main(["--auto", str(queue_path)])
        except SystemExit as error:
            exit_code = error.code if isinstance(error.code, int) else 1
        except Exception:
            exit_code = -1  # abortó sin código limpio: también distinto de cero
        return exit_code, output.getvalue(), results_path, mocks

    def test_revive_fallido_no_reusa_la_sesion_liberada(self):
        """Si el reattach falla (puerto trabado), el próximo lead no debe
        navegar con la sesión liberada ni quedar 'error': la corrida aborta."""
        from urllib3.exceptions import ReadTimeoutError

        leads = [{"lead_id": lead_id, "attempts": []} for lead_id in sim.leads_sinteticos(3)]
        liberada = Mock()
        wedge = ReadTimeoutError(None, "/", "Read timed out.")
        sesiones = [liberada, RuntimeError("No se pudo conectar al navegador persistente")]
        with TemporaryDirectory() as tmp:
            codigo, _salida, resultados_path, _mocks = self._run_main(
                Path(tmp),
                leads=leads,
                drivers=sesiones,
                lightning=Mock(side_effect=[wedge, None, None]),
            )
            filas = json.loads(resultados_path.read_text(encoding="utf-8")) if resultados_path.exists() else []
        self.assertEqual(liberada.get.call_count, 1, "ningún lead posterior usa la sesión liberada")
        self.assertNotEqual(codigo, 0)
        restantes = {lead["lead_id"] for lead in leads[1:]}
        self.assertFalse([fila for fila in filas if fila["lead_id"] in restantes and fila["status"] == "error"])


if __name__ == "__main__":
    unittest.main()
