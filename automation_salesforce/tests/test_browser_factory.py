import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import browser_factory
from browser_factory import (
    _create_driver_with_timeout,
    _same_site,
    create_driver,
    debugger_tab_urls,
    is_driver_wedge,
    launch_persistent_browser,
    open_missing_tabs,
    open_url_in_browser,
    release_driver,
)


class FakeDriver:
    def __init__(self, attached=False):
        self.attached_to_persistent_browser = attached
        self.quit_called = False
        self.close_called = False

    def quit(self):
        self.quit_called = True

    def close(self):
        self.close_called = True


class BrowserFactoryTests(unittest.TestCase):
    def test_release_driver_quits_a_browser_it_opened(self):
        driver = FakeDriver(attached=False)

        release_driver(driver)

        self.assertTrue(driver.quit_called)

    def test_release_driver_frees_the_session_of_an_attached_browser(self):
        # quit() en un driver adjunto no cierra la ventana (no la creó el
        # driver): libera la sesión y mata al chromedriver huérfano.
        driver = FakeDriver(attached=True)

        release_driver(driver)

        self.assertTrue(driver.quit_called)
        self.assertTrue(driver.close_called)

    def test_debugger_is_listening_rejects_unreachable_address(self):
        self.assertFalse(browser_factory.debugger_is_listening("127.0.0.1:1", 0.2))

    def test_debugger_is_listening_rejects_malformed_address(self):
        self.assertFalse(browser_factory.debugger_is_listening("sin-puerto", 0.2))

    def test_launch_persistent_browser_appends_urls(self):
        with patch("browser_factory.subprocess.Popen") as popen:
            launch_persistent_browser(
                Path("msedge.exe"),
                Path("perfil"),
                "127.0.0.1:9222",
                ["https://salesforce", "http://127.0.0.1:8765/"],
            )
        command = popen.call_args.args[0]
        self.assertIn("--remote-debugging-port=9222", command)
        self.assertEqual(command[-2:], ["https://salesforce", "http://127.0.0.1:8765/"])

    def test_open_url_reuses_the_dedicated_profile(self):
        with patch("browser_factory.subprocess.Popen") as popen:
            open_url_in_browser(Path("msedge.exe"), Path("perfil"), "http://127.0.0.1:8765/")
        command = popen.call_args.args[0]
        self.assertIn("--user-data-dir=perfil", command)
        self.assertEqual(command[-1], "http://127.0.0.1:8765/")

    def test_driver_creation_abandons_a_hung_session(self):
        with (
            self.assertRaisesRegex(RuntimeError, "no respondió"),
            patch("browser_factory._kill_orphaned_driver_processes") as kill,
        ):
            _create_driver_with_timeout(lambda options: time.sleep(5), object(), 0.05)
        kill.assert_called_once()

    def test_kill_orphaned_solo_mata_el_driver_huerfano(self):
        """Un attach colgado no puede matar los drivers de las sesiones
        sanas: el ``taskkill /IM msedgedriver.exe /F`` global tumbaba al
        monitor y a otros attaches en vuelo — cada wedge cascada
        (18-dic: apertura+monitor+distribución cayendo juntas). El kill
        apunta solo a los PIDs de drivers hijos nuevos de este proceso."""
        with (
            patch(
                "browser_factory._driver_child_pids",
                side_effect=[{100}, {100, 200}],
            ),
            patch("browser_factory.subprocess.run") as run,
        ):
            try:
                _create_driver_with_timeout(lambda options: time.sleep(5), object(), 0.05)
            except RuntimeError:
                pass
        self.assertEqual(run.call_count, 1)
        command = run.call_args.args[0]
        self.assertIn("/PID", command)
        self.assertIn("200", [str(part) for part in command])
        self.assertNotIn("/IM", command)
        self.assertNotIn("msedgedriver.exe", [str(part) for part in command])

    def test_kill_orphaned_mata_todos_los_huerfanos_y_respeta_ajenos(self):
        """Con dos drivers nacidos del attach colgado ambos mueren; los
        de sesiones preexistentes (monitor, otro attach) quedan intactos."""
        with (
            patch(
                "browser_factory._driver_child_pids",
                side_effect=[{100, 101}, {100, 101, 200, 300}],
            ),
            patch("browser_factory.subprocess.run") as run,
        ):
            try:
                _create_driver_with_timeout(lambda options: time.sleep(5), object(), 0.05)
            except RuntimeError:
                pass
        matados = {
            str(call.args[0][call.args[0].index("/PID") + 1])
            for call in run.call_args_list
            if "/PID" in call.args[0]
        }
        self.assertEqual(matados, {"200", "300"})

    def test_driver_tardio_cierra_su_propia_sesion_al_abandonarla(self):
        """El constructor que devuelve DESPUÉS del timeout deja un driver
        huérfano invisible para el kill por PID (spawneó tras el segundo
        snapshot): el hilo mismo hace ``quit()`` de esa sesión tardía."""
        driver = FakeDriver()

        def tardio(options):
            time.sleep(0.2)
            return driver

        with (
            patch("browser_factory._driver_child_pids", side_effect=[set(), set()]),
            patch("browser_factory.subprocess.run"),
            self.assertRaisesRegex(RuntimeError, "no respondió"),
        ):
            _create_driver_with_timeout(tardio, object(), 0.05)
        time.sleep(0.3)
        self.assertTrue(driver.quit_called, "la sesión tardía quedó viva: huérfano permanente")

    def test_sin_drivers_nuevos_no_se_invoca_taskkill(self):
        """Si la enumeración de hijos no devuelve nada (PowerShell caído,
        driver que nunca spawneó) no hay taskkill — pero el timeout se
        reporta igual: el attach colgado nunca pasa por sano."""
        with (
            patch("browser_factory._driver_child_pids", side_effect=[set(), set()]),
            patch("browser_factory.subprocess.run") as run,
            self.assertRaisesRegex(RuntimeError, "no respondió"),
        ):
            _create_driver_with_timeout(lambda options: time.sleep(5), object(), 0.05)
        run.assert_not_called()

    def test_driver_creation_propagates_constructor_errors(self):
        def broken(options):
            raise ValueError("falló")

        with self.assertRaisesRegex(ValueError, "falló"):
            _create_driver_with_timeout(broken, object(), 5)

    def test_attached_driver_marks_persistent_browser(self):
        driver = SimpleNamespace(
            switch_to=SimpleNamespace(new_window=lambda *_: None),
            current_window_handle="work-tab",
            set_page_load_timeout=lambda *_: None,
        )
        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch("browser_factory.close_stuck_debugger_targets"),
            patch("selenium.webdriver.Edge", return_value=driver),
        ):
            result = create_driver("edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        self.assertTrue(result.attached_to_persistent_browser)

    def test_create_driver_setea_tope_de_carga_de_pagina(self):
        """Sin ``set_page_load_timeout`` un ``driver.get`` sobre una sesión
        wedgeada espera para siempre (runner colgado en el arranque con 0
        CPU). Toda sesión sale con tope: el cuelgue llega como
        TimeoutException y el flujo de wedge/revive lo maneja."""
        driver = SimpleNamespace(
            switch_to=SimpleNamespace(new_window=lambda *_: None),
            current_window_handle="work-tab",
            set_page_load_timeout=unittest.mock.Mock(),
        )
        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch("browser_factory.close_stuck_debugger_targets"),
            patch("selenium.webdriver.Edge", return_value=driver),
        ):
            create_driver("edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        driver.set_page_load_timeout.assert_called_once_with(browser_factory.PAGE_LOAD_TIMEOUT_SECONDS)

    def test_create_driver_acepta_tope_de_carga_personalizado(self):
        """El llamador puede pedir el ``page_load_seconds`` de su config."""
        driver = SimpleNamespace(
            switch_to=SimpleNamespace(new_window=lambda *_: None),
            current_window_handle="work-tab",
            set_page_load_timeout=unittest.mock.Mock(),
        )
        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch("browser_factory.close_stuck_debugger_targets"),
            patch("selenium.webdriver.Edge", return_value=driver),
        ):
            create_driver(
                "edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222", page_load_seconds=30
            )
        driver.set_page_load_timeout.assert_called_once_with(30)

    def test_attached_driver_failure_raises_clear_error(self):
        from selenium.common.exceptions import WebDriverException

        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch("browser_factory.close_stuck_debugger_targets"),
            patch("selenium.webdriver.Edge", side_effect=WebDriverException("timeout")),
        ):
            with self.assertRaisesRegex(RuntimeError, "navegador persistente"):
                create_driver("edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")

    def test_create_driver_fails_fast_when_dedicated_browser_is_down(self):
        """Sin listener en el puerto configurado no se lanza un Edge fantasma:
        el driver lo abriría con --remote-debugging-port=0 y sin las flags
        anti-suspensión, invisible para el reinicio del monitor."""
        with (
            patch("browser_factory.debugger_is_listening", return_value=False),
            patch("selenium.webdriver.Edge") as edge_ctor,
            self.assertRaisesRegex(RuntimeError, "no está escuchando"),
        ):
            create_driver("edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        edge_ctor.assert_not_called()

    def test_tab_urls_returns_only_page_targets(self):
        payload = json.dumps(
            [
                {"type": "page", "url": "http://127.0.0.1:8765/"},
                {"type": "page", "url": "https://sf.example/lightning/r/Lead/00Q1/view"},
                {"type": "service_worker", "url": "chrome://serviceworker"},
            ]
        ).encode()
        response = unittest.mock.MagicMock()
        response.read.return_value = payload
        response.__enter__.return_value = response
        with patch("browser_factory.urllib.request.urlopen", return_value=response):
            urls = debugger_tab_urls("127.0.0.1:9222")
        self.assertEqual(
            urls,
            ["http://127.0.0.1:8765/", "https://sf.example/lightning/r/Lead/00Q1/view"],
        )

    def test_same_site_matches_by_host_not_by_page(self):
        self.assertTrue(_same_site("https://sf.example/lightning/r/Lead/00Q1/view", "https://sf.example"))
        self.assertTrue(_same_site("http://127.0.0.1:8765/index.html", "http://127.0.0.1:8765/"))
        self.assertFalse(_same_site("https://otro.example", "https://sf.example"))
        self.assertFalse(_same_site("about:blank", "http://127.0.0.1:8765/"))

    def test_open_missing_tabs_skips_tabs_already_open(self):
        opened = []
        existing = iter(
            [
                ["http://127.0.0.1:8765/", "https://sf.example/lightning/r/Lead/00Q1/view"],
            ]
        )
        with (
            patch("browser_factory.debugger_tab_urls", side_effect=lambda *a, **k: next(existing, [])),
            patch("browser_factory.open_url_in_browser", side_effect=lambda *a: opened.append(a[2])),
            patch("browser_factory.time.sleep"),
        ):
            result = open_missing_tabs(
                Path("msedge.exe"),
                Path("perfil"),
                "127.0.0.1:9222",
                ["http://127.0.0.1:8765/", "https://sf.example"],
            )
        self.assertEqual(result, [])

    def test_open_missing_tabs_opens_only_the_one_that_is_missing(self):
        opened = []
        with (
            patch(
                "browser_factory.debugger_tab_urls",
                return_value=["https://sf.example/lightning/o/Lead/list"],
            ),
            patch("browser_factory.open_tab_via_debugger", return_value=False),
            patch("browser_factory.open_url_in_browser", side_effect=lambda *a: opened.append(a[2])),
            patch("browser_factory.time.sleep"),
        ):
            result = open_missing_tabs(
                Path("msedge.exe"),
                Path("perfil"),
                "127.0.0.1:9222",
                ["http://127.0.0.1:8765/", "https://sf.example"],
            )
        self.assertEqual(result, ["http://127.0.0.1:8765/"])
        self.assertEqual(opened, ["http://127.0.0.1:8765/"])

    def test_tab_targets_returns_id_and_url(self):
        from browser_factory import debugger_tab_targets

        payload = json.dumps(
            [
                {"type": "page", "id": "ABC123", "url": "https://sf.example/report"},
                {"type": "service_worker", "id": "SW1", "url": "chrome://sw"},
            ]
        ).encode()
        response = unittest.mock.MagicMock()
        response.read.return_value = payload
        response.__enter__.return_value = response
        with patch("browser_factory.urllib.request.urlopen", return_value=response):
            targets = debugger_tab_targets("127.0.0.1:9222")
        self.assertEqual(targets, [{"id": "ABC123", "url": "https://sf.example/report"}])

    def test_wait_for_restored_tabs_returns_when_the_list_settles(self):
        from browser_factory import wait_for_restored_tabs

        reads = iter(
            [
                [],  # /json/version responde antes que las pestañas restauradas
                ["http://app/"],
                ["http://app/", "https://sf.example"],
                ["http://app/", "https://sf.example"],
                ["http://app/", "https://sf.example"],
                ["http://app/", "https://sf.example"],
            ]
        )
        with (
            patch("browser_factory.debugger_tab_urls", side_effect=lambda *a, **k: next(reads, [])),
            patch("browser_factory.time.sleep"),
        ):
            wait_for_restored_tabs("127.0.0.1:9222", min_seconds=0)
        # Corta apenas la lista deja de cambiar, no espera todo el timeout.
        self.assertEqual(len(list(reads)), 0)

    def test_wait_for_restored_tabs_gives_up_on_empty_browser(self):
        from browser_factory import wait_for_restored_tabs

        with (
            patch("browser_factory.debugger_tab_urls", return_value=[]),
            patch("browser_factory.time.sleep"),
            patch("browser_factory.time.monotonic", side_effect=iter([0] + list(range(1, 40)))),
        ):
            wait_for_restored_tabs("127.0.0.1:9222", timeout_seconds=12.0)

    def test_open_missing_tabs_prefers_cdp_over_relaunching_the_executable(self):
        opened_via_cdp = []
        with (
            patch("browser_factory.debugger_tab_urls", return_value=[]),
            patch("browser_factory.open_tab_via_debugger", side_effect=lambda *a: opened_via_cdp.append(a[1]) or True),
            patch("browser_factory.open_url_in_browser") as relaunch,
            patch("browser_factory.time.sleep"),
        ):
            open_missing_tabs(Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222", ["https://sf.example"])
        self.assertEqual(opened_via_cdp, ["https://sf.example"])
        relaunch.assert_not_called()

    def test_open_missing_tabs_falls_back_to_executable_when_cdp_fails(self):
        with (
            patch("browser_factory.debugger_tab_urls", return_value=[]),
            patch("browser_factory.open_tab_via_debugger", return_value=False),
            patch("browser_factory.open_url_in_browser") as relaunch,
            patch("browser_factory.time.sleep"),
        ):
            open_missing_tabs(Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222", ["https://sf.example"])
        relaunch.assert_called_once()

    def test_launch_persistent_browser_defaults_to_about_blank(self):
        """Sin URL propia, Edge >=148 abriría el NTP online (ntp.msn.com):
        una pestaña que se queda esperando headers tras el proxy cuelga la
        creación de la sesión CDP. Se prefiere about:blank."""
        with patch("browser_factory.subprocess.Popen") as popen:
            launch_persistent_browser(Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        command = popen.call_args.args[0]
        self.assertEqual(command[-1], "about:blank")

    def test_launch_persistent_browser_disables_window_occlusion(self):
        """Windows marca una ventana totalmente cubierta como ocluida y le
        congela el renderizado: con la pestaña sin repintar, el clic en
        "Send To Whatsapp" no dispara nada — 0 eventos de toast y la lista
        Relacionado congelada (corrida del 17-dic: 15 envíos en silencio
        que solo fallaban cuando nadie miraba la ventana del bot)."""
        with patch("browser_factory.subprocess.Popen") as popen:
            launch_persistent_browser(Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        command = popen.call_args.args[0]
        features = next(arg for arg in command if arg.startswith("--disable-features="))
        self.assertIn("CalculateNativeWinOcclusion", features)

    def test_close_stuck_targets_closes_only_newtab_pages(self):
        """Solo targets internos desechables: nunca la app ni Salesforce."""
        targets = [
            {"id": "T1", "url": "edge://newtab/"},
            {"id": "T2", "url": "https://sf.example/lead"},
            {"id": "T3", "url": "edge://new-tab-page-online/"},
            {"id": "T4", "url": "http://127.0.0.1:8765/"},
        ]
        requests = []

        def fake_urlopen(request, timeout=None):
            requests.append(request)
            return unittest.mock.MagicMock()

        with (
            patch("browser_factory.debugger_tab_targets", return_value=targets),
            patch("browser_factory.urllib.request.urlopen", side_effect=fake_urlopen),
        ):
            closed = browser_factory.close_stuck_debugger_targets("127.0.0.1:9222")
        urls = [r.full_url for r in requests]
        self.assertEqual(len(urls), 2)
        self.assertIn("/json/close/T1", urls[0])
        self.assertIn("/json/close/T3", urls[1])
        self.assertEqual(closed, ["edge://newtab/", "edge://new-tab-page-online/"])

    def test_is_driver_wedge_detects_dead_transport(self):
        """El wedge típico: urllib3 propaga 'Read timed out' crudo, sin
        envolverlo en WebDriverException — se detecta por tipo."""
        from urllib3.exceptions import MaxRetryError, ReadTimeoutError

        self.assertTrue(is_driver_wedge(ReadTimeoutError(None, "/", "Read timed out. (read timeout=120)")))
        self.assertTrue(is_driver_wedge(MaxRetryError(None, "/", "max retries")))

    def test_is_driver_wedge_detects_dead_session_markers(self):
        from selenium.common.exceptions import WebDriverException

        self.assertTrue(is_driver_wedge(WebDriverException("invalid session id")))
        self.assertTrue(is_driver_wedge(WebDriverException("disconnected: not connected to DevTools")))

    def test_is_driver_wedge_ignores_element_timeouts_and_business_errors(self):
        """Un timeout de espera de elemento es problema del lead, no de la
        sesión: no amerita recreate."""
        from selenium.common.exceptions import TimeoutException

        self.assertFalse(is_driver_wedge(TimeoutException("campo no apareció")))
        self.assertFalse(is_driver_wedge(ValueError("regla de negocio")))

    def test_create_driver_closes_stuck_targets_before_attaching(self):
        """El cierre de NTP trabados precede a NEW_SESSION, no va después."""
        calls = []
        driver = SimpleNamespace(
            switch_to=SimpleNamespace(new_window=lambda *_: None),
            current_window_handle="work-tab",
            set_page_load_timeout=lambda *_: None,
        )
        with (
            patch("browser_factory.debugger_is_listening", return_value=True),
            patch(
                "browser_factory.close_stuck_debugger_targets",
                side_effect=lambda *a, **k: calls.append("close"),
            ),
            patch(
                "browser_factory._create_driver_with_timeout",
                side_effect=lambda *a, **k: calls.append("session") or driver,
            ),
        ):
            result = create_driver("edge", Path("msedge.exe"), Path("perfil"), "127.0.0.1:9222")
        self.assertEqual(calls, ["close", "session"])
        self.assertIs(result, driver)


if __name__ == "__main__":
    unittest.main()
