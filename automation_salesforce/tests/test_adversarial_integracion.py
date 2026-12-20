"""Pruebas adversariales de integración local (cambio resiliencia-navegador-turnos).

Completan a ``test_adversarial_navegador``: aislamiento del historial, apertura,
testigo dentro del código productivo, alertas y una corrida conjunta de monitor
y bot con el testigo real midiendo exclusión y sobrecosto.

Todas usan datos sintéticos y navegador simulado: no abren Edge ni tocan
Salesforce. Están marcadas ``@pendiente`` (hoy son fallos esperados).

ATENCIÓN para quien las ejecute: este archivo se escribió sin ejecutarlo (solo
pasó lint y compilación). Si una prueba falla después de implementar su tarea,
revisar primero el andamiaje de la prueba contra el contrato de design.md D12.
"""

from __future__ import annotations

import os
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import ui_server

try:
    import sinteticos as sim
    import test_adversarial_navegador as base
    import test_run_distribucion_queue as dist_tests
except ImportError:  # corrida por id: python -m unittest tests.test_adversarial_integracion
    from tests import sinteticos as sim
    from tests import test_adversarial_navegador as base
    from tests import test_run_distribucion_queue as dist_tests

pendiente = sim.pendiente
BANDEJA = {"code": "AR", "url": "https://sf.example/lightning/r/Report/00O1/view", "tz_offset": 0}


def _entrada(lead: dict) -> dict:
    return {"lead_id": lead["lead_id"], "persona": "Ana", "status": "reasignado", "run_id": "r", "elapsed_seconds": 0.1}


def _leads(cantidad: int) -> list[dict]:
    return [{**dist_tests.LEAD, "lead_id": lead_id} for lead_id in sim.leads_sinteticos(cantidad)]


def _correr_distribucion(caso, raiz: Path, leads, procesar, testigo, sesiones=None):
    """Corre el ``main`` real del bot de distribución con todo simulado."""
    raiz.mkdir(parents=True, exist_ok=True)
    return dist_tests.MainCycleMetricsTests._run_main(
        caso,
        raiz,
        leads=leads,
        process=Mock(side_effect=procesar),
        drivers=sesiones,
        mocks={"open_lease": Mock(return_value=testigo)},
    )


