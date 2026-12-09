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
except ImportError:  # corrida por id: python -m unittest tests.test_adversarial_navegador
    from tests import sinteticos as sim
    from tests import test_run_distribucion_queue as dist_tests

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

    @pendiente(fase=1, tarea="1.2")
    def test_n01_error_ajeno_con_la_palabra_navegador_no_es_navegador_trabado(self):
        with _monitor_aislado() as raiz, _navegador(run_cycle=ValueError("configuración del navegador inválida")):
            ui_server.monitor_tick(_config())
            self.assertEqual(_motivo_de_pausa(raiz), "error:ValueError")
            self.assertIsNotNone(ui_server.monitor_driver, "la sesión sana no se descarta")

    @pendiente(fase=1, tarea="1.1")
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

    @pendiente(fase=1, tarea="1.2")
    def test_n03_el_fallo_dominante_se_detecta_por_tipo_sin_depender_del_texto(self):
        fallo = browser_factory.BrowserAttachError("sin sesión", wedged=True)
        with _monitor_aislado() as raiz, _navegador(create_driver=fallo):
            ui_server.monitor_tick(_config())
            self.assertEqual(_motivo_de_pausa(raiz), "navegador_trabado")

    @pendiente(fase=1, tarea="1.3")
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

    @pendiente(fase=1, tarea="1.4")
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

    @pendiente(fase=1, tarea="1.5")
    def test_n07_una_excepcion_en_un_tick_no_mata_el_hilo_del_monitor(self):
        parada = Mock()
        parada.wait.side_effect = [False, False, True]
        with _monitor_aislado(), patch("ui_server.monitor_tick", side_effect=[RuntimeError("boom"), []]) as tick:
            ui_server.monitor_loop(_config(), parada)
        self.assertEqual(tick.call_count, 2)

    @pendiente(fase=1, tarea="1.6")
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

    @pendiente(fase=1, tarea="1.7")
    def test_n09_ventana_perdida_no_es_sesion_muerta(self):
        ventana = RuntimeError("no such window: target window already closed")
        self.assertFalse(browser_factory.is_driver_wedge(ventana))
        self.assertTrue(browser_factory.is_window_lost(ventana))
        self.assertTrue(browser_factory.is_driver_wedge(RuntimeError("invalid session id")))


class ReinicioSeguroAdversarialTests(_EstadoDelServidor):
    """Fase 2: reinicio con bot vivo, calentamiento y reinicio fallido."""

    @pendiente(fase=2, tarea="2.1")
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

    @pendiente(fase=2, tarea="2.2")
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

    @pendiente(fase=2, tarea="2.3")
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

    @pendiente(fase=2, tarea="2.3")
    def test_n13_el_monitor_no_se_adjunta_durante_el_calentamiento(self):
        with (
            _monitor_aislado(),
            _navegador() as mocks,
            patch("ui_server.estado_calentamiento", return_value="calentando", create=True),
        ):
            ui_server.monitor_tick(_config())
            mocks["create_driver"].assert_not_called()

    @pendiente(fase=2, tarea="2.4")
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

    @pendiente(fase=3, tarea="3.5")
    def test_n15_el_monitor_cicla_aunque_haya_un_bot_corriendo(self):
        ui_server.running_operations["distribucion"] = _operacion_viva()
        with _monitor_aislado() as raiz, _navegador() as mocks, patch("ui_server.TURNOS_ACTIVOS", True, create=True):
            ui_server.monitor_tick(_config())
            mocks["run_cycle"].assert_called_once()
            self.assertNotEqual(_motivo_de_pausa(raiz), "run_activo")

    @pendiente(fase=3, tarea="3.5")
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

    @pendiente(fase=4, tarea="4.2")
    def test_n17_alerta_sin_vigilancia_solo_en_franja_encendido_y_pasados_5_minutos(self):
        import monitor_store

        regla = monitor_store.sin_vigilancia
        self.assertTrue(regla(301, en_franja=True, encendido=True))
        self.assertFalse(regla(299, en_franja=True, encendido=True))
        self.assertFalse(regla(3600, en_franja=False, encendido=True))
        self.assertFalse(regla(3600, en_franja=True, encendido=False))

    @pendiente(fase=5, tarea="5.1")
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


if __name__ == "__main__":
    unittest.main()
