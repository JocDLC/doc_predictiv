import inspect
import io
import itertools
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import run_close_queue
from run_close_queue import close_one_lead, persist_and_verify

try:
    import sinteticos as sim
except ImportError:  # corrida por id: python -m unittest tests.test_run_close_queue
    from tests import sinteticos as sim

LEAD = {"lead_id": "00Q000000000001AAA", "reason": "ilocalizable"}
CONFIG = {
    "salesforce_url": "https://sf.example",
    "record_object_api_name": "Lead",
    "timeouts": {"page_load_seconds": 5, "authentication_seconds": 5},
}
OPEN_STATE = {"estado": "Nuevo", "propietario": "Auxiliar X", "comentario": ""}
SAVED_STATE = {"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"}
FINAL_STATE = {"estado": "Cerrado", "propietario": "AR_LEAD_COLD", "comentario": "Ilocalizable"}
EMPTY_STATE = {"estado": "", "propietario": "", "comentario": ""}
CONTRACT_ILOCALIZABLE = {
    "comentario": "Ilocalizable",
    "cualificacion": "Rechazo no argumentado",
    "subcualificacion": "Ilocalizable",
}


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


class CloseOneLeadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.results_path = Path(self.temporary.name) / "cola_cierre.resultado.json"
        self.screenshots = Path(self.temporary.name) / "capturas"
        self.driver = FakeDriver()

    def tearDown(self):
        self.temporary.cleanup()

    def run_lead(self, states, **overrides):
        """Ejecuta close_one_lead con el DOM mockeado y lecturas sucesivas."""
        logger = overrides.get("logger") or unittest.mock.Mock()
        patches = {
            # El último estado se repite: wait_closure_state sondea mientras
            # Estado/Propietario sigan vacíos sin agotar el side_effect.
            "read_closure_state": unittest.mock.Mock(
                side_effect=itertools.chain(states, itertools.repeat(states[-1] if states else {}))
            ),
            "wait_for_lightning_ready": unittest.mock.Mock(),
            "open_qualification_edit": overrides.get("open_qualification_edit", unittest.mock.Mock()),
            "set_comentario": overrides.get("set_comentario", unittest.mock.Mock()),
            "select_picklist_option": overrides.get("select", unittest.mock.Mock()),
            "save_edit_form": overrides.get("save_edit_form", unittest.mock.Mock()),
            "edit_form_matches": overrides.get("edit_matches", unittest.mock.Mock(return_value=True)),
            "verify_persisted_fields": overrides.get("verify_fields", unittest.mock.Mock(return_value=True)),
            "convert_lead": overrides.get("convert_lead", unittest.mock.Mock()),
            "confirm_conversion": overrides.get("confirm_conversion", unittest.mock.Mock()),
            "find_field_value": overrides.get("find_field_value", unittest.mock.Mock(return_value="INT 1")),
            "find_field_text": overrides.get("find_field_text", unittest.mock.Mock(return_value="")),
            "prepare_other_information": overrides.get("prepare_other_information", unittest.mock.Mock()),
            "capture_failure": unittest.mock.Mock(return_value=Path("cap.png")),
            "discard_open_edit_form": overrides.get("discard", unittest.mock.Mock()),
            "field_result_if_found": overrides.get(
                "field_result", unittest.mock.Mock(return_value={"found": True, "text": ""})
            ),
        }
        with unittest.mock.patch.multiple(run_close_queue, **patches), patch("run_close_queue.time.sleep"):
            entry = close_one_lead(
                self.driver,
                LEAD,
                CONFIG,
                self.results_path,
                self.screenshots,
                logger,
                "run_x",
                country=overrides.get("country", "argentina"),
            )
        return entry, patches

    def test_missing_initial_state_or_owner_never_edits_or_converts(self):
        for country in ("argentina", "colombia_mexico"):
            for state in (EMPTY_STATE, {**OPEN_STATE, "propietario": ""}, {**OPEN_STATE, "estado": ""}):
                with self.subTest(country=country, state=state):
                    entry, patches = self.run_lead([state], country=country)
                    self.assertEqual(entry["status"], "revision")
                    patches["open_qualification_edit"].assert_not_called()
                    patches["prepare_other_information"].assert_not_called()
                    patches["save_edit_form"].assert_not_called()
                    patches["convert_lead"].assert_not_called()

    def test_state_arriving_after_first_read_still_closes(self):
        # La ficha renderiza asíncrono tras el shell: una primera lectura vacía
        # no es "revisión" si Estado/Propietario llegan en el sondeo siguiente.
        entry, patches = self.run_lead(
            [EMPTY_STATE, OPEN_STATE, SAVED_STATE, FINAL_STATE],
        )
        self.assertEqual(entry["status"], "cerrado_verificado")
        patches["open_qualification_edit"].assert_called()

    def test_edit_failure_discards_the_open_form(self):
        entry, patches = self.run_lead(
            [OPEN_STATE],
            discard=unittest.mock.Mock(),
            select=unittest.mock.Mock(side_effect=ValueError("stale element")),
        )
        self.assertEqual(entry["status"], "error")
        patches["discard_open_edit_form"].assert_called_once_with(self.driver)

    def test_state_read_failure_does_not_discard(self):
        # Sin formulario abierto (fallo antes de la edición) no hay nada que
        # cancelar: el descarte corre solo tras un fallo de escritura.
        entry, patches = self.run_lead([EMPTY_STATE])
        self.assertEqual(entry["status"], "revision")
        patches["discard_open_edit_form"].assert_not_called()

    def test_lead_with_existing_qualification_is_never_overwritten(self):
        """Un lead que quedó calificado por otra vía (p. ej. 'Contacto
        interesado') tras armarse la cola no se pisa: va a revisión."""

        def field_text(_driver, labels):
            if labels == run_close_queue.QUALIFICATION_FIELD_LABELS:
                return "Contacto interesado"
            return ""

        entry, patches = self.run_lead(
            [OPEN_STATE],
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )
        self.assertEqual(entry["status"], "revision")
        patches["open_qualification_edit"].assert_not_called()
        patches["select_picklist_option"].assert_not_called()
        patches["save_edit_form"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_empty_or_contract_qualification_allows_the_write(self):
        for qualification in ("", "--Ninguno--", "Rechazo no argumentado"):
            with self.subTest(qualification=qualification):

                def field_text(_driver, labels, value=qualification):
                    return value if labels == run_close_queue.QUALIFICATION_FIELD_LABELS else ""

                entry, patches = self.run_lead(
                    [OPEN_STATE, SAVED_STATE, FINAL_STATE],
                    find_field_text=unittest.mock.Mock(side_effect=field_text),
                )
                self.assertEqual(entry["status"], "cerrado_verificado")
                patches["open_qualification_edit"].assert_called()

    def test_argentina_motive_field_with_other_text_goes_to_review(self):
        """En Argentina el Comentario se reemplaza: un texto previo que no
        sea el literal del motivo se perdería — va a revisión."""
        state = {**OPEN_STATE, "comentario": "Nota del asesor", "motivo": "Nota del asesor"}
        entry, patches = self.run_lead([state])
        self.assertEqual(entry["status"], "revision")
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_mexico_motive_append_keeps_prior_text(self):
        """Colombia/México anexa el motivo conservando el texto previo de
        Otra información: texto existente no bloquea el cierre."""
        state = {**OPEN_STATE, "comentario": "1 INT previo", "motivo": "Notas previas"}
        entry, patches = self.run_lead([state, SAVED_STATE, FINAL_STATE], country="colombia_mexico")
        self.assertNotEqual(entry["status"], "revision")

    def test_closed_without_motive_resumes_the_write_and_converts(self):
        """Cierre a medias (Estado Cerrado, picklists guardados, Comentario
        vacío porque no viajó): se retoma la escritura y la conversión."""
        half_closed = {**SAVED_STATE, "comentario": "", "motivo": ""}
        entry, patches = self.run_lead([half_closed, SAVED_STATE, FINAL_STATE])
        self.assertEqual(entry["status"], "cerrado_verificado")
        patches["open_qualification_edit"].assert_called()
        patches["set_comentario"].assert_called()
        patches["convert_lead"].assert_called_once()

    def test_closed_with_a_different_motive_still_goes_to_review(self):
        state = {**SAVED_STATE, "comentario": "Otro motivo", "motivo": "Otro motivo"}
        entry, patches = self.run_lead([state])
        self.assertEqual(entry["status"], "revision")
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_mexico_already_closed_never_opens_editor_or_converts(self):
        state = {
            **FINAL_STATE,
            "propietario": "MX_LEAD_COLD",
            "comentario": "1 INT Resultado previo",
            "motivo": "Texto previo\nIlocalizable",
            "descripcion": "Texto previo\nIlocalizable",
        }
        entry, patches = self.run_lead([state], country="colombia_mexico")
        self.assertEqual(entry["status"], "ya_cerrado")
        patches["prepare_other_information"].assert_not_called()
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_closed_without_verified_picklists_never_resumes_conversion(self):
        state = {**SAVED_STATE, "motivo": "Ilocalizable", "descripcion": "Ilocalizable"}
        entry, patches = self.run_lead(
            [state], country="colombia_mexico", verify_fields=unittest.mock.Mock(return_value=False)
        )
        self.assertEqual(entry["status"], "revision")
        patches["prepare_other_information"].assert_not_called()
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_happy_path_reaches_cerrado_verificado(self):
        entry, patches = self.run_lead([OPEN_STATE, SAVED_STATE, FINAL_STATE])

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertEqual(entry["reason"], "ilocalizable")
        self.assertEqual(entry["run_id"], "run_x")
        patches["save_edit_form"].assert_called_once()
        patches["convert_lead"].assert_called_once()
        patches["confirm_conversion"].assert_called_once()

    def test_ilocalizable_subqualification_receives_ordered_candidates(self):
        entry, patches = self.run_lead([OPEN_STATE, SAVED_STATE, FINAL_STATE])

        self.assertEqual(entry["status"], "cerrado_verificado")
        subqualification_call = patches["select_picklist_option"].call_args_list[1]
        self.assertEqual(
            subqualification_call.args[2],
            ("Ilocalizable", "Permanece ilocalizable"),
        )

    def test_milestone_conversion_pendiente_written_before_conversion(self):
        """Si confirm_conversion falla, el resultado queda conversion_pendiente."""
        confirm = unittest.mock.Mock(side_effect=ValueError("modal ausente"))
        entry, _ = self.run_lead([OPEN_STATE, SAVED_STATE], confirm_conversion=confirm)

        self.assertEqual(entry["status"], "conversion_pendiente")
        saved = json.loads(self.results_path.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["status"], "conversion_pendiente")

    def test_already_closed_lead_not_touched(self):
        entry, patches = self.run_lead([FINAL_STATE])

        self.assertEqual(entry["status"], "ya_cerrado")
        patches["open_qualification_edit"].assert_not_called()
        patches["save_edit_form"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_duplicate_lead_goes_to_revision(self):
        state = {**OPEN_STATE, "comentario": "Lead Duplicado"}
        entry, patches = self.run_lead([state])

        self.assertEqual(entry["status"], "revision")
        patches["open_qualification_edit"].assert_not_called()

    def test_closed_with_different_reason_goes_to_revision(self):
        state = {"estado": "Cerrado", "propietario": "Otro", "comentario": "Otro motivo"}
        entry, patches = self.run_lead([state])

        self.assertEqual(entry["status"], "revision")
        patches["save_edit_form"].assert_not_called()

    def test_closed_with_same_reason_resumes_at_conversion(self):
        """Cerrado + motivo correcto pero sin AR_LEAD_COLD: solo Convert → Yes."""
        partial = {"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"}
        entry, patches = self.run_lead([partial, FINAL_STATE])

        self.assertEqual(entry["status"], "cerrado_verificado")
        patches["save_edit_form"].assert_not_called()
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_called_once()

    def test_edit_failure_records_error(self):
        open_edit = unittest.mock.Mock(side_effect=ValueError("no editable"))
        entry, _ = self.run_lead([OPEN_STATE], open_qualification_edit=open_edit)

        self.assertEqual(entry["status"], "error")

    def test_form_rerender_retries_field_edit_once(self):
        """Si Lightning limpió el formulario (re-render), reintenta la edición."""
        matches = unittest.mock.Mock(side_effect=[False, True, True])
        entry, patches = self.run_lead([OPEN_STATE, SAVED_STATE, FINAL_STATE], edit_matches=matches)

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertEqual(patches["open_qualification_edit"].call_count, 2)
        self.assertEqual(patches["set_comentario"].call_count, 2)

    def test_unpersisted_save_records_error(self):
        entry, _ = self.run_lead(
            [OPEN_STATE],
            verify_fields=unittest.mock.Mock(return_value=False),
        )

        self.assertEqual(entry["status"], "error")

    def test_save_timeout_recovers_by_reloading(self):
        from selenium.common.exceptions import TimeoutException

        save = unittest.mock.Mock(side_effect=TimeoutException())
        verify = unittest.mock.Mock(return_value=True)
        entry, patches = self.run_lead(
            [OPEN_STATE, SAVED_STATE, FINAL_STATE],
            save_edit_form=save,
            verify_fields=verify,
        )

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertIn("https://sf.example/lightning/r/Lead/00Q000000000001AAA/view", self.driver.urls)

    def test_lost_answer_after_yes_is_conversion_no_verificada(self):
        confirm = unittest.mock.Mock()  # Yes clicado, pero la lectura final falla
        with patch("run_close_queue.read_closure_state") as read_state:
            read_state.side_effect = [OPEN_STATE, SAVED_STATE, WebDriverTimeout()]
            patches = {
                "wait_for_lightning_ready": unittest.mock.Mock(),
                "open_qualification_edit": unittest.mock.Mock(),
                "set_comentario": unittest.mock.Mock(),
                "select_picklist_option": unittest.mock.Mock(),
                "edit_form_matches": unittest.mock.Mock(return_value=True),
                "verify_persisted_fields": unittest.mock.Mock(return_value=True),
                "convert_lead": unittest.mock.Mock(),
                "confirm_conversion": confirm,
                "find_field_value": unittest.mock.Mock(return_value="INT 1"),
                "find_field_text": unittest.mock.Mock(return_value=""),
                "capture_failure": unittest.mock.Mock(return_value=Path("cap.png")),
                "field_result_if_found": unittest.mock.Mock(return_value={"found": True, "text": ""}),
            }
            with (
                unittest.mock.patch.multiple(run_close_queue, **patches),
                patch("run_close_queue.save_edit_form"),
                patch("run_close_queue.time.sleep"),
            ):
                entry = close_one_lead(
                    self.driver,
                    LEAD,
                    CONFIG,
                    self.results_path,
                    self.screenshots,
                    unittest.mock.Mock(),
                    "run_x",
                )
        self.assertEqual(entry["status"], "conversion_no_verificada")

    def test_final_owner_mismatch_is_not_success(self):
        wrong_owner = {"estado": "Cerrado", "propietario": "OTRA_COLA", "comentario": "Ilocalizable"}
        entry, _ = self.run_lead([OPEN_STATE, SAVED_STATE] + [wrong_owner] * 10)

        self.assertEqual(entry["status"], "conversion_no_verificada")

    def test_mexico_final_owner_is_mx_lead_cold(self):
        """La conversión en México asigna MX_LEAD_COLD: verificarla contra
        AR_LEAD_COLD declaraba conversion_no_verificada un cierre exitoso."""
        partial = {
            "estado": "Cerrado",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": "Texto\nIlocalizable",
            "descripcion": "Texto\nIlocalizable",
        }
        mx_final = {**partial, "propietario": "MX_LEAD_COLD"}
        entry, _ = self.run_lead([partial, mx_final], country="colombia_mexico")

        self.assertEqual(entry["status"], "cerrado_verificado")

    def test_colombia_mexico_rejects_the_argentina_cold_queue(self):
        """AR_LEAD_COLD no es el propietario final válido del modo
        Colombia/México: una cola equivocada no cuenta como cierre."""
        wrong_queue = {
            "estado": "Cerrado",
            "propietario": "AR_LEAD_COLD",
            "comentario": "INT 1 previo",
            "motivo": "Texto\nIlocalizable",
            "descripcion": "Texto\nIlocalizable",
        }
        entry, _ = self.run_lead(
            [
                {
                    "estado": "Cerrado",
                    "propietario": "Auxiliar X",
                    "comentario": "INT 1 previo",
                    "motivo": "Texto\nIlocalizable",
                    "descripcion": "Texto\nIlocalizable",
                }
            ]
            + [wrong_queue] * 10,
            country="colombia_mexico",
        )

        self.assertEqual(entry["status"], "conversion_no_verificada")

    def test_final_verification_waits_for_expected_owner(self):
        """El propietario cambia tras Cerrado: espera hasta el resultado final."""
        pending = {"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"}
        states = [OPEN_STATE, SAVED_STATE, pending, pending, FINAL_STATE]
        entry, patches = self.run_lead(states)

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertEqual(patches["read_closure_state"].call_count, 5)

    def test_final_verification_tolerates_loading_state(self):
        """Campos vacíos durante la carga no detienen la espera del resultado final."""
        states = [OPEN_STATE, SAVED_STATE, EMPTY_STATE, EMPTY_STATE, FINAL_STATE]
        entry, _ = self.run_lead(states)

        self.assertEqual(entry["status"], "cerrado_verificado")

    def test_final_verification_times_out_without_repeated_yes(self):
        """Si el propietario nunca llega, registra no verificada y no reintenta."""
        pending = {"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"}
        states = [OPEN_STATE, SAVED_STATE] + [pending] * 10
        entry, patches = self.run_lead(states)

        self.assertEqual(entry["status"], "conversion_no_verificada")
        patches["confirm_conversion"].assert_called_once()
        patches["convert_lead"].assert_called_once()

    def test_final_verification_does_not_reload_while_owner_is_pending(self):
        """Con Cerrado visible, no recarga continuamente: relee en la misma página."""
        pending = {"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"}
        states = [OPEN_STATE, SAVED_STATE, pending, pending, FINAL_STATE]
        entry, patches = self.run_lead(states)

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertLessEqual(self.driver.urls.count("https://sf.example/lightning/r/Lead/00Q000000000001AAA/view"), 2)

    def test_colombia_mexico_appends_motive_to_otra_informacion(self):
        """En Colombia/México el motivo se anexa a Otra información Y a
        Descripción en la misma edición; el Comentario (intentos) queda intacto."""
        from comment_reader import COMMENT_LABELS, OTHER_INFORMATION_LABELS

        appended_desc = "INT 1 previo\nIlocalizable"

        def field_value(_driver, _timeout, labels):
            return "" if tuple(labels) == tuple(OTHER_INFORMATION_LABELS) else "INT 1 previo"

        def field_text(_driver, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return "Ilocalizable"  # Otra información tras anexar el motivo
            if tuple(labels) == tuple(run_close_queue.DESCRIPTION_FIELD_LABELS):
                return appended_desc  # Descripción tras anexar el mismo motivo
            if tuple(labels) in (tuple(run_close_queue.COMMENT_FIELD_LABELS),):
                return "INT 1 previo"  # Comentario conserva los intentos
            return ""  # Cualificación/Sub-Cualificación vacías (lead sin trabajar)

        col_open = {
            "estado": "Nuevo",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": "",
            "descripcion": "",
        }
        col_saved = {**col_open, "estado": "Cerrado", "motivo": "Ilocalizable", "descripcion": "Ilocalizable"}
        col_final = {
            "estado": "Cerrado",
            "propietario": "MX_LEAD_COLD",
            "comentario": "INT 1 previo",
            "motivo": "Ilocalizable",
            "descripcion": "Ilocalizable",
        }
        entry, patches = self.run_lead(
            [col_open, col_saved, col_final],
            country="colombia_mexico",
            find_field_value=unittest.mock.Mock(side_effect=field_value),
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )

        self.assertEqual(entry["status"], "cerrado_verificado")
        self.assertEqual(entry["country"], "colombia_mexico")
        # El motivo va al editor de Otra información, no al Comentario, y el
        # mismo literal se tipea en Descripción dentro de la misma edición.
        patches["prepare_other_information"].assert_called_once()
        call = patches["prepare_other_information"].call_args
        self.assertEqual(call.kwargs["labels"], OTHER_INFORMATION_LABELS)
        self.assertEqual(call.args[1], "Ilocalizable")
        extra = call.kwargs["extra"]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0][0], run_close_queue.DESCRIPTION_FIELD_LABELS)
        self.assertEqual(extra[0][1], appended_desc)
        patches["set_comentario"].assert_not_called()
        # El formulario de Cualificación verifica que Comentario quedó intacto.
        match_call = patches["edit_form_matches"].call_args
        self.assertEqual(match_call.args[2], COMMENT_LABELS)
        self.assertEqual(match_call.args[3], "INT 1 previo")

    def test_colombia_mexico_preserves_previous_text_in_otra_informacion(self):
        """Si Otra información/Descripción tienen texto, el motivo se agrega al final."""
        from comment_reader import OTHER_INFORMATION_LABELS

        previo = "Gestión anterior del asesor"
        previo_desc = "Nota descriptiva previa"
        appended = f"{previo}\nIlocalizable"
        appended_desc = f"{previo_desc}\nIlocalizable"

        def field_value(_driver, _timeout, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return previo
            if tuple(labels) == tuple(run_close_queue.DESCRIPTION_FIELD_LABELS):
                return previo_desc
            return "INT 1 previo"

        def field_text(_driver, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return appended
            if tuple(labels) == tuple(run_close_queue.DESCRIPTION_FIELD_LABELS):
                return appended_desc
            if tuple(labels) in (tuple(run_close_queue.COMMENT_FIELD_LABELS),):
                return "INT 1 previo"
            return ""  # Cualificación/Sub-Cualificación vacías

        col_open = {
            "estado": "Nuevo",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": previo,
            "descripcion": previo_desc,
        }
        col_saved = {**col_open, "estado": "Cerrado", "motivo": appended, "descripcion": appended_desc}
        col_final = {
            "estado": "Cerrado",
            "propietario": "MX_LEAD_COLD",
            "comentario": "INT 1 previo",
            "motivo": appended,
            "descripcion": appended_desc,
        }
        entry, patches = self.run_lead(
            [col_open, col_saved, col_final],
            country="colombia_mexico",
            find_field_value=unittest.mock.Mock(side_effect=field_value),
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )

        self.assertEqual(entry["status"], "cerrado_verificado")
        call = patches["prepare_other_information"].call_args
        # El texto completo conserva el contenido previo + la línea del motivo.
        self.assertEqual(call.args[1], appended)
        extra = call.kwargs["extra"]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0][0], run_close_queue.DESCRIPTION_FIELD_LABELS)
        self.assertEqual(extra[0][1], appended_desc)
        patches["set_comentario"].assert_not_called()

    def test_colombia_mexico_fails_if_attempts_field_changed(self):
        """Si Comentario (intentos) cambió al guardar, el cierre se detiene."""
        from comment_reader import OTHER_INFORMATION_LABELS

        preserved_reads = iter(["INT 1 previo", "", "INT alterado"])

        def field_text(_driver, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return "Ilocalizable"
            if tuple(labels) in (tuple(run_close_queue.COMMENT_FIELD_LABELS),):
                return "INT 1 previo"
            return ""  # Cualificación/Sub-Cualificación vacías

        col_open = {
            "estado": "Nuevo",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": "",
        }
        col_saved = {**col_open, "estado": "Cerrado", "motivo": "Ilocalizable"}
        entry, _ = self.run_lead(
            [col_open, col_saved],
            country="colombia_mexico",
            find_field_value=unittest.mock.Mock(side_effect=lambda *_args: next(preserved_reads)),
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )

        self.assertEqual(entry["status"], "error")

    def test_colombia_mexico_converted_legacy_missing_descripcion_goes_to_review(self):
        """Cerrado por la versión vieja (motivo solo en Otra información) y ya
        convertido: no es editable → revisión para corrección manual."""
        state = {
            "estado": "Cerrado",
            "propietario": "MX_LEAD_COLD",
            "comentario": "INT 1 previo",
            "motivo": "Texto previo\nIlocalizable",
            "descripcion": "Texto previo",
        }
        entry, patches = self.run_lead([state], country="colombia_mexico")

        self.assertEqual(entry["status"], "revision")
        patches["prepare_other_information"].assert_not_called()
        patches["open_qualification_edit"].assert_not_called()
        patches["convert_lead"].assert_not_called()

    def test_colombia_mexico_unconverted_legacy_completes_descripcion_and_converts(self):
        """Cerrado sin convertir con el motivo solo en Otra información:
        completa Descripción en la misma edición y retoma la conversión."""
        from comment_reader import OTHER_INFORMATION_LABELS

        desc_labels = run_close_queue.DESCRIPTION_FIELD_LABELS

        def field_value(_driver, _timeout, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return "Texto\nIlocalizable"  # motivo ya presente: no reescribe
            if tuple(labels) == tuple(desc_labels):
                return "Texto"  # falta el motivo: pendiente
            return "INT 1 previo"

        def field_text(_driver, labels):
            if tuple(labels) == tuple(desc_labels):
                return "Texto\nIlocalizable"  # Descripción tras completar
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return "Texto\nIlocalizable"
            if tuple(labels) == tuple(run_close_queue.COMMENT_FIELD_LABELS):
                return "INT 1 previo"
            return ""

        col_half = {
            "estado": "Cerrado",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": "Texto\nIlocalizable",
            "descripcion": "Texto",
        }
        col_final = {
            "estado": "Cerrado",
            "propietario": "MX_LEAD_COLD",
            "comentario": "INT 1 previo",
            "motivo": "Texto\nIlocalizable",
            "descripcion": "Texto\nIlocalizable",
        }
        entry, patches = self.run_lead(
            [col_half, col_final],
            country="colombia_mexico",
            find_field_value=unittest.mock.Mock(side_effect=field_value),
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )

        self.assertEqual(entry["status"], "cerrado_verificado")
        call = patches["prepare_other_information"].call_args
        self.assertEqual(call.kwargs["labels"], OTHER_INFORMATION_LABELS)
        extra = call.kwargs["extra"]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0][0], desc_labels)
        self.assertEqual(extra[0][1], "Texto\nIlocalizable")
        patches["convert_lead"].assert_called_once()
        # El hito conversion_pendiente se escribió antes del verified final:
        # el resultado mantiene solo el último estado del Lead.
        entries = json.loads(self.results_path.read_text(encoding="utf-8"))
        self.assertEqual(entries[0]["status"], "cerrado_verificado")

    def test_colombia_mexico_missing_descripcion_fails_the_write(self):
        """Si Descripción no persiste tras el Guardar, el cierre es error."""
        from comment_reader import OTHER_INFORMATION_LABELS

        desc_labels = run_close_queue.DESCRIPTION_FIELD_LABELS

        def field_value(_driver, _timeout, labels):
            return "" if tuple(labels) in (tuple(OTHER_INFORMATION_LABELS), tuple(desc_labels)) else "INT 1 previo"

        def field_text(_driver, labels):
            if tuple(labels) == tuple(OTHER_INFORMATION_LABELS):
                return "Ilocalizable"
            if tuple(labels) == tuple(run_close_queue.COMMENT_FIELD_LABELS):
                return "INT 1 previo"
            return ""  # Descripción nunca persiste

        col_open = {
            "estado": "Nuevo",
            "propietario": "Auxiliar X",
            "comentario": "INT 1 previo",
            "motivo": "",
            "descripcion": "",
        }
        entry, patches = self.run_lead(
            [col_open],
            country="colombia_mexico",
            find_field_value=unittest.mock.Mock(side_effect=field_value),
            find_field_text=unittest.mock.Mock(side_effect=field_text),
        )

        self.assertEqual(entry["status"], "error")
        patches["discard_open_edit_form"].assert_called_once_with(self.driver)
        patches["convert_lead"].assert_not_called()

    def test_argentina_never_touches_descripcion(self):
        """El modo argentina no lee ni escribe Descripción en ningún punto."""
        entry, patches = self.run_lead([OPEN_STATE, SAVED_STATE, FINAL_STATE])

        self.assertEqual(entry["status"], "cerrado_verificado")
        desc_labels = tuple(run_close_queue.DESCRIPTION_FIELD_LABELS)
        for name in ("find_field_value", "find_field_text"):
            for call in patches[name].call_args_list:
                self.assertNotEqual(tuple(call.args[-1]), desc_labels)
        patches["prepare_other_information"].assert_not_called()

    def test_int_count_is_never_checked(self):
        """La decisión del auxiliar no depende del número de INT: el runner no
        consulta next_attempt_number ni cuenta intentos para autorizar."""
        source = inspect.getsource(run_close_queue)
        self.assertNotIn("next_attempt_number", source)
        self.assertNotIn("INT", inspect.getsource(close_one_lead))


def WebDriverTimeout():
    from selenium.common.exceptions import TimeoutException

    return TimeoutException()


class PersistAndVerifyTests(unittest.TestCase):
    def test_returns_false_when_otra_informacion_changed(self):
        driver = FakeDriver()
        with (
            patch("run_close_queue.save_edit_form"),
            patch("run_close_queue.verify_persisted_fields", return_value=True),
            patch(
                "run_close_queue.read_closure_state",
                return_value={
                    "estado": "Cerrado",
                    "propietario": "Auxiliar X",
                    "comentario": "Ilocalizable",
                },
            ),
            patch("run_close_queue.find_field_value", return_value="otro texto"),
            patch("run_close_queue.wait_for_lightning_ready"),
            patch("run_close_queue.time.sleep"),
        ):
            saved, _reloads = persist_and_verify(driver, "https://sf/lead/1", CONTRACT_ILOCALIZABLE, "hash-original", 5)
        self.assertFalse(saved)


class ReloadRecordTests(unittest.TestCase):
    """Tras recargar, la verificación espera a que el registro renderice:
    leer apenas carga el shell daba 'no persistido' en falso y el cierre
    abortaba sin convertir un Lead que sí había guardado (OU9XUAW)."""

    def test_reload_waits_for_record_fields_before_verifying(self):
        driver = FakeDriver()
        order = []
        with (
            patch("run_close_queue.wait_for_lightning_ready", side_effect=lambda *_a: order.append("shell")),
            patch("run_close_queue.wait_closure_state", side_effect=lambda *_a, **_k: order.append("record")),
        ):
            run_close_queue.reload_record(driver, "https://sf/lead/1", run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(driver.urls, ["https://sf/lead/1"])
        self.assertEqual(order, ["shell", "record"])

    def test_persist_and_verify_reloads_through_record_wait(self):
        driver = FakeDriver()
        verifications = iter([False, True])
        with (
            patch("run_close_queue.save_edit_form"),
            patch("run_close_queue.verify_persisted_fields", side_effect=lambda *_a, **_k: next(verifications)),
            patch("run_close_queue.reload_record") as reload,
            patch(
                "run_close_queue.read_closure_state",
                return_value={"estado": "Cerrado", "propietario": "Auxiliar X", "comentario": "Ilocalizable"},
            ),
            patch("run_close_queue.find_field_value", return_value="INT 1"),
            patch("run_close_queue.time.sleep"),
        ):
            saved, reloads = persist_and_verify(
                driver, "https://sf/lead/1", CONTRACT_ILOCALIZABLE, run_close_queue.content_hash("INT 1"), 5
            )
        self.assertTrue(saved)
        self.assertEqual(reloads, 1)
        reload.assert_called_once()


class WaitClosureStateTests(unittest.TestCase):
    def test_returns_first_state_with_estado_and_propietario(self):
        driver = FakeDriver()
        states = [EMPTY_STATE, EMPTY_STATE, OPEN_STATE]
        with (
            patch("run_close_queue.read_closure_state", side_effect=states) as read,
            patch("run_close_queue.field_result_if_found", return_value={"found": True, "text": ""}),
            patch("run_close_queue.time.sleep"),
        ):
            state = run_close_queue.wait_closure_state(driver, run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(state, OPEN_STATE)
        self.assertEqual(read.call_count, 3)

    def test_gives_up_after_bounded_polls(self):
        driver = FakeDriver()
        with (
            patch("run_close_queue.read_closure_state", return_value=EMPTY_STATE) as read,
            patch("run_close_queue.time.sleep"),
        ):
            state = run_close_queue.wait_closure_state(driver, run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(state, EMPTY_STATE)
        self.assertEqual(read.call_count, 6)  # lectura inicial + max_polls

    def test_populated_first_read_never_sleeps(self):
        driver = FakeDriver()
        with (
            patch("run_close_queue.read_closure_state", return_value=OPEN_STATE) as read,
            patch("run_close_queue.field_result_if_found", return_value={"found": True, "text": ""}),
            patch("run_close_queue.time.sleep") as sleep,
        ):
            state = run_close_queue.wait_closure_state(driver, run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(state, OPEN_STATE)
        self.assertEqual(read.call_count, 1)
        sleep.assert_not_called()

    def test_populated_state_without_comentario_field_keeps_polling(self):
        # El panel Estado/Propietario renderiza antes que la sección
        # Cualificación: sin el campo Comentario la lectura es transitoria.
        driver = FakeDriver()
        with (
            patch("run_close_queue.read_closure_state", return_value=OPEN_STATE) as read,
            patch("run_close_queue.field_result_if_found", return_value={"found": False, "text": ""}) as field,
            patch("run_close_queue.time.sleep"),
        ):
            state = run_close_queue.wait_closure_state(driver, run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(state, OPEN_STATE)
        self.assertEqual(read.call_count, 6)
        self.assertEqual(field.call_count, 5)  # un chequeo por sondeo; el último sale por max_polls

    def test_comentario_field_appearing_unlocks_the_wait(self):
        driver = FakeDriver()
        with (
            patch("run_close_queue.read_closure_state", return_value=OPEN_STATE),
            patch(
                "run_close_queue.field_result_if_found",
                side_effect=[{"found": False, "text": ""}, {"found": True, "text": ""}],
            ) as field,
            patch("run_close_queue.time.sleep"),
        ):
            state = run_close_queue.wait_closure_state(driver, run_close_queue.COMMENT_FIELD_LABELS, 5)
        self.assertEqual(state, OPEN_STATE)
        self.assertEqual(field.call_count, 2)


class CloseSummaryTests(unittest.TestCase):
    """El resumen de consola reporta el tiempo total del ciclo."""

    def test_main_prints_total_elapsed_time(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            queue_directory = root / "queues"
            queue_directory.mkdir()
            queue_path = queue_directory / "cola_cierre_activa.json"
            results_path = queue_directory / "cola_cierre_activa.resultado.json"
            config = {
                **CONFIG,
                "log_directory": str(root / "logs"),
                "screenshot_directory": str(root / "capturas"),
                "profile_directory": str(root / "perfil"),
                "queue_directory": "queues",
                "browser": "edge",
            }
            queue_payload = {"leads": [LEAD], "run_id": "test-run", "country": "argentina"}
            entry = {
                "lead_id": LEAD["lead_id"],
                "status": "cerrado",
                "run_id": "test-run",
                "elapsed_seconds": 1.0,
            }

            class FakeDriver:
                def get(self, _url):
                    pass

            output = io.StringIO()
            with (
                patch.object(run_close_queue, "ROOT", root),
                patch.multiple(
                    run_close_queue,
                    load_config=Mock(return_value=config),
                    queue_directory_from_config=Mock(return_value=queue_directory),
                    load_close_queue_file=Mock(return_value=queue_payload),
                    detect_browser=Mock(return_value=("edge", root / "edge.exe")),
                    create_driver=Mock(return_value=FakeDriver()),
                    release_driver=Mock(),
                    is_authenticated=Mock(return_value=True),
                    close_one_lead=Mock(return_value=entry),
                    create_logger=Mock(),
                ),
                redirect_stdout(output),
            ):
                exit_code = run_close_queue.main(["--auto", "--results", str(results_path), str(queue_path)])
            metrics_path = results_path.with_name("cola_cierre_activa.metricas.json")
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))

        self.assertEqual(exit_code, 0)
        self.assertIn("Tiempo total:", output.getvalue())
        self.assertIn("cycle_elapsed_seconds", metrics)


class FailLeadMotivoTests(unittest.TestCase):
    """El motivo del error viaja al *.resultado.json para que la UI lo
    muestre sin abrir el log."""

    def test_fail_lead_records_the_motive_in_the_result(self):
        import logging
        from selenium.common.exceptions import WebDriverException

        class FakeDriver:
            def save_screenshot(self, path):
                Path(path).write_bytes(b"png")

        logger = logging.getLogger("test_close_fail_motivo")
        logger.addHandler(logging.NullHandler())

        with TemporaryDirectory() as tmp:
            results_path = Path(tmp) / "r.json"
            run_close_queue.fail_lead(
                FakeDriver(),
                Path(tmp),
                logger,
                results_path,
                "00Q000000000001AAA",
                "guardado_sin_verificar",
                "run-test",
                WebDriverException("session closed"),
            )
            entry = json.loads(results_path.read_text(encoding="utf-8"))[0]

        self.assertEqual(entry["status"], "error")
        self.assertIn("WebDriverException", entry["motivo"])


class MainReviveAdversarialTests(unittest.TestCase):
    """Réplica de N08 (cierre): un revive fallido no reusa la sesión liberada.

    Marcada ``@pendiente(fase=1, tarea="1.6")``: hoy es un fallo esperado y
    pasa cuando el runner use ``revive_driver_or_none`` — los leads restantes
    quedan ``pendiente`` y la corrida sale distinto de cero (ver
    ``openspec/changes/resiliencia-navegador-turnos/PRUEBAS_ADVERSARIALES.md``).
    """

    def _run_main(self, root: Path, leads=None, process=None, drivers=None, mocks=None):
        queue_directory = root / "queues"
        queue_directory.mkdir(parents=True, exist_ok=True)
        queue_path = queue_directory / "cola_cierre_activa.json"
        results_path = queue_directory / "cola_cierre_activa.resultado.json"
        config = {
            **CONFIG,
            "browser": "edge",
            "log_directory": str(root / "logs"),
            "screenshot_directory": str(root / "capturas"),
            "profile_directory": str(root / "perfil"),
            "queue_directory": "queues",
        }
        queue_payload = {
            "leads": leads if leads is not None else [LEAD],
            "run_id": "test-run",
            "country": "argentina",
        }
        create = Mock(side_effect=drivers) if drivers else Mock(return_value=FakeDriver())
        mocks = {
            "load_config": Mock(return_value=config),
            "queue_directory_from_config": Mock(return_value=queue_directory),
            "load_close_queue_file": Mock(return_value=queue_payload),
            "detect_browser": Mock(return_value=("edge", root / "edge.exe")),
            "local_path": Mock(return_value=root / "perfil"),
            "create_driver": create,
            "release_driver": Mock(),
            "is_authenticated": Mock(return_value=True),
            "close_one_lead": process if process is not None else Mock(return_value={"status": "pendiente"}),
            "create_logger": Mock(),
            "capture_failure": Mock(return_value=Path("cap.png")),
            **(mocks or {}),
        }
        output = io.StringIO()
        try:
            with (
                patch.object(run_close_queue, "ROOT", root),
                patch.multiple(run_close_queue, **mocks),
                redirect_stdout(output),
            ):
                exit_code = run_close_queue.main(["--auto", str(queue_path)])
        except SystemExit as error:
            exit_code = error.code if isinstance(error.code, int) else 1
        except Exception:
            exit_code = -1  # abortó sin código limpio: también distinto de cero
        return exit_code, output.getvalue(), results_path, mocks

    def test_revive_fallido_no_reusa_la_sesion_liberada(self):
        """Si el reattach falla (puerto trabado), los leads que siguen no deben
        usar la sesión liberada ni quedar 'error': la corrida aborta."""
        from urllib3.exceptions import ReadTimeoutError

        leads = [{**LEAD, "lead_id": lead_id} for lead_id in sim.leads_sinteticos(3)]
        entrada = {"lead_id": LEAD["lead_id"], "status": "pendiente", "run_id": "test-run"}
        procesar = Mock(side_effect=[ReadTimeoutError(None, "/", "Read timed out."), entrada, entrada])
        sesiones = [FakeDriver(), RuntimeError("No se pudo conectar al navegador persistente")]
        with TemporaryDirectory() as tmp:
            codigo, _salida, resultados_path, _mocks = self._run_main(
                Path(tmp), leads=leads, process=procesar, drivers=sesiones
            )
            filas = json.loads(resultados_path.read_text(encoding="utf-8")) if resultados_path.exists() else []
        self.assertEqual(procesar.call_count, 1, "ningún lead posterior usa la sesión liberada")
        self.assertNotEqual(codigo, 0)
        restantes = {lead["lead_id"] for lead in leads[1:]}
        self.assertFalse([fila for fila in filas if fila["lead_id"] in restantes and fila["status"] == "error"])


if __name__ == "__main__":
    unittest.main()
