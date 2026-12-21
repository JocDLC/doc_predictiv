"""Pruebas adversariales del código productivo (cambio resiliencia-navegador-turnos).

Cada prueba ataca un defecto o un requisito del plan con navegador simulado y
datos sintéticos: no abre Edge, no toca Salesforce y no escribe en el historial
real (``_monitor_aislado`` redirige estado e historial a un directorio temporal).

Las marcadas ``@pendiente(fase, tarea)`` describen comportamiento que todavía no
existe: hoy son fallos esperados. Al implementar la tarea pasan, la suite lo
reporta como éxito inesperado y hay que quitar la marca. Para exigir una fase:
``ADVERSARIAL_FASE=<n> python -m unittest tests.test_adversarial_navegador``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack, closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, PropertyMock, patch

import browser_factory
import ui_server
from monitor_store import default_state, save_state, validate_bandejas

try:
    import sinteticos as sim
    import test_run_distribucion_queue as dist_tests
    import test_run_laboratory_queue as lab_tests
except ImportError:  # corrida por id: python -m unittest tests.test_adversarial_navegador
    from tests import sinteticos as sim
    from tests import test_run_distribucion_queue as dist_tests
    from tests import test_run_laboratory_queue as lab_tests

pendiente = sim.pendiente
EDGE = ("edge", Path("msedge.exe"))
DIRECCION = "127.0.0.1:9222"


def _config() -> dict:
    return {
        "browser": "edge",
        "profile_directory": "perfil",
        "ui_output_directory": "ui_output",
        "debugger_address": DIRECCION,
        "salesforce_url": "https://sf.example",
        "timeouts": {"page_load_seconds": 5},
    }


@contextmanager
def _monitor_aislado():
    """Monitor encendido y en franja, con estado e historial en un temporal."""
    with TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        estado = default_state()
        estado["enabled"] = True
        estado["schedule"] = [{"start": "00:00", "end": "23:59"}]
        estado["bandejas"] = validate_bandejas(
            [{"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        save_state(raiz / "monitor_state.json", estado)
        with (
            patch("ui_server.monitor_state_path", return_value=raiz / "monitor_state.json"),
            patch("ui_server._monitor_history_dir", return_value=raiz / "monitor_history"),
            patch("ui_server.open_lease", return_value=sim.TestigoEspia(), create=True),
            # monitor_loop evalúa alertas de verdad: sin este mock un estado
            # calentamiento_fallido dispararía un toast real de Windows.
            patch("ui_server.windows_toast"),
        ):
            yield raiz


@contextmanager
def _navegador(**efectos):
    """Navegador simulado: cada clave reemplaza el efecto de una dependencia."""
    sesion = Mock()
    sesion.current_url = "https://sf.example/lightning/r/Report/00O1/view"
    predeterminados = {
        "detect_browser": {"return_value": EDGE},
        "create_driver": {"return_value": sesion},
        "ensure_monitor_window": {},
        "release_driver": {},
        "run_cycle": {"return_value": []},
        "restart_browser": {},
    }
    with ExitStack() as pila:
        mocks = {}
        for nombre, opciones in predeterminados.items():
            if nombre in efectos:
                efecto = efectos[nombre]
                es_secuencia = isinstance(efecto, (list, BaseException)) or callable(efecto)
                opciones = {"side_effect": efecto} if es_secuencia else {"return_value": efecto}
            mocks[nombre] = pila.enter_context(patch(f"ui_server.{nombre}", **opciones))
        mocks["sesion"] = sesion
        yield mocks


def _fallo_de_adjunte() -> Exception:
    """El fallo dominante real: el adjunte al navegador no forma sesión."""
    mensaje = (
        f"No se pudo conectar al navegador persistente en {DIRECCION} (60 s). El puerto de depuración parece trabado"
    )
    tipado = getattr(browser_factory, "BrowserAttachError", None)
    return tipado(mensaje, wedged=True) if tipado else RuntimeError(mensaje)


def _motivo_de_pausa(raiz: Path) -> str:
    return json.loads((raiz / "monitor_state.json").read_text(encoding="utf-8"))["paused_reason"]


def _operacion_viva() -> Mock:
    return Mock(**{"poll.return_value": None})


class _EstadoDelServidor(unittest.TestCase):
    """Restablece los globales de ``ui_server`` que las pruebas modifican."""

    def setUp(self):
        self._reiniciar()
        ui_server.browser_started_monotonic = time.monotonic() - ui_server.AUTO_RESTART_COOLDOWN_SECONDS - 1

    def tearDown(self):
        self._reiniciar()
        ui_server.browser_started_monotonic = time.monotonic()

    def _reiniciar(self):
        ui_server.monitor_driver = None
        ui_server.monitor_window_handle = None
        ui_server.monitor_cycle_active = False
        ui_server.consecutive_browser_failures = 0
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()
        ui_server.apertura_previews.clear()


class DeteccionAdversarialTests(_EstadoDelServidor):
    """Fase 1: clasificación del fallo y contador de auto-reinicio."""

    def test_n01_error_ajeno_con_la_palabra_navegador_no_es_navegador_trabado(self):
        with _monitor_aislado() as raiz, _navegador(run_cycle=ValueError("configuración del navegador inválida")):
            ui_server.monitor_tick(_config())
            self.assertEqual(_motivo_de_pausa(raiz), "error:ValueError")
            self.assertIsNotNone(ui_server.monitor_driver, "la sesión sana no se descarta")

    def test_n02_el_adjunte_fallido_lanza_una_excepcion_tipada(self):
        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch("browser_factory.close_stuck_debugger_targets"),
            patch("browser_factory._create_driver_with_timeout", side_effect=RuntimeError("sin respuesta")),
        ):
            with self.assertRaises(browser_factory.BrowserAttachError) as contexto:
                browser_factory.create_driver("edge", Path("msedge.exe"), Path("perfil"), DIRECCION)
        self.assertTrue(contexto.exception.wedged)
        self.assertIsInstance(contexto.exception, RuntimeError, "compatibilidad con los except existentes")

    def test_n03_el_fallo_dominante_se_detecta_por_tipo_sin_depender_del_texto(self):
        fallo = browser_factory.BrowserAttachError("sin sesión", wedged=True)
        with _monitor_aislado() as raiz, _navegador(create_driver=fallo):
            ui_server.monitor_tick(_config())
            self.assertEqual(_motivo_de_pausa(raiz), "navegador_trabado")

    def test_n04_un_error_previo_a_conectar_no_borra_la_cuenta_de_fallos(self):
        secuencia_deteccion = [EDGE, ValueError("config inválida"), EDGE]
        fallos = [_fallo_de_adjunte(), _fallo_de_adjunte()]
        with _monitor_aislado(), _navegador(detect_browser=secuencia_deteccion, create_driver=fallos) as mocks:
            for _ in range(3):
                ui_server.monitor_tick(_config())
            mocks["restart_browser"].assert_called_once()

    def test_n05_un_error_posterior_a_conectar_si_reinicia_la_cuenta(self):
        sesion = Mock()
        type(sesion).current_url = PropertyMock(side_effect=RuntimeError("invalid session id"))
        conexiones = [_fallo_de_adjunte(), sesion, _fallo_de_adjunte()]
        with _monitor_aislado(), _navegador(create_driver=conexiones, run_cycle=[ValueError("lectura")]) as mocks:
            for _ in range(3):
                ui_server.monitor_tick(_config())
            mocks["restart_browser"].assert_not_called()


class AutocuracionAdversarialTests(_EstadoDelServidor):
    """Fase 1: descartes sin bloqueo, hilo del monitor y runners."""

    def test_n06_descartar_una_sesion_muerta_no_bloquea_el_ciclo(self):
        muerta = Mock()
        type(muerta).current_url = PropertyMock(side_effect=RuntimeError("Read timed out"))
        ui_server.monitor_driver = muerta
        soltar = threading.Event()
        with (
            patch("ui_server.release_driver", side_effect=lambda *_a, **_k: soltar.wait(5)),
            patch("ui_server.create_driver", return_value=Mock()),
        ):
            hilo = threading.Thread(target=ui_server._monitor_driver, args=(_config(), "edge", EDGE[1], DIRECCION))
            hilo.start()
            hilo.join(2)
            bloqueado = hilo.is_alive()
            soltar.set()
            hilo.join(6)
        self.assertFalse(bloqueado, "el descarte esperó a release_driver")

    def test_n07_una_excepcion_en_un_tick_no_mata_el_hilo_del_monitor(self):
        parada = Mock()
        parada.wait.side_effect = [False, False, True]
        with _monitor_aislado(), patch("ui_server.monitor_tick", side_effect=[RuntimeError("boom"), []]) as tick:
            ui_server.monitor_loop(_config(), parada)
        self.assertEqual(tick.call_count, 2)

    def test_n08_revive_fallido_no_reusa_la_sesion_liberada(self):
        from urllib3.exceptions import ReadTimeoutError

        leads = [{**dist_tests.LEAD, "lead_id": lead_id} for lead_id in sim.leads_sinteticos(3)]
        entrada = {"lead_id": leads[1]["lead_id"], "persona": "Ana", "status": "reasignado", "run_id": "r"}
        procesar = Mock(side_effect=[ReadTimeoutError(None, "/", "Read timed out."), entrada, entrada])
        sesiones = [dist_tests.FakeDriver(), RuntimeError("No se pudo conectar al navegador persistente")]
        with TemporaryDirectory() as tmp:
            codigo, _salida, resultados_path, _mocks = dist_tests.MainCycleMetricsTests._run_main(
                self, Path(tmp), leads=leads, process=procesar, drivers=sesiones
            )
            filas = json.loads(resultados_path.read_text(encoding="utf-8")) if resultados_path.exists() else []
        self.assertEqual(procesar.call_count, 1, "ningún lead posterior usa la sesión liberada")
        self.assertNotEqual(codigo, 0)
        restantes = {lead["lead_id"] for lead in leads[1:]}
        self.assertFalse([fila for fila in filas if fila["lead_id"] in restantes and fila["status"] == "error"])

    def test_n09_ventana_perdida_no_es_sesion_muerta(self):
        ventana = RuntimeError("no such window: target window already closed")
        self.assertFalse(browser_factory.is_driver_wedge(ventana))
        self.assertTrue(browser_factory.is_window_lost(ventana))
        self.assertTrue(browser_factory.is_driver_wedge(RuntimeError("invalid session id")))


class ReinicioSeguroAdversarialTests(_EstadoDelServidor):
    """Fase 2: reinicio con bot vivo, calentamiento y reinicio fallido."""

    def test_n10_lanzar_un_bot_no_reinicia_el_navegador_de_otro_bot_vivo(self):
        ui_server.running_operations["documentacion"] = _operacion_viva()
        with (
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=False),
            patch("ui_server.debugger_session_attachable", return_value=False),
            patch("ui_server.restart_browser") as reiniciar,
        ):
            error = ui_server._ensure_browser_ready(_config(), "/run-close")
        reiniciar.assert_not_called()
        self.assertIsNotNone(error)

    def test_n11_calentamiento_exige_tiempo_minimo_pestanas_y_salesforce(self):
        evaluar = browser_factory.evaluar_calentamiento
        casos = [
            ((5, True, True), "calentando"),
            ((25, False, True), "calentando"),
            ((25, True, False), "calentando"),
            ((25, True, True), "listo"),
            ((121, True, False), "calentamiento_fallido"),
            ((121, True, True), "listo"),
        ]
        for (segundos, pestanas, salesforce), esperado in casos:
            with self.subTest(segundos=segundos, pestanas=pestanas, salesforce=salesforce):
                self.assertEqual(evaluar(segundos, pestanas, salesforce), esperado)

    def test_n12_incidente_del_5_de_diciembre_bot_no_sale_contra_navegador_frio(self):
        tarea = {"route": "/run-laboratorio", "operation": "laboratorio", "enqueued_at": "2026-12-05T14:22:10Z"}
        with (
            patch("ui_server.estado_calentamiento", return_value="calentando", create=True),
            patch("ui_server.load_config", return_value=_config()),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.broadcast_event"),
            patch("ui_server.start_operation_run", return_value=True) as arrancar,
        ):
            with ui_server.run_lock:
                ui_server.pending_operations.append(tarea)
                ui_server._drain_pending_locked()
        arrancar.assert_not_called()
        self.assertEqual(ui_server.pending_operations, [tarea], "la corrida sigue encolada")

    def test_n13_el_monitor_no_se_adjunta_durante_el_calentamiento(self):
        with (
            _monitor_aislado(),
            _navegador() as mocks,
            patch("ui_server.estado_calentamiento", return_value="calentando", create=True),
        ):
            ui_server.monitor_tick(_config())
            mocks["create_driver"].assert_not_called()

    def test_n14_reinicio_que_no_abre_el_puerto_se_avisa(self):
        with (
            _monitor_aislado(),
            patch("ui_server.detect_browser", return_value=EDGE),
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.dedicated_profile_pids", return_value=[]),
            patch("ui_server.subprocess.run"),
            patch("ui_server.launch_persistent_browser"),
            patch("ui_server.wait_for_debugger", return_value=False),
            patch("ui_server.broadcast_event") as emitir,
        ):
            ui_server.restart_browser(_config())
        avisos = [json.dumps(llamada.args[0], ensure_ascii=False) for llamada in emitir.call_args_list]
        self.assertTrue([aviso for aviso in avisos if "reinicio_fallido" in aviso], avisos)


class TurnosEnElServidorAdversarialTests(_EstadoDelServidor):
    """Fase 3: el monitor no se pausa por un bot y corre un bot a la vez."""

    def test_n15_el_monitor_cicla_aunque_haya_un_bot_corriendo(self):
        ui_server.running_operations["distribucion"] = _operacion_viva()
        with _monitor_aislado() as raiz, _navegador() as mocks, patch("ui_server.TURNOS_ACTIVOS", True, create=True):
            ui_server.monitor_tick(_config())
            mocks["run_cycle"].assert_called_once()
            self.assertNotEqual(_motivo_de_pausa(raiz), "run_activo")

    def test_n16_un_bot_distinto_se_encola_mientras_otro_corre(self):
        ui_server.running_operations["documentacion"] = _operacion_viva()
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.make_handler("token-x"))
        hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{servidor.server_address[1]}/run-close",
            method="POST",
            headers={"X-Bot-Token": "token-x"},
        )
        with (
            _monitor_aislado(),
            patch("ui_server.TURNOS_ACTIVOS", True, create=True),
            patch("ui_server.load_config", return_value=_config()),
            patch("ui_server._ensure_browser_ready", return_value=None),
            patch("ui_server.broadcast_event"),
            patch("ui_server._start_run", return_value=(202, None)) as arrancar,
        ):
            try:
                with urllib.request.urlopen(pedido) as respuesta:
                    cuerpo = json.loads(respuesta.read())
            except urllib.error.HTTPError as error:
                cuerpo = json.loads(error.read())
        arrancar.assert_not_called()
        self.assertEqual(cuerpo.get("status"), "encolado")


class AlertasYWhatsAppAdversarialTests(unittest.TestCase):
    """Fases 4 y 5: regla de alerta y atomicidad del diario de WhatsApp."""

    def test_n17_alerta_sin_vigilancia_solo_en_franja_encendido_y_pasados_5_minutos(self):
        import monitor_store

        regla = monitor_store.sin_vigilancia
        self.assertTrue(regla(301, en_franja=True, encendido=True))
        self.assertFalse(regla(299, en_franja=True, encendido=True))
        self.assertFalse(regla(3600, en_franja=False, encendido=True))
        self.assertFalse(regla(3600, en_franja=True, encendido=False))

    def test_n18_confirmacion_de_whatsapp_no_queda_a_medias(self):
        import document_wa_sent
        from laboratory_store import LaboratoryStore

        campana, lead = "campana-sintetica", sim.leads_sinteticos(1)[0]
        with TemporaryDirectory() as tmp:
            store = LaboratoryStore(Path(tmp) / "laboratorio.sqlite3", org_source="org-sintetica")
            store.ensure_campaign(campana)
            store.begin_operation(campana, lead, "selenium", next_int=1, attempt_line="1 INT sintético")
            antes = store.get_operation(campana, lead)["send_status"]
            with closing(store._connect()) as conexion:
                conexion.execute(
                    "CREATE TRIGGER falla_inyectada BEFORE INSERT ON send_reservations"
                    " BEGIN SELECT RAISE(ABORT, 'falla inyectada'); END"
                )
                conexion.commit()
            with self.assertRaises(sqlite3.DatabaseError):
                document_wa_sent.mark_confirmed(store, campana, lead, "motivo sintético")
            despues = store.get_operation(campana, lead)["send_status"]
        self.assertEqual(despues, antes, "la operación quedó confirmada sin su reserva")


class LaboratorioEnvioAdversarialTests(unittest.TestCase):
    """Escalera de confirmación del envío WhatsApp (toast → Relacionado →
    recarga + Relacionado → un reintento): cada caso ataca el riesgo de
    duplicar el mensaje o de dejar al lead en un estado intermedio opaco."""

    def test_a01_un_crash_en_el_clic_del_reintento_deja_el_lead_bloqueado(self):
        """El reintento también reserva antes de clicar: si el proceso muere
        entre la reserva y el clic, la próxima corrida lo ve indeterminado —
        jamás un reenvío a ciegas."""
        import run_laboratory_queue as lab

        class CrashaEnReintento(lab_tests.FakeBrowser):
            def guarded_click_whatsapp(self, expected_lead_id):
                if self.wa_clicks >= 1:
                    raise RuntimeError("proceso muerto entre reserva y clic")
                return super().guarded_click_whatsapp(expected_lead_id)

        with TemporaryDirectory() as tmp:
            store = lab_tests.tmp_store(tmp)
            browser = CrashaEnReintento(lab_tests.ar_fields(), toast=False)
            with self.assertRaises(RuntimeError):
                lab.send_for_lead(
                    browser, lab_tests.LEAD, lab_tests.CONFIG, store, "camp-adv"
                )
            blocked, reason = store.is_blocked("camp-adv", lab_tests.LEAD["lead_id"])
        self.assertTrue(blocked)
        self.assertIn("reserva", reason, "la reserva del clic debe seguir bloqueando")

    def test_a02_un_reload_fallido_no_habilita_el_reintento(self):
        """Recarga que explota: la ausencia no quedó probada → no hay
        reenvío. El lead queda terminal y la evidencia guarda el error."""
        import run_laboratory_queue as lab
        from selenium.common.exceptions import WebDriverException

        class RecargaRota(lab_tests.FakeBrowser):
            def reload(self, timeout):
                super().reload(timeout)
                raise WebDriverException("sesión caída al recargar")

        with TemporaryDirectory() as tmp:
            store = lab_tests.tmp_store(tmp)
            browser = RecargaRota(lab_tests.ar_fields(), toast=False)
            outcome = lab.send_for_lead(
                browser, lab_tests.LEAD, lab_tests.CONFIG, store, "camp-adv"
            )
            op = store.get_operation("camp-adv", lab_tests.LEAD["lead_id"])
        self.assertEqual(browser.wa_clicks, 1, "reenvió sin haber probado la ausencia")
        self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")
        evidence = json.loads(op.get("evidence") or "{}")
        estado = (evidence.get("related_post_recarga") or {}).get("state", "")
        self.assertTrue(estado.startswith("error:"), estado)

    def test_a03_un_estado_ambiguo_post_recarga_nunca_habilita_reintento(self):
        """``sin_tab`` (la lista ni siquiera se pudo leer) no prueba la
        ausencia: el flujo jamás reenvía sobre una lectura inconclusa."""
        import run_laboratory_queue as lab

        with TemporaryDirectory() as tmp:
            store = lab_tests.tmp_store(tmp)
            browser = lab_tests.FakeBrowser(lab_tests.ar_fields(), toast=False)
            browser.related = [{"state": "sin_lista"}, {"state": "sin_tab"}]
            outcome = lab.send_for_lead(
                browser, lab_tests.LEAD, lab_tests.CONFIG, store, "camp-adv"
            )
        self.assertEqual(browser.wa_clicks, 1, "sin_tab habilitó un reenvío a ciegas")
        self.assertEqual(outcome["status"], "documentado_wa_no_confirmado")

    def test_a04_el_rechequeo_post_recarga_rescata_un_indeterminado(self):
        """Señales contradictorias, pero la fila fresca aparece tras
        recargar: el re-chequeo confirma sin reenviar."""
        import run_laboratory_queue as lab

        with TemporaryDirectory() as tmp:
            store = lab_tests.tmp_store(tmp)
            browser = lab_tests.FakeBrowser(
                lab_tests.ar_fields(),
                evidences=[
                    {"outcome": "indeterminado", "reason": "senales_contradictorias", "events": []}
                ],
            )
            browser.related = [
                {"state": "sin_lista"},
                {
                    "state": "confirmado",
                    "row": ["a4n", "Jose", "17/12/2026 12:00", "Waiting Whatsapp Confirmation"],
                },
            ]
            outcome = lab.send_for_lead(
                browser, lab_tests.LEAD, lab_tests.CONFIG, store, "camp-adv"
            )
        self.assertEqual(outcome["status"], "documentado_enviado")
        self.assertEqual(browser.wa_clicks, 1, "confirmado por re-chequeo no debe reenviar")


class CierreDeTabsAdversarialTests(unittest.TestCase):
    """Ataques al cierre de workspace tabs (corrida 17-dic: ~15 tabs viejas
    hicieron que el panel CTI montara su contenido en segundo plano).

    El peligro del feature es cerrar lo que no es: una "x" ajena (toast,
    tabset interno, tab inactiva), un diálogo confirmado por error, o una
    acción cosmética matando la corrida desde un ``finally``."""

    def test_ct01_la_x_solo_se_clickea_dentro_de_la_tab_activa(self):
        """Contrato del selector (bug in-situ 18-dic): buscar closers
        sueltos y chequear ``ancestors`` clickeó la PRIMERA tab del DOM
        (la bandeja "LEADS ARG") — contenedores compartidos como
        ``SECTION.tabContent.active`` también matchean "activo". El orden
        correcto: elegir el tab-item activo primero, buscar el closer
        DENTRO de él."""
        import lead_monitor

        script = lead_monitor.CONSOLE_TAB_CLOSE_SCRIPT
        elegir = script.index("tabItems.filter(isActiveConsoleTab)")
        dentro = script.index("collect(selected, new Set(), descendants)")
        clic = script.index("closer.click()")
        self.assertLess(elegir, dentro)
        self.assertLess(dentro, clic, "el clic exige el closer dentro de la tab elegida")

    def test_ct11_la_primera_tab_del_dom_no_es_la_activa(self):
        """Réplica del bug in-situ: LEADS ARG era el primer item del DOM
        y su closer ganaba por orden. La selección desempata por
        ``aria-selected='true'`` (la tab realmente enfocada, propia o en
        un descendiente) y por nivel workspace sobre subtab."""
        import lead_monitor

        script = lead_monitor.CONSOLE_TAB_CLOSE_SCRIPT
        self.assertIn("aria-selected", script)
        self.assertIn("context-bar__item", script)
        self.assertIn("sub-tabs__item", script)
        self.assertLess(script.index("aria-selected"), script.index("closer.click()"))

    def test_ct02_una_tab_inactive_no_cuenta_como_activa(self):
        """La clase ``inactive`` contiene "active" de substring: sin el borde
        de palabra ``\\b`` una tab inactiva pasaría por activa y su "x" se
        clickearía sobre la ficha equivocada."""
        import lead_monitor

        self.assertIn(r"\bactive\b", lead_monitor.CONSOLE_TAB_CLOSE_SCRIPT)

    def test_ct03_el_confirmador_nunca_acepta_cancelar(self):
        """El diálogo "cambios sin guardar" ofrece Cancelar además de
        Descartar/Salir: aceptar Cancelar aborta el cierre y deja el modal
        abierto bloqueando la ficha — peor que la tab suelta."""
        import lead_monitor

        script = lead_monitor.CONSOLE_TAB_DISMISS_SCRIPT
        self.assertNotIn("cancelar", script)
        self.assertNotIn("cancel", script)

    def test_ct04_solo_controles_clicables_cierran_la_tab(self):
        """Un div suelto con texto "close" en el DOM no es candidato: los
        closers se limitan a button/[role=button]/icon/span/a."""
        import lead_monitor

        self.assertIn(
            "el.matches('button, [role=\"button\"], lightning-primitive-icon, lightning-icon, span, a')",
            lead_monitor.CONSOLE_TAB_CLOSE_SCRIPT,
        )

    def test_ct05_sin_tab_activa_no_se_busca_dialogo_ni_se_toca_nada(self):
        """Respuestas hostiles del eval (None, basura, 'sin_cierre'): sin
        clic previo no hay confirmación que aceptar — el dismiss solo corre
        tras un 'clicked' real."""
        import lead_monitor

        for outcome_hostil in (None, "sin_tab_activa", "sin_cierre", {}, 0):
            with patch("lead_monitor.execute_in_any_frame", return_value=outcome_hostil) as ejec:
                resultado = lead_monitor.close_console_tab(Mock())
            self.assertNotIn(resultado, ("cerrada", "cerrada_confirmada"), outcome_hostil)
            self.assertEqual(ejec.call_count, 1, f"{outcome_hostil!r} no debió disparar el dismiss")

    def test_ct06_una_excepcion_en_la_x_no_mata_la_corrida(self):
        """El cierre corre desde ``finally``: si el eval explota con algo que
        no es WebDriverException (canal CDP cortado, driver raro), igual
        vuelve 'error' — una acción cosmética jamás mata el lote."""
        import lead_monitor

        for excepcion in (RuntimeError("cdp caido"), AttributeError("driver raro"), ValueError("x")):
            with patch("lead_monitor.execute_in_any_frame", side_effect=excepcion):
                self.assertEqual(lead_monitor.close_console_tab(Mock()), "error")

    def test_ct07_un_error_en_el_dismiss_no_revierte_el_cierre(self):
        """La tab ya se clickeó: si la búsqueda del diálogo explota, el
        resultado es 'cerrada' igual — no hay reintento ni propagación."""
        import lead_monitor

        with patch(
            "lead_monitor.execute_in_any_frame",
            side_effect=["clicked", RuntimeError("dom se fue")],
        ):
            self.assertEqual(lead_monitor.close_console_tab(Mock()), "cerrada")

    def test_ct08_el_lead_termina_registrado_aunque_la_tab_explote(self):
        """Lead procesado OK pero el cierre devuelve 'error': el entry sale
        con su status real — el fracaso cosmético no se confunde con un
        fallo del lead."""
        import run_distribucion_queue as dist

        with TemporaryDirectory() as tmp:
            results = Path(tmp) / "res.json"
            driver = dist_tests.FakeDriver()
            driver.execute_script = Mock(side_effect=RuntimeError("cdp caido"))
            with patch.multiple(
                dist,
                open_record=Mock(),
                wait_record_owner=Mock(return_value="Ana Perez"),
            ):
                entry = dist.distribute_one_lead(
                    driver,
                    dist_tests.LEAD,
                    dist_tests.CONFIG,
                    dist_tests.INGRESO,
                    results,
                    Path(tmp) / "caps",
                    Mock(),
                    "run_adv",
                )
            self.assertEqual(entry["status"], "ya_asignado")
            self.assertEqual(
                json.loads(results.read_text(encoding="utf-8"))[0]["status"], "ya_asignado"
            )

    def test_ct09_si_la_ficha_no_abre_la_tab_activa_es_ajena_y_no_se_cierra(self):
        """``open_record`` que explota deja activa cualquier tab (la cola,
        la ficha previa del operario): cerrar ahí destruiría trabajo ajeno.
        El close nunca corre si la ficha no llegó a abrirse."""
        import run_distribucion_queue as dist
        from selenium.common.exceptions import TimeoutException

        cerrar = Mock()
        with TemporaryDirectory() as tmp:
            with patch.multiple(
                dist,
                open_record=Mock(side_effect=TimeoutException("wedge")),
                close_console_tab=cerrar,
                capture_failure=Mock(return_value=Path(tmp) / "cap.png"),
            ):
                entry = dist.distribute_one_lead(
                    dist_tests.FakeDriver(),
                    dist_tests.LEAD,
                    dist_tests.CONFIG,
                    dist_tests.INGRESO,
                    Path(tmp) / "res.json",
                    Path(tmp) / "caps",
                    Mock(),
                    "run_adv",
                )
        self.assertEqual(entry["status"], "lead_inaccesible")
        cerrar.assert_not_called()

    def test_ct10_cada_lead_cierra_aunque_el_procesamiento_explote(self):
        """reassign_owner levanta WebDriverException a mitad del lead: el
        finally cierra la tab igual — una ficha que falla no puede dejar
        su tab acumulada empeorando el render del panel del siguiente."""
        import run_distribucion_queue as dist
        from selenium.common.exceptions import WebDriverException

        cerrar = Mock(return_value="cerrada")
        with TemporaryDirectory() as tmp:
            with (
                patch.multiple(
                    dist,
                    open_record=Mock(),
                    wait_record_owner=Mock(return_value="Ana Perez"),
                    reassign_owner=Mock(side_effect=WebDriverException("boom")),
                    close_console_tab=cerrar,
                ),
                self.assertRaises(WebDriverException),
            ):
                dist.distribute_one_lead(
                    dist_tests.FakeDriver(),
                    {**dist_tests.LEAD, "persona": "Otro Destino"},
                    dist_tests.CONFIG,
                    dist_tests.INGRESO,
                    Path(tmp) / "res.json",
                    Path(tmp) / "caps",
                    Mock(),
                    "run_adv",
                )
        cerrar.assert_called_once()


if __name__ == "__main__":
    unittest.main()