class AislamientoAdversarialTests(base._EstadoDelServidor):
    """Fases 0 y 1: la suite no contamina datos reales y nada bloquea."""

    def test_i01_el_historial_se_puede_redirigir_fuera_de_los_datos_reales(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DOCUMENTADOR_HISTORY_DIR": tmp}):
            self.assertEqual(ui_server._monitor_history_dir(base._config()), Path(tmp))

    def test_i02_el_reintento_de_la_apertura_no_bloquea_al_descartar_la_sesion(self):
        ui_server.monitor_driver = Mock()
        soltar = threading.Event()
        rango = (datetime(2026, 12, 1), datetime(2026, 12, 2))
        with (
            base._monitor_aislado(),
            patch("ui_server._apertura_bandeja", return_value=BANDEJA),
            patch("ui_server.parse_apertura_range", return_value=rango),
            patch("ui_server._attach_monitor_driver", return_value=Mock()),
            patch("ui_server.open_report", side_effect=[RuntimeError("Read timed out"), None]),
            patch("ui_server.report_session_lost", return_value=False),
            patch("ui_server.read_bandeja_leads", return_value=(0, [])),
            patch("ui_server.release_driver", side_effect=lambda *_a, **_k: soltar.wait(5)),
        ):
            argumentos = (base._config(), "AR", "2026-12-01T00:00", "2026-12-02T00:00")
            hilo = threading.Thread(target=ui_server.apertura_preview, args=argumentos)
            hilo.start()
            hilo.join(2)
            bloqueado = hilo.is_alive()
            soltar.set()
            hilo.join(6)
        self.assertFalse(bloqueado, "la apertura esperó a release_driver con el lock de ciclo tomado")

    def test_i03_no_se_sondea_con_un_adjunte_si_el_monitor_ciclo_bien_hace_poco(self):
        with (
            patch.object(ui_server, "last_ok_cycle_monotonic", time.monotonic(), create=True),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True) as sonda,
        ):
            error = ui_server._ensure_browser_ready(base._config(), "/run")
        self.assertIsNone(error)
        sonda.assert_not_called()

    def test_i04_si_el_monitor_no_ciclo_hace_poco_la_sonda_se_conserva(self):
        hace_mucho = time.monotonic() - 3600
        with (
            patch.object(ui_server, "last_ok_cycle_monotonic", hace_mucho, create=True),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True) as sonda,
        ):
            ui_server._ensure_browser_ready(base._config(), "/run")
        sonda.assert_called_once()
        self.assertTrue(hasattr(ui_server, "last_ok_cycle_monotonic"), "falta el registro del último ciclo correcto")

    def _preview_confirmable(self, ids) -> None:
        ui_server.apertura_previews["previa-adversarial"] = {
            "bandeja": "AR",
            "desde": "2026-12-01T00:00",
            "hasta": "2026-12-02T00:00",
            "elegibles": set(ids),
            "creado": time.monotonic(),
            "consumido": False,
        }

    def _invariantes_de_salida(self):
        """Ni la pausa global ni el lock de ciclo pueden quedar tomados."""
        self.assertFalse(ui_server.monitor_cycle_active, "la pausa global quedó clavada (run_activo eterno)")
        self.assertTrue(ui_server.cycle_lock.acquire(blocking=False), "el lock de ciclo quedó tomado")
        ui_server.cycle_lock.release()

    def test_i15_el_adjunte_roto_del_confirm_no_clava_la_pausa_global(self):
        """Si el navegador no se deja adjuntar en apertura_confirm, la falla
        original se propaga (nada de UnboundLocalError por 'testigo' sin
        asignar) y monitor_cycle_active vuelve a False — con el flag clavado
        todos los runners quedan pausados para siempre."""
        ids = sim.leads_sinteticos(2)
        self._preview_confirmable(ids)
        with (
            base._monitor_aislado() as raiz,
            patch("ui_server._apertura_bandeja", return_value=BANDEJA),
            patch("ui_server._apertura_store_dir", return_value=raiz / "apertura"),
            patch("ui_server._attach_monitor_driver", side_effect=base._fallo_de_adjunte()),
        ):
            with self.assertRaises(Exception) as ctx:
                ui_server.apertura_confirm(base._config(), "previa-adversarial", ids)
        self.assertNotIsInstance(ctx.exception, NameError)
        self._invariantes_de_salida()

    def test_i16_un_lote_que_no_se_puede_crear_tampoco_clava_la_pausa(self):
        """Un fallo de disco en create_lote ocurre antes del try interno:
        mismo invariante — pausa global y lock liberados."""
        ids = sim.leads_sinteticos(2)
        self._preview_confirmable(ids)
        with (
            base._monitor_aislado() as raiz,
            patch("ui_server._apertura_bandeja", return_value=BANDEJA),
            patch("ui_server._apertura_store_dir", return_value=raiz / "apertura"),
            patch("ui_server.apertura_store") as almacen,
        ):
            almacen.create_lote.side_effect = OSError("disco lleno")
            with self.assertRaises(OSError):
                ui_server.apertura_confirm(base._config(), "previa-adversarial", ids)
        self._invariantes_de_salida()

    def test_i17_un_acquire_que_falla_en_preview_libera_el_lock_de_ciclo(self):
        """acquire_wait puede lanzar (lease SQLite ocupado): si sale antes
        del try, el cycle_lock queda tomado para siempre y mata preview,
        confirm y el ciclo del monitor."""
        rango = (datetime(2026, 12, 1), datetime(2026, 12, 2))
        with (
            base._monitor_aislado(),
            patch("ui_server._apertura_bandeja", return_value=BANDEJA),
            patch("ui_server.parse_apertura_range", return_value=rango),
            patch("ui_server.TURNOS_ACTIVOS", True, create=True),
            patch("ui_server.acquire_wait", side_effect=RuntimeError("lease ocupada")),
        ):
            with self.assertRaises(RuntimeError):
                ui_server.apertura_preview(base._config(), "AR", "a", "b")
        self._invariantes_de_salida()


class TestigoEnElProductoAdversarialTests(base._EstadoDelServidor):
    """Fase 3: el código real cede el navegador entre leads y nunca a mitad."""

    def test_i05_el_bot_adquiere_antes_de_cada_lead_y_libera_al_terminarlo(self):
        testigo = sim.TestigoEspia()
        leads = _leads(4)

        def procesar(_sesion, lead, *_a, **_k):
            testigo.bitacora.append(("lead", lead["lead_id"]))
            return _entrada(lead)

        with TemporaryDirectory() as tmp:
            codigo, *_ = _correr_distribucion(self, Path(tmp) / "bot", leads, procesar, testigo)
        self.assertEqual(codigo, 0)
        self.assertEqual([e[1] for e in testigo.bitacora if e[0] == "lead"], [lead["lead_id"] for lead in leads])
        self.assertEqual(sim.problemas_de_cesion(testigo.bitacora, "bot"), [])

    def test_i06_un_lead_que_falla_igual_libera_el_testigo(self):
        testigo = sim.TestigoEspia()
        leads = _leads(3)

        def procesar(_sesion, lead, *_a, **_k):
            testigo.bitacora.append(("lead", lead["lead_id"]))
            if lead["lead_id"] == leads[1]["lead_id"]:
                raise ValueError("fallo sintético del lead")
            return _entrada(lead)

        with TemporaryDirectory() as tmp:
            _correr_distribucion(self, Path(tmp) / "bot", leads, procesar, testigo)
        self.assertEqual(sim.problemas_de_cesion(testigo.bitacora, "bot"), [])
        self.assertIsNone(testigo.current_holder())

    def test_i07_tras_un_reinicio_del_navegador_el_bot_recrea_la_sesion_antes_del_lead(self):
        testigo = sim.TestigoEspia()
        leads = _leads(2)
        primera, segunda = dist_tests.FakeDriver(), dist_tests.FakeDriver()
        usadas = []

        def procesar(sesion, lead, *_a, **_k):
            usadas.append(sesion)
            if len(usadas) == 1:
                testigo.bump_epoch()  # el navegador se reinició durante el primer lead
            return _entrada(lead)

        with TemporaryDirectory() as tmp:
            *_, mocks = _correr_distribucion(self, Path(tmp) / "bot", leads, procesar, testigo, [primera, segunda])
        self.assertEqual(mocks["create_driver"].call_count, 2)
        self.assertIs(usadas[1], segunda, "el segundo lead debe usar la sesión nueva")

    def test_i08_la_apertura_de_qualif_cede_el_navegador_entre_leads(self):
        testigo = sim.TestigoEspia()
        ids = sim.leads_sinteticos(3)
        ui_server.apertura_previews["previa-sintetica"] = {
            "bandeja": "AR",
            "desde": "2026-12-01T00:00",
            "hasta": "2026-12-02T00:00",
            "elegibles": set(ids),
            "creado": time.monotonic(),
            "consumido": False,
        }

        def tomar(_sesion, _config, _bandeja, lead_id, *_a, **_k):
            testigo.bitacora.append(("lead", lead_id))
            return ui_server.STATUS_TOMADO, "Analista Sintético", "", ""

        with (
            base._monitor_aislado() as raiz,
            patch("ui_server.open_lease", return_value=testigo, create=True),
            patch("ui_server.TURNOS_ACTIVOS", True, create=True),
            patch("ui_server._apertura_bandeja", return_value=BANDEJA),
            patch("ui_server._apertura_store_dir", return_value=raiz / "apertura"),
            patch("ui_server.apertura_store") as almacen,
            patch("ui_server._attach_monitor_driver", return_value=Mock()),
            patch("ui_server.take_lead", side_effect=tomar),
        ):
            almacen.create_lote.return_value = {"lote_id": "lote-sintetico"}
            ui_server.apertura_confirm(base._config(), "previa-sintetica", ids)
        self.assertEqual([e[1] for e in testigo.bitacora if e[0] == "lead"], ids)
        self.assertEqual(sim.problemas_de_cesion(testigo.bitacora, "apertura"), [])

    def test_i09_el_reinicio_toma_el_testigo_en_exclusivo_y_sube_el_epoch(self):
        testigo = sim.TestigoEspia()
        with (
            base._monitor_aislado(),
            patch("ui_server.open_lease", return_value=testigo, create=True),
            patch("ui_server.TURNOS_ACTIVOS", True, create=True),
            patch("ui_server.detect_browser", return_value=base.EDGE),
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.dedicated_profile_pids", return_value=[]),
            patch("ui_server.subprocess.run"),
            patch("ui_server.wait_for_debugger", return_value=True),
            patch("ui_server.wait_for_restored_tabs"),
            patch("ui_server.open_missing_tabs"),
            patch("ui_server.debugger_tab_targets", return_value=[]),
            patch("ui_server.close_stuck_debugger_targets"),
            patch("ui_server.broadcast_event"),
            patch(
                "ui_server.launch_persistent_browser",
                side_effect=lambda *_a, **_k: testigo.bitacora.append(("lanzar",)),
            ),
        ):
            ui_server.restart_browser(base._config())
        pasos = [evento[0] for evento in testigo.bitacora]
        self.assertEqual(testigo.epoch(), 1)
        self.assertIn("lanzar", pasos)
        self.assertLess(pasos.index("adquirir"), pasos.index("lanzar"), "relanzó sin tener el testigo")
        self.assertGreater(len(pasos) - 1 - pasos[::-1].index("liberar"), pasos.index("lanzar"))

    def test_i10_monitor_y_bot_reales_se_turnan_sin_pisarse_y_sin_sobrecosto(self):
        import browser_lease

        segundos_lead, segundos_ciclo, cantidad_leads, cantidad_ciclos = 0.05, 0.05, 20, 8
        tramos: list[tuple[str, float, float]] = []
        candado = threading.Lock()

        def trabajar(quien: str, segundos: float) -> None:
            inicio = time.perf_counter()
            time.sleep(segundos)
            with candado:
                tramos.append((quien, inicio, time.perf_counter()))

        def procesar(_sesion, lead, *_a, **_k):
            trabajar("bot", segundos_lead)
            return _entrada(lead)

        def ciclo(*_a, **_k):
            trabajar("monitor", segundos_ciclo)
            return []

        with TemporaryDirectory() as tmp, base._monitor_aislado():
            ruta = Path(tmp) / "browser_lease.sqlite3"
            abiertos: list = []

            def abrir(_config=None):
                lease = browser_lease.BrowserLease(ruta)
                abiertos.append(lease)
                return lease

            bot = threading.Thread(
                target=lambda: dist_tests.MainCycleMetricsTests._run_main(
                    self,
                    _carpeta(Path(tmp) / "bot"),
                    leads=_leads(cantidad_leads),
                    process=Mock(side_effect=procesar),
                    mocks={"open_lease": Mock(side_effect=abrir)},
                )
            )
            with (
                patch("ui_server.open_lease", side_effect=abrir, create=True),
                patch("ui_server.TURNOS_ACTIVOS", True, create=True),
                base._navegador(run_cycle=ciclo),
            ):
                inicio = time.perf_counter()
                bot.start()
                for _ in range(cantidad_ciclos):
                    ui_server.monitor_tick(base._config())
                bot.join(60)
                total = time.perf_counter() - inicio
            # Sin este cierre el tempfile no se puede borrar en Windows:
            # el handle sqlite sigue vivo hasta que el GC recolecta el lease.
            for lease in abiertos:
                lease.close()
        self.assertFalse(bot.is_alive(), "el bot no terminó")
        ordenados = sorted(tramos, key=lambda tramo: tramo[1])
        pisadas = [(a, b) for a, b in zip(ordenados, ordenados[1:]) if a[0] != b[0] and b[1] < a[2]]
        self.assertEqual(pisadas, [], "monitor y bot usaron el navegador a la vez")
        self.assertEqual(sum(1 for tramo in tramos if tramo[0] == "bot"), cantidad_leads)
        self.assertEqual(sum(1 for tramo in tramos if tramo[0] == "monitor"), cantidad_ciclos)
        trabajo = cantidad_leads * segundos_lead + cantidad_ciclos * segundos_ciclo
        self.assertLess(total, trabajo * 1.5 + 5.0, f"coordinar costó {total - trabajo:.1f} s de más")


def _carpeta(ruta: Path) -> Path:
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


class AlertasAdversarialTests(unittest.TestCase):
    """Fase 4: las alertas se activan una vez, se resuelven y no repiten avisos."""

    def test_i11_activar_dos_veces_la_misma_alerta_avisa_una_sola_vez(self):
        import monitor_store

        estado = monitor_store.default_state()
        self.assertTrue(monitor_store.activar_alerta(estado, "monitor_sin_vigilancia", "Revisá el navegador", 100.0))
        self.assertFalse(monitor_store.activar_alerta(estado, "monitor_sin_vigilancia", "Revisá el navegador", 160.0))
        activas = monitor_store.alertas_activas(estado)
        self.assertEqual([alerta["codigo"] for alerta in activas], ["monitor_sin_vigilancia"])
        self.assertEqual(activas[0]["desde"], 100.0, "la alerta conserva su inicio original")

    def test_i12_resolver_devuelve_la_duracion_y_resolver_de_nuevo_no_hace_nada(self):
        import monitor_store

        estado = monitor_store.default_state()
        monitor_store.activar_alerta(estado, "reinicio_fallido", "Abrí el navegador con INICIAR.bat", 100.0)
        resuelta = monitor_store.resolver_alerta(estado, "reinicio_fallido", 400.0)
        self.assertEqual(resuelta["duracion_s"], 300.0)
        self.assertEqual(monitor_store.alertas_activas(estado), [])
        self.assertIsNone(monitor_store.resolver_alerta(estado, "reinicio_fallido", 500.0))

    def test_i13_las_alertas_sobreviven_a_guardar_y_leer_el_estado(self):
        import monitor_store

        estado = monitor_store.default_state()
        monitor_store.activar_alerta(estado, "sesion_salesforce_vencida", "Iniciá sesión en Salesforce", 50.0)
        with TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "monitor_state.json"
            monitor_store.save_state(ruta, estado)
            leido = monitor_store.load_state(ruta)
        self.assertEqual(
            [alerta["codigo"] for alerta in monitor_store.alertas_activas(leido)], ["sesion_salesforce_vencida"]
        )

    def test_i14_el_evento_de_alerta_no_lleva_datos_del_lead(self):
        import monitor_history

        with TemporaryDirectory() as tmp:
            evento = monitor_history.registrar_alerta(Path(tmp), "monitor_sin_vigilancia", "activa", origen={})
        self.assertEqual(
            (evento["tipo"], evento["codigo"], evento["estado"]), ("alerta", "monitor_sin_vigilancia", "activa")
        )
        self.assertFalse({"lead_id", "nombre", "telefono", "email"} & set(evento))


if __name__ == "__main__":
    unittest.main()
