import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import monitor_history
from ui_server import SESSION_FILE, freeze_active_queue, make_handler, write_session_file


class UiServerTests(unittest.TestCase):
    def test_session_file_exposes_port_and_token_for_the_ui(self):
        with TemporaryDirectory() as temporary_directory:
            path = write_session_file(Path(temporary_directory), 8765, "token-de-prueba")
            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(path.name, SESSION_FILE)
        self.assertEqual(payload, {"port": 8765, "token": "token-de-prueba"})

    def test_load_or_create_token_reuses_the_saved_token(self):
        """Un reinicio no deja vieja la página abierta: el token se conserva."""
        import ui_server

        with TemporaryDirectory() as tmp:
            (Path(tmp) / SESSION_FILE).write_text(json.dumps({"port": 8765, "token": "token-fijo"}), encoding="utf-8")
            self.assertEqual(ui_server.load_or_create_token(Path(tmp)), "token-fijo")

    def test_load_or_create_token_generates_only_when_missing(self):
        import ui_server

        with TemporaryDirectory() as tmp:
            first = ui_server.load_or_create_token(Path(tmp))
            self.assertTrue(first)
            # Un archivo inválido tampoco rompe: genera uno nuevo.
            (Path(tmp) / SESSION_FILE).write_text("{roto", encoding="utf-8")
            second = ui_server.load_or_create_token(Path(tmp))
            self.assertTrue(second)

    def test_instance_lock_blocks_a_second_server(self):
        """En Windows el doble bind del puerto era posible: el lock lo evita."""
        import ui_server

        if ui_server.msvcrt is None:
            self.skipTest("msvcrt solo existe en Windows")
        with TemporaryDirectory() as tmp:
            first = ui_server.acquire_instance_lock(Path(tmp))
            self.assertIsNotNone(first)
            self.assertIsNone(ui_server.acquire_instance_lock(Path(tmp)))
            first.close()
            # Liberado el lock, una instancia nueva puede tomarlo.
            third = ui_server.acquire_instance_lock(Path(tmp))
            self.assertIsNotNone(third)
            third.close()


class UiServerApiTests(unittest.TestCase):
    """El servidor sirve la app y expone los archivos operativos por token."""

    def setUp(self):
        import ui_server

        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("token-x"))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        import ui_server

        self.server.shutdown()
        self.server.server_close()
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()

    def _get(self, path, token=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_root_serves_the_ui_with_the_token_injected(self):
        with patch("ui_server.UI_PAGE") as page:
            page.is_file.return_value = True
            page.read_text.return_value = "<html>token=__BOT_SERVER_TOKEN__</html>"
            status, body = self._get("/")

        self.assertEqual(status, 200)
        self.assertIn(b"token=token-x", body)

    def test_env_badge_marks_repo_as_dev_and_package_as_prod(self):
        """El pie muestra "DEV" solo cuando el HTML vive en el repositorio
        (hay .git al lado): el paquete instalado no se marca."""
        import ui_server

        with TemporaryDirectory() as tmp:
            html = Path(tmp) / "documentador_predictivo.html"
            html.write_text("<html>env=__BOT_ENV__</html>", encoding="utf-8")
            with patch.object(ui_server, "UI_PAGE", html):
                _, body_repo = self._get("/")
            (Path(tmp) / ".git").mkdir()
            with patch.object(ui_server, "UI_PAGE", html):
                _, body_git = self._get("/")

        self.assertIn(b"env=prod", body_repo)
        self.assertIn(b"env=dev", body_git)

    def test_api_requires_the_session_token(self):
        status, _ = self._get("/api/results")
        self.assertEqual(status, 403)

        status, _ = self._get("/api/results", token="token-x")
        self.assertEqual(status, 200)

    def test_api_reads_missing_files_as_empty_list(self):
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/results": Path(tmp) / "r.json"}):
            status, body = self._get("/api/results", token="token-x")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])

    def test_metrics_endpoints_serve_cycle_elapsed(self):
        """Las métricas de cierre/distribución/laboratorio se exponen a la UI."""
        payload = {"cycle_elapsed_seconds": 62.4, "sample_size": 3}
        routes = ["/api/close-metrics", "/api/distribucion-metrics", "/api/laboratorio-metrics"]
        with (
            TemporaryDirectory() as tmp,
            patch(
                "ui_server.API_FILES",
                {route: Path(tmp) / f"{index}.json" for index, route in enumerate(routes)},
            ),
        ):
            for index, route in enumerate(routes):
                (Path(tmp) / f"{index}.json").write_text(json.dumps(payload), encoding="utf-8")
                status, body = self._get(route, token="token-x")
                self.assertEqual(status, 200, route)
                self.assertEqual(json.loads(body)["cycle_elapsed_seconds"], 62.4, route)

    def test_put_queue_writes_only_whitelisted_file(self):
        body = json.dumps({"leads": [{"lead_id": "00Q1", "attempts": []}]}).encode()
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/queue": Path(tmp) / "q.json"}):
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/queue",
                data=body,
                method="PUT",
                headers={"X-Bot-Token": "token-x", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
            written = json.loads((Path(tmp) / "q.json").read_text(encoding="utf-8"))
            self.assertEqual(written["leads"][0]["lead_id"], "00Q1")

    def test_put_rejects_invalid_payload(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/queue",
            data=b'{"sin_leads": true}',
            method="PUT",
            headers={"X-Bot-Token": "token-x", "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request)
        self.assertEqual(ctx.exception.code, 400)

    def test_reload_requires_token_and_accepts_post(self):
        """El reload agenda la salida limpia (exit 0) que el guardián relanza."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/reload",
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request)
        self.assertEqual(ctx.exception.code, 403)

        fired = threading.Event()
        with patch("ui_server._force_clean_exit", side_effect=fired.set) as clean_exit:
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/reload",
                method="POST",
                headers={"X-Bot-Token": "token-x"},
            )
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
            # El timer daemon dispara la salida limpia tras responder.
            self.assertTrue(fired.wait(3))
            clean_exit.assert_called_once()

    def test_restart_browser_requires_token_and_accepts_post(self):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/restart-browser", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request)
        self.assertEqual(ctx.exception.code, 403)

        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/restart-browser",
            method="POST",
            headers={"X-Bot-Token": "token-x"},
        )
        completed = threading.Event()
        with patch("ui_server.restart_browser", side_effect=lambda config: completed.set()) as restart:
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 202)
            self.assertTrue(completed.wait(5), "El hilo debe finalizar dentro del mock de reinicio")
            restart.assert_called_once()

    def test_probe_retries_a_transient_attach_failure(self):
        """Un fallo rápido (driver cerrándose, página cargando) reintenta una
        vez antes de declarar el puerto no sano — no amerita reinicio."""
        import ui_server

        cfg = {"browser": "edge", "profile_directory": "perfil"}
        driver = unittest.mock.Mock()
        with (
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", side_effect=[ValueError("race"), driver]) as create,
            patch("ui_server.release_driver"),
            patch("ui_server.time.sleep"),
        ):
            self.assertTrue(ui_server.debugger_session_attachable(cfg, "127.0.0.1:9222"))
        self.assertEqual(create.call_count, 2)

    def test_probe_does_not_retry_a_wedged_port(self):
        """El timeout de sesión es la señal de puerto trabado: falla directo."""
        import ui_server

        cfg = {"browser": "edge", "profile_directory": "perfil"}
        from browser_factory import BrowserAttachError

        wedged = BrowserAttachError("No se pudo conectar al navegador persistente: puerto trabado", wedged=True)
        with (
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", side_effect=wedged) as create,
            patch("ui_server.time.sleep"),
        ):
            self.assertFalse(ui_server.debugger_session_attachable(cfg, "127.0.0.1:9222"))
        create.assert_called_once()

    def test_restart_browser_enqueues_while_the_bot_runs(self):
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["documentacion"] = runner
        try:
            with patch("ui_server.TURNOS_ACTIVOS", False):
                status, payload = self._post("/api/restart-browser")
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
            self.assertEqual(ui_server.pending_operations[0]["route"], "restart_browser")
        finally:
            ui_server.running_operations.clear()

    def test_restart_browser_enqueues_while_monitor_cycle_active(self):
        """El reinicio tumba el navegador compartido: con ciclo/corrida en
        curso se encola (202) y corre apenas termine — nunca a mitad."""
        import ui_server

        ui_server.monitor_cycle_active = True
        try:
            status, payload = self._post("/api/restart-browser")
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
            self.assertEqual(ui_server.pending_operations[0]["route"], "restart_browser")
        finally:
            ui_server.monitor_cycle_active = False

    def test_restart_browser_enqueues_while_a_run_is_live(self):
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["documentacion"] = runner
        try:
            with patch("ui_server.TURNOS_ACTIVOS", False):
                status, payload = self._post("/api/restart-browser")
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
        finally:
            ui_server.running_operations.clear()

    def test_restart_browser_enqueued_runs_when_idle(self):
        """Despachado sin corridas ni ciclo: el reinicio sale en segundo plano."""
        import ui_server

        with patch("ui_server.restart_browser") as restart:
            ui_server.pending_operations.append({"route": "restart_browser", "operation": "restart_browser"})
            with ui_server.run_lock:
                ui_server._drain_pending_locked()
            self.assertEqual(ui_server.pending_operations, [])
            deadline = time.time() + 2
            while not restart.called and time.time() < deadline:
                time.sleep(0.01)
            restart.assert_called_once()

    def _post_json(self, path, payload, token="token-x"):
        body = json.dumps(payload).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_stop_operation_requires_token(self):
        status, payload = self._post_json("/api/operations/stop", {"operation": "distribucion"}, token=None)
        self.assertEqual(status, 403)

    def test_stop_unknown_operation_returns_409(self):
        status, payload = self._post_json("/api/operations/stop", {"operation": "distribucion"})
        self.assertEqual(status, 409)
        self.assertIn("error", payload)

    def test_stop_kills_runner_tree_and_clears_its_queue(self):
        """El stop mata el árbol del runner, saca sus encoladas y libera el
        titular '<op>-<pid>' del testigo — el caso que dejaba la app
        bloqueada en 'corriendo' para siempre."""
        import ui_server
        from browser_lease import lease_path

        with TemporaryDirectory() as tmp:
            config = {"ui_output_directory": str(Path(tmp) / "ui_output")}
            runner = unittest.mock.Mock()
            runner.poll.return_value = None
            runner.pid = 424242
            ui_server.running_operations["distribucion"] = runner
            ui_server.pending_operations.append({"route": "/run-distribucion", "operation": "distribucion"})
            ui_server.pending_operations.append({"route": "monitor_check", "operation": "monitor_check"})
            taskkills = []
            # El runner retiene el turno como "distribucion-<pid>": al
            # detenerlo el titular debe quedar libre, no esperar el TTL.
            testigo_previo = ui_server.open_lease(config)
            self.assertTrue(testigo_previo.try_acquire("distribucion-424242", "bot"))
            try:
                with (
                    patch("ui_server.load_config", return_value=config),
                    patch(
                        "ui_server.subprocess.run",
                        side_effect=lambda cmd, **kw: taskkills.append(cmd),
                    ),
                ):
                    status, payload = self._post_json("/api/operations/stop", {"operation": "distribucion"})
                pending_snapshot = list(ui_server.pending_operations)
                running_snapshot = dict(ui_server.running_operations)
            finally:
                ui_server.running_operations.clear()
                ui_server.pending_operations.clear()
                testigo_previo.close()

            self.assertEqual(status, 200)
            self.assertEqual(payload["status"], "detenido")
            self.assertEqual(running_snapshot, {})
            # Solo las encoladas de la operación se limpian; las ajenas quedan.
            self.assertEqual(
                pending_snapshot,
                [{"route": "monitor_check", "operation": "monitor_check"}],
            )
            kill = next((c for c in taskkills if c and c[0] == "taskkill"), None)
            self.assertIsNotNone(kill)
            self.assertIn("424242", kill)
            self.assertIn("/T", kill)
            # El titular del runner quedó libre sin esperar el TTL.
            import sqlite3

            conn = sqlite3.connect(str(lease_path(config)), timeout=5)
            try:
                holder = conn.execute("SELECT holder FROM lease WHERE id = 1").fetchone()[0]
            finally:
                conn.close()
            self.assertIsNone(holder)

    def test_stop_queued_only_operation_detaches_without_kill(self):
        """La operación encolada se descarta sin necesidad de matar nada."""
        import ui_server

        ui_server.pending_operations.append({"route": "/run-distribucion", "operation": "distribucion"})
        try:
            with patch("ui_server.subprocess.run") as run:
                status, payload = self._post_json("/api/operations/stop", {"operation": "distribucion"})
        finally:
            ui_server.pending_operations.clear()
        self.assertEqual(status, 200)
        self.assertEqual(ui_server.pending_operations, [])
        run.assert_not_called()

    def test_restart_browser_opens_only_the_missing_tabs(self):
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.subprocess.run"),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser") as launch,
            patch("ui_server.wait_for_debugger", return_value=True),
            patch("ui_server.wait_for_restored_tabs") as wait_tabs,
            patch("ui_server.open_missing_tabs", return_value=["http://127.0.0.1:8765/"]) as open_tabs,
        ):
            ui_server.restart_browser(config)
        # El relanzado no pasa URLs: la sesión restaurada ya puede traerlas.
        self.assertEqual(launch.call_args.args[3:], ())
        # Antes de deduplicar se espera a que /json/list refleje las
        # pestañas restauradas (si no, se abrirían duplicadas).
        wait_tabs.assert_called_once_with("127.0.0.1:9222")
        self.assertEqual(
            open_tabs.call_args.args[3],
            ["http://127.0.0.1:8765/", "https://sf.example"],
        )

    def test_restart_browser_skips_tabs_when_the_debugger_never_responds(self):
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.subprocess.run"),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser"),
            patch("ui_server.wait_for_debugger", return_value=False),
            patch("ui_server.open_missing_tabs") as open_tabs,
        ):
            ui_server.restart_browser(config)
        open_tabs.assert_not_called()

    def test_find_listening_pid_parses_netstat(self):
        import ui_server

        netstat_out = (
            "  TCP    127.0.0.1:9222         0.0.0.0:0              LISTENING       4242\n"
            "  TCP    127.0.0.1:8765         0.0.0.0:0              LISTENING       9999\n"
        )
        with patch("ui_server.subprocess.run") as run:
            run.return_value.stdout = netstat_out
            self.assertEqual(ui_server.find_listening_pid("9222"), "4242")
            self.assertIsNone(ui_server.find_listening_pid("1234"))

    def test_freeze_active_queue_writes_immutable_run_copy(self):
        with TemporaryDirectory() as tmp:
            queue_directory = Path(tmp)
            (queue_directory / "cola_activa.json").write_text(
                json.dumps({"leads": [{"lead_id": "00Q1", "attempts": []}], "source_file": "f.csv"}),
                encoding="utf-8",
            )

            frozen = freeze_active_queue(queue_directory, "run_20261001T000000Z_ab12cd")

            payload = json.loads(frozen.read_text(encoding="utf-8"))
            self.assertEqual(frozen.name, "run_20261001T000000Z_ab12cd.json")
            self.assertEqual(payload["run_id"], "run_20261001T000000Z_ab12cd")
            self.assertIn("frozen_at", payload)
            self.assertEqual(payload["source_file"], "f.csv")
            # La cola activa original no se modifica.
            active = json.loads((queue_directory / "cola_activa.json").read_text(encoding="utf-8"))
            self.assertNotIn("run_id", active)

    def _post_run(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/run",
            method="POST",
            headers={"X-Bot-Token": "token-x"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_run_freezes_the_queue_and_passes_run_id_to_the_runner(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_activa.json").write_text(
                json.dumps(
                    {
                        "country": "colombia_mexico",
                        "leads": [
                            {
                                "lead_id": "00Q000000000001AAA",
                                "attempts": [
                                    {
                                        "result": "No contesta",
                                        "date": "1/10/2026",
                                        "time": "10:00",
                                        "call_id": "MX-001",
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            popen.return_value.poll.return_value = None
            status, payload = self._post_run()

            self.assertEqual(status, 202)
            argv = popen.call_args.args[0]
            self.assertIn("--run-id", argv)
            self.assertIn(payload["run_id"], argv)
            frozen = Path(tmp) / "queues" / f"{payload['run_id']}.json"
            self.assertTrue(frozen.is_file())
            self.assertEqual(json.loads(frozen.read_text())["run_id"], payload["run_id"])
        ui_server.running_operations.clear()

    def test_run_rejects_empty_documentation_even_after_a_previous_process(self):
        import ui_server

        previous = unittest.mock.Mock(returncode=2)
        previous.poll.return_value = 2
        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.dict(ui_server.running_operations, {"documentacion": previous}),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            queue_directory = Path(tmp) / "queues"
            queue_directory.mkdir()
            (queue_directory / "cola_activa.json").write_text('{"leads": []}', encoding="utf-8")
            status, payload = self._post_run()
            self.assertEqual(status, 400)
            self.assertIn("cola", payload["error"].lower())
            popen.assert_not_called()

    def test_run_rejects_when_the_dedicated_browser_is_closed(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=False),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            status, payload = self._post_run()

        self.assertEqual(status, 503)
        self.assertIn("no está abierto", payload["error"])
        popen.assert_not_called()
        self.assertFalse((Path(tmp) / "queues").exists())

    def test_run_rejects_when_the_debugger_port_is_wedged(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=False),
            patch("ui_server.debugger_session_attachable", return_value=False),
            patch("ui_server.restart_browser") as restart,
            patch("ui_server.subprocess.Popen") as popen,
        ):
            status, payload = self._post_run()

        self.assertEqual(status, 503)
        self.assertIn("trabado", payload["error"])
        restart.assert_called_once()
        popen.assert_not_called()

    def test_run_recovers_a_wedged_debugger_by_restarting_the_browser_once(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            # Sin ciclo reciente: la sonda de adjunte no se omite (un tick
            # exitoso de otro test dejaría el testigo fresco y no probaría).
            patch.object(ui_server, "last_ok_cycle_monotonic", 0.0),
            # El puerto responde /json pero la sesión de Selenium no se crea:
            # es el estado trabado real. Tras el reinicio la sonda ya pasa.
            patch("ui_server.debugger_http_ready", return_value=True),
            patch(
                "ui_server.debugger_session_attachable",
                side_effect=[False, True],
            ) as probe,
            patch("ui_server.restart_browser") as restart,
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_activa.json").write_text(
                json.dumps(
                    {
                        "country": "argentina",
                        "leads": [
                            {
                                "lead_id": "00Q000000000001AAA",
                                "attempts": [
                                    {
                                        "result": "No contesta",
                                        "date": "1/10/2026",
                                        "time": "10:00",
                                        "call_id": "AR-001",
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            popen.return_value.poll.return_value = None
            status, payload = self._post("/run")

            self.assertEqual(status, 202)
            restart.assert_called_once()
            self.assertEqual(probe.call_count, 2)
            popen.assert_called_once()
        ui_server.running_operations.clear()

    def _post(self, path):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            method="POST",
            headers={"X-Bot-Token": "token-x"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _put(self, path, payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            method="PUT",
            headers={"X-Bot-Token": "token-x", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _valid_close_queue(self):
        return {
            "operation": "close_leads",
            "generated_at": "t",
            "leads": [{"lead_id": "00Q000000000001AAA", "reason": "ilocalizable"}],
        }

    def test_put_close_queue_validates_reasons(self):
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/close-queue": Path(tmp) / "c.json"}):
            status, payload = self._put("/api/close-queue", self._valid_close_queue())
            self.assertEqual(status, 200)

            bad = {"operation": "close_leads", "leads": [{"lead_id": "00Q000000000001AAA", "reason": "x"}]}
            status, payload = self._put("/api/close-queue", bad)
            self.assertEqual(status, 400)
            self.assertIn("motivo", payload["error"])

            missing_op = {"leads": [{"lead_id": "00Q000000000001AAA", "reason": "ilocalizable"}]}
            status, _ = self._put("/api/close-queue", missing_op)
            self.assertEqual(status, 400)

    def test_close_results_endpoint_reads_only_whitelisted_file(self):
        status, _ = self._get("/api/close-results")
        self.assertEqual(status, 403)
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/close-results": Path(tmp) / "r.json"}):
            status, body = self._get("/api/close-results", token="token-x")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])

    def test_run_close_freezes_and_launches_close_runner(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_cierre_activa.json").write_text(
                json.dumps(self._valid_close_queue()), encoding="utf-8"
            )
            popen.return_value.poll.return_value = None
            status, payload = self._post("/run-close")

            self.assertEqual(status, 202)
            argv = popen.call_args.args[0]
            self.assertIn("run_close_queue.py", argv[1])
            self.assertIn("--run-id", argv)
            frozen = Path(tmp) / "queues" / f"cierre_{payload['run_id']}.json"
            self.assertTrue(frozen.is_file())
            self.assertEqual(json.loads(frozen.read_text())["run_id"], payload["run_id"])
            self.assertIn("cierre", ui_server.running_operations)
        ui_server.running_operations.clear()

    def test_run_close_rejects_invalid_queue_without_spawn(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_cierre_activa.json").write_text(
                json.dumps({"operation": "close_leads", "leads": [{"lead_id": "x", "reason": "?"}]}),
                encoding="utf-8",
            )
            status, payload = self._post("/run-close")

        self.assertEqual(status, 400)
        self.assertIn("inválida", payload["error"])
        popen.assert_not_called()

    def test_run_close_rejects_missing_queue_without_spawn(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            status, payload = self._post("/run-close")

        self.assertEqual(status, 400)
        popen.assert_not_called()

    def test_status_reports_operation_while_running(self):
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["cierre"] = runner
        try:
            status, body = self._get("/status")
        finally:
            ui_server.running_operations.clear()
        payload = json.loads(body)
        self.assertEqual(payload["operation"], "cierre")
        self.assertIn("cierre", payload["operations"])

    def _valid_lectura_queue(self):
        return {
            "operation": "read_intentos",
            "generated_at": "t",
            "country": "argentina",
            "leads": [{"lead_id": "00Q000000000001AAA"}],
        }

    def test_put_lectura_queue_validates(self):
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/lectura-queue": Path(tmp) / "l.json"}):
            status, payload = self._put("/api/lectura-queue", self._valid_lectura_queue())
            self.assertEqual(status, 200)
            self.assertEqual(payload["leads"], 1)

            bad = {"operation": "read_intentos", "country": "argentina", "leads": [{"lead_id": "x"}]}
            status, payload = self._put("/api/lectura-queue", bad)
            self.assertEqual(status, 400)
            self.assertIn("Lead ID", payload["error"])

            missing_op = {"leads": [{"lead_id": "00Q000000000001AAA"}]}
            status, _ = self._put("/api/lectura-queue", missing_op)
            self.assertEqual(status, 400)

    def test_lectura_results_endpoint_reads_only_whitelisted_file(self):
        status, _ = self._get("/api/lectura-results")
        self.assertEqual(status, 403)
        with TemporaryDirectory() as tmp, patch("ui_server.API_FILES", {"/api/lectura-results": Path(tmp) / "r.json"}):
            status, body = self._get("/api/lectura-results", token="token-x")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])

    def test_run_lectura_freezes_and_launches_read_runner(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_lectura_activa.json").write_text(
                json.dumps(self._valid_lectura_queue()), encoding="utf-8"
            )
            popen.return_value.poll.return_value = None
            status, payload = self._post("/run-lectura")

            self.assertEqual(status, 202)
            argv = popen.call_args.args[0]
            self.assertIn("run_read_intentos_queue.py", argv[1])
            self.assertIn("--run-id", argv)
            frozen = Path(tmp) / "queues" / f"lectura_{payload['run_id']}.json"
            self.assertTrue(frozen.is_file())
            self.assertEqual(json.loads(frozen.read_text())["run_id"], payload["run_id"])
            self.assertIn("lectura", ui_server.running_operations)
        ui_server.running_operations.clear()

    def test_run_lectura_rejects_invalid_queue_without_spawn(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            (Path(tmp) / "queues" / "cola_lectura_activa.json").write_text(
                json.dumps({"operation": "read_intentos", "leads": [{"lead_id": "x"}]}),
                encoding="utf-8",
            )
            status, payload = self._post("/run-lectura")

        self.assertEqual(status, 400)
        self.assertIn("inválida", payload["error"])
        popen.assert_not_called()

    def test_run_lectura_rejects_missing_queue_without_spawn(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            patch.object(ui_server, "ROOT", Path(tmp)),
            patch.object(ui_server, "load_config", return_value={}),
            patch("ui_server.debugger_is_listening", return_value=True),
            patch("ui_server.debugger_http_ready", return_value=True),
            patch("ui_server.debugger_session_attachable", return_value=True),
            patch("ui_server.subprocess.Popen") as popen,
        ):
            (Path(tmp) / "queues").mkdir()
            status, payload = self._post("/run-lectura")

        self.assertEqual(status, 400)
        popen.assert_not_called()


class UiServerMonitorTests(unittest.TestCase):
    """Endpoints y ciclo del Monitor de Bandeja."""

    def setUp(self):
        import ui_server

        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("token-x"))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        import ui_server

        self.server.shutdown()
        self.server.server_close()
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()

    def _request(self, method, path, payload=None, token="token-x"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        if token:
            request.add_header("X-Bot-Token", token)
        body = None
        if payload is not None:
            body = json.dumps(payload).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, data=body) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _state_file(self, tmp):
        return Path(tmp) / "monitor_state.json"

    def test_monitor_state_requires_token(self):
        status, _ = self._request("GET", "/api/monitor", token=None)
        self.assertEqual(status, 403)

    def test_monitor_state_payload(self):

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("GET", "/api/monitor")
        self.assertEqual(status, 200)
        self.assertFalse(payload["enabled"])
        self.assertEqual(payload["bandejas"], [])
        self.assertEqual(payload["schedule"], [])

    def test_toggle_flips_and_persists_enabled(self):

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("POST", "/api/monitor/toggle")
            self.assertEqual(status, 200)
            self.assertTrue(payload["enabled"])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertTrue(saved["enabled"])

            status, payload = self._request("POST", "/api/monitor/toggle", {"enabled": False})
            self.assertFalse(payload["enabled"])

    def test_monitor_config_validates_bandejas(self):

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            good = {
                "bandejas": [
                    {
                        "code": "AR",
                        "enabled": True,
                        "url": "https://sf.example/lightning/r/Report/00O1/view",
                    }
                ]
            }
            status, _ = self._request("PUT", "/api/monitor/config", good)
            self.assertEqual(status, 200)
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["bandejas"][0]["unassigned_owner"], "AR_LEAD_QUALIF")

            bad = {"bandejas": [{"code": "AR", "url": "http://no-seguro"}]}
            status, payload = self._request("PUT", "/api/monitor/config", bad)
            self.assertEqual(status, 400)
            # Habilitada sin link -> 400 (no se puede abrir el reporte).
            status, _ = self._request(
                "PUT", "/api/monitor/config", {"bandejas": [{"code": "CO", "enabled": True, "url": ""}]}
            )
            self.assertEqual(status, 400)
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(len(saved["bandejas"]), 1)  # la inválida no pisa la válida

    def test_monitor_schedule_validates_and_persists(self):

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, _ = self._request(
                "PUT",
                "/api/monitor/config",
                {
                    "bandejas": [
                        {"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}
                    ]
                },
            )
            self.assertEqual(status, 200)
            # Franja sin bandeja indicada -> 400 (cada franja exige bandeja).
            status, _ = self._request(
                "PUT", "/api/monitor/schedule", {"schedule": [{"start": "08:00", "end": "20:00"}]}
            )
            self.assertEqual(status, 400)
            status, _ = self._request(
                "PUT",
                "/api/monitor/schedule",
                {"schedule": [{"start": "08:00", "end": "20:00", "bandejas": ["AR"]}]},
            )
            self.assertEqual(status, 200)
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["schedule"], [{"start": "08:00", "end": "20:00", "bandejas": ["AR"]}])

            status, payload = self._request(
                "PUT",
                "/api/monitor/schedule",
                {"schedule": [{"start": "18:00", "end": "09:00"}]},
            )
            self.assertEqual(status, 400)

    def test_schedule_franja_requiere_bandeja_disponible(self):
        """Una franja propia solo puede apuntar a bandejas disponibles:
        habilitada con link. Sin bandeja tildada (todas) siempre vale."""
        bandejas = {
            "bandejas": [
                {"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"},
                {"code": "MX", "enabled": False, "url": ""},
            ]
        }
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, _ = self._request("PUT", "/api/monitor/config", bandejas)
            self.assertEqual(status, 200)
            # MX no disponible (deshabilitada/sin link) -> 400.
            status, _ = self._request(
                "PUT",
                "/api/monitor/schedule",
                {"schedule": [{"start": "08:00", "end": "12:00", "bandejas": ["MX"]}]},
            )
            self.assertEqual(status, 400)
            # AR disponible -> 200.
            status, _ = self._request(
                "PUT",
                "/api/monitor/schedule",
                {"schedule": [{"start": "08:00", "end": "12:00", "bandejas": ["AR"]}]},
            )
            self.assertEqual(status, 200)

    def test_monitor_equipo_validates_and_persists(self):
        equipo = [
            {
                "nombre": "Micaela Caetano",
                "franjas": [{"start": "09:00", "end": "12:00", "bandejas": ["AR"]}],
            }
        ]
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            # La franja de equipo exige bandeja disponible: AR habilitada con link.
            status, _ = self._request(
                "PUT",
                "/api/monitor/config",
                {
                    "bandejas": [
                        {"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}
                    ]
                },
            )
            self.assertEqual(status, 200)
            status, _ = self._request("PUT", "/api/monitor/equipo", {"equipo": equipo})
            self.assertEqual(status, 200)
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["equipo"], equipo)

            status, _ = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "", "franjas": []}]},
            )
            self.assertEqual(status, 400)
            status, _ = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "Ana", "franjas": [{"start": "18:00", "end": "09:00"}]}]},
            )
            self.assertEqual(status, 400)
            # Franja en bandeja no configurada/disponible -> 400.
            status, _ = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "Ana", "franjas": [{"start": "09:00", "end": "12:00", "bandejas": ["MX"]}]}]},
            )
            self.assertEqual(status, 400)
            # Franja sin bandeja indicada -> 400.
            status, _ = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "Ana", "franjas": [{"start": "09:00", "end": "12:00", "bandejas": []}]}]},
            )
            self.assertEqual(status, 400)
            # Ninguna inválida pisó el equipo válido.
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["equipo"], equipo)

    def test_franja_no_puede_solapar_al_otro_editor(self):
        """Una sola persona por bandeja y horario: la franja propia y la
        de un auxiliar no pueden pisarse en la MISMA bandeja — el PUT que
        la crearía sale con 400 y no pisa lo guardado."""
        bandejas = {
            "bandejas": [{"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        }
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, _ = self._request("PUT", "/api/monitor/config", bandejas)
            self.assertEqual(status, 200)
            status, _ = self._request(
                "PUT",
                "/api/monitor/schedule",
                {"schedule": [{"start": "10:00", "end": "12:00", "bandejas": ["AR"]}]},
            )
            self.assertEqual(status, 200)
            # Equipo que pisa la franja propia en AR -> 400.
            status, payload = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "Ana", "franjas": [{"start": "11:00", "end": "13:00", "bandejas": ["AR"]}]}]},
            )
            self.assertEqual(status, 400)
            self.assertIn("solap", payload["error"])
            # Misma hora en otra bandeja no aplica (solo AR habilitada, igual queda el punto).
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["equipo"], [])

            # Al revés: con el equipo guardado, la franja propia que lo pisa -> 400.
            status, _ = self._request(
                "PUT",
                "/api/monitor/equipo",
                {"equipo": [{"nombre": "Ana", "franjas": [{"start": "14:00", "end": "16:00", "bandejas": ["AR"]}]}]},
            )
            self.assertEqual(status, 200)
            status, payload = self._request(
                "PUT",
                "/api/monitor/schedule",
                {
                    "schedule": [
                        {"start": "10:00", "end": "12:00", "bandejas": ["AR"]},
                        {"start": "15:00", "end": "17:00", "bandejas": ["AR"]},
                    ]
                },
            )
            self.assertEqual(status, 400)
            self.assertIn("solap", payload["error"])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["schedule"], [{"start": "10:00", "end": "12:00", "bandejas": ["AR"]}])

    def test_ui_prefs_roundtrip(self):
        """Las preferencias de UI persisten del lado del servidor: la vista
        de columnas sobrevive aunque el usuario cambie de navegador o su
        perfil borre el localStorage."""
        with TemporaryDirectory() as tmp, patch("ui_server.ui_prefs_path", return_value=Path(tmp) / "ui_prefs.json"):
            status, payload = self._request("GET", "/api/ui-prefs")
            self.assertEqual(status, 200)
            self.assertEqual(payload["prefs"], {})

            cols = {"hidden": ["email"], "order": ["num", "hace"], "widths": {"num": 40}}
            status, _ = self._request("PUT", "/api/ui-prefs", {"prefs": {"monitorColsV1": cols}})
            self.assertEqual(status, 200)

            status, payload = self._request("GET", "/api/ui-prefs")
            self.assertEqual(payload["prefs"]["monitorColsV1"], cols)

            # Un segundo PUT mergea sin borrar lo anterior.
            status, _ = self._request("PUT", "/api/ui-prefs", {"prefs": {"monitorSound": False}})
            self.assertEqual(status, 200)
            status, payload = self._request("GET", "/api/ui-prefs")
            self.assertEqual(payload["prefs"]["monitorColsV1"], cols)
            self.assertIs(payload["prefs"]["monitorSound"], False)

    def test_ui_prefs_validates_input(self):
        with TemporaryDirectory() as tmp, patch("ui_server.ui_prefs_path", return_value=Path(tmp) / "ui_prefs.json"):
            status, _ = self._request("PUT", "/api/ui-prefs", {"otro": {}})
            self.assertEqual(status, 400)
            status, _ = self._request("PUT", "/api/ui-prefs", {"prefs": {"../evil": 1}})
            self.assertEqual(status, 400)
            status, _ = self._request("PUT", "/api/ui-prefs", {"prefs": {"": 1}})
            self.assertEqual(status, 400)

    def test_ui_prefs_requires_token(self):
        status, _ = self._request("GET", "/api/ui-prefs", token=None)
        self.assertEqual(status, 403)
        status, _ = self._request("PUT", "/api/ui-prefs", {"prefs": {"a": 1}}, token=None)
        self.assertEqual(status, 403)

    def test_any_turno_activo_exige_cobertura_de_bandeja_habilitada(self):
        """El gate del ciclo solo lo abre una franja de equipo que cubra una
        bandeja habilitada: turno AR con solo MX encendida no habilita nada."""
        import ui_server
        from monitor_store import default_state, validate_bandejas

        state = default_state()
        state["schedule"] = []
        state["equipo"] = [{"nombre": "Ana", "franjas": [{"start": "00:00", "end": "23:59", "bandejas": ["AR"]}]}]
        state["bandejas"] = validate_bandejas(
            [{"code": "MX", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        self.assertFalse(ui_server._any_turno_activo(state))
        state["bandejas"] = validate_bandejas(
            [
                {"code": "MX", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"},
                {"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"},
            ]
        )
        self.assertTrue(ui_server._any_turno_activo(state))

    def _grace_state(self, franja_end="10:00"):
        from monitor_store import default_state, validate_bandejas

        state = default_state()
        state["schedule"] = []
        state["equipo"] = [{"nombre": "Ana", "franjas": [{"start": "09:00", "end": franja_end, "bandejas": ["AR"]}]}]
        state["bandejas"] = validate_bandejas(
            [{"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        return state

    def test_any_turno_activo_gracia_tras_cierre(self):
        """La franja cerró 10:00 y son las 10:01: el gate sigue abierto por
        la ventana de gracia — el próximo ciclo re-verifica rezagados que
        ingresaron en-franja (caso del lead 9:59)."""
        import ui_server
        from datetime import datetime

        fixed = datetime(2026, 10, 31, 10, 1)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        with (
            patch("monitor_store.datetime", FixedDatetime),
            patch("lead_monitor.datetime", FixedDatetime),
        ):
            self.assertTrue(ui_server._any_turno_activo(self._grace_state()))

    def test_any_turno_activo_gracia_expira(self):
        """Pasada la ventana de gracia sin franja activa el monitor pausa
        igual que hoy — la gracia no reabre el día."""
        import ui_server
        from datetime import datetime

        fixed = datetime(2026, 10, 31, 10, 5)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        with (
            patch("monitor_store.datetime", FixedDatetime),
            patch("lead_monitor.datetime", FixedDatetime),
        ):
            self.assertFalse(ui_server._any_turno_activo(self._grace_state()))

    def test_gracia_exige_bandeja_habilitada(self):
        """La gracia solo la abre una franja que cubre bandeja habilitada:
        franja de AR recién cerrada con solo MX encendida no corre nada."""
        import ui_server
        from monitor_store import validate_bandejas
        from datetime import datetime

        state = self._grace_state()
        state["bandejas"] = validate_bandejas(
            [{"code": "MX", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        fixed = datetime(2026, 10, 31, 10, 1)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        with (
            patch("monitor_store.datetime", FixedDatetime),
            patch("lead_monitor.datetime", FixedDatetime),
        ):
            self.assertFalse(ui_server._any_turno_activo(state))

    def test_gracia_tambien_por_franja_propia(self):
        """La gracia aplica igual al turno propio: franja 09:00–10:00 del
        usuario cerrada hace un minuto sigue corriendo el ciclo."""
        import ui_server
        from datetime import datetime

        state = self._grace_state()
        state["equipo"] = []
        state["schedule"] = [{"start": "09:00", "end": "10:00", "bandejas": ["AR"]}]
        fixed = datetime(2026, 10, 31, 10, 1)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        with (
            patch("monitor_store.datetime", FixedDatetime),
            patch("lead_monitor.datetime", FixedDatetime),
        ):
            self.assertTrue(ui_server._any_turno_activo(state))

    def test_any_turno_activo_franja_propia_por_bandeja(self):
        """La franja propia también se filtra por bandeja: turno propio de
        AR con solo MX encendida no habilita el ciclo."""
        import ui_server
        from monitor_store import default_state, validate_bandejas

        state = default_state()
        state["schedule"] = [{"start": "00:00", "end": "23:59", "bandejas": ["AR"]}]
        state["bandejas"] = validate_bandejas(
            [{"code": "MX", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        self.assertFalse(ui_server._any_turno_activo(state))
        # Franja propia sin bandejas = todas: habilita cualquier bandeja.
        state["schedule"] = [{"start": "00:00", "end": "23:59", "bandejas": []}]
        self.assertTrue(ui_server._any_turno_activo(state))

    def test_cycle_merge_preserves_user_changes_made_mid_cycle(self):
        """El ciclo lee el estado al arrancar: al escribir no debe pisar el
        toggle ni el "Limpiar lista" que el usuario hizo mientras corría."""
        import ui_server
        from monitor_store import default_state, save_state

        with TemporaryDirectory() as tmp:
            state_file = self._state_file(tmp)
            disk = default_state()
            disk["results"] = [{"lead_id": "L1", "status": "detectado"}]
            save_state(state_file, disk)

            # Lo que el ciclo leyó al empezar y lo que produjo.
            cycle_state = default_state()
            cycle_state["results"] = [
                {"lead_id": "L1", "status": "tomado"},  # actualizado por el ciclo
                {"lead_id": "L2", "status": "detectado"},  # nuevo del ciclo
            ]
            cycle_state["last_cycle_at"] = "2026-10-10T20:00:00+00:00"
            cycle_state["paused_reason"] = None
            pre_results = {"L1": {"lead_id": "L1", "status": "detectado"}}

            # El usuario actuó durante el ciclo: apagó el modo prueba y limpió.
            with patch("ui_server.monitor_state_path", return_value=state_file):
                fresh = ui_server.monitor_read_state({})
                fresh["solo_listar"] = False
                fresh["enabled"] = True
                fresh["results"] = []
                ui_server.monitor_write_state({}, fresh)

                merged = ui_server._merge_cycle_state({}, cycle_state, pre_results)

            self.assertFalse(merged["solo_listar"])  # no resucita el valor viejo
            self.assertTrue(merged["enabled"])
            self.assertEqual(
                merged["results"], [{"lead_id": "L1", "status": "tomado"}, {"lead_id": "L2", "status": "detectado"}]
            )
            self.assertEqual(merged["last_cycle_at"], "2026-10-10T20:00:00+00:00")

    def test_events_requires_token_via_query(self):

        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/events")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_events_stream_delivers_broadcast(self):
        import ui_server

        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/events?token=token-x")
        response = urllib.request.urlopen(request, timeout=5)
        try:
            self.assertEqual(response.headers.get("Content-Type"), "text/event-stream")
            first = response.readline()  # ": conectado"
            ui_server.broadcast_event({"type": "monitor", "status": "tomado"})
            lines = [first, response.readline(), response.readline()]
            data = next(line for line in lines if line.startswith(b"data:"))
            self.assertIn(b'"tomado"', data)
        finally:
            response.close()

    def test_broadcast_tolerates_disconnected_subscriber(self):
        import ui_server

        broken = unittest.mock.Mock()
        broken.put_nowait.side_effect = Exception("closed")
        ui_server.event_subscribers.append(broken)
        try:
            ui_server.broadcast_event({"type": "ping"})
        finally:
            ui_server.event_subscribers.remove(broken)

    def test_manual_check_endpoint_accepts_and_enqueues_duplicates(self):
        import ui_server

        with patch("ui_server.start_manual_check", return_value=True) as start:
            status, _ = self._request("POST", "/api/monitor/check")
            self.assertEqual(status, 202)
            start.assert_called_once()
        # Con un ciclo ocupando el lock la revisión se encola (202): arranca
        # apenas termine en vez de rechazar al usuario con 409.
        with patch("ui_server.start_manual_check", return_value=False):
            status, payload = self._request("POST", "/api/monitor/check")
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
            self.assertEqual(ui_server.pending_operations[0]["route"], "monitor_check")

    def test_manual_check_requires_token(self):
        status, _ = self._request("POST", "/api/monitor/check", token=None)
        self.assertEqual(status, 403)

    def test_dry_run_endpoint_persists_flag(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("POST", "/api/monitor/dry-run", {"solo_listar": True})
            self.assertEqual(status, 200)
            self.assertTrue(payload["solo_listar"])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertTrue(saved["solo_listar"])

    def test_dry_run_requires_token(self):
        status, _ = self._request("POST", "/api/monitor/dry-run", {"solo_listar": True}, token=None)
        self.assertEqual(status, 403)

    def test_whatsapp_endpoint_persists_flag(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("POST", "/api/monitor/whatsapp", {"enviar_whatsapp": True})
            self.assertEqual(status, 200)
            self.assertTrue(payload["enviar_whatsapp"])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertTrue(saved["enviar_whatsapp"])
            # Apagado por defecto y toggle sin body invierte el estado.
            status, payload = self._request("POST", "/api/monitor/whatsapp")
            self.assertEqual(status, 200)
            self.assertFalse(payload["enviar_whatsapp"])

    def test_whatsapp_requires_token(self):
        status, _ = self._request("POST", "/api/monitor/whatsapp", {"enviar_whatsapp": True}, token=None)
        self.assertEqual(status, 403)

    def test_monitor_payload_includes_enviar_whatsapp(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            _, payload = self._request("GET", "/api/monitor")
            self.assertIn("enviar_whatsapp", payload)
            self.assertFalse(payload["enviar_whatsapp"])

    def test_notify_endpoint_persists_flag(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("POST", "/api/monitor/notify", {"notificar": False})
            self.assertEqual(status, 200)
            self.assertFalse(payload["notificar"])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertFalse(saved["notificar"])
            # Encendido por defecto y toggle sin body invierte el estado.
            status, payload = self._request("POST", "/api/monitor/notify")
            self.assertEqual(status, 200)
            self.assertTrue(payload["notificar"])

    def test_notify_requires_token(self):
        status, _ = self._request("POST", "/api/monitor/notify", {"notificar": True}, token=None)
        self.assertEqual(status, 403)

    def test_notify_test_sends_windows_toast(self):
        with patch("ui_server.windows_toast") as toast:
            status, _ = self._request("POST", "/api/monitor/notify-test")
            self.assertEqual(status, 200)
            toast.assert_called_once()

    def test_monitor_payload_includes_notificar(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            _, payload = self._request("GET", "/api/monitor")
            self.assertTrue(payload["notificar"])

    def test_clear_monitor_results_preserves_configuration(self):
        from monitor_store import STATUS_DETECTADO, default_state, record_result, save_state, validate_bandejas

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            state = default_state()
            state["enabled"] = True
            state["solo_listar"] = True
            state["bandejas"] = validate_bandejas(
                [
                    {
                        "code": "AR",
                        "enabled": True,
                        "url": "https://sf.example/lightning/r/Report/00O1/view",
                    }
                ]
            )
            state["schedule"] = [{"start": "08:00", "end": "20:00", "bandejas": []}]
            record_result(state, "00Q000000000001AAA", "AR", STATUS_DETECTADO)
            save_state(self._state_file(tmp), state)

            status, payload = self._request("POST", "/api/monitor/clear-results")

            self.assertEqual(status, 200)
            self.assertEqual(payload, {"status": "lista limpiada", "removed": 1})
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["results"], [])
            self.assertTrue(saved["enabled"])
            self.assertTrue(saved["solo_listar"])
            self.assertEqual(saved["bandejas"], state["bandejas"])
            self.assertEqual(saved["schedule"], state["schedule"])

    def test_clear_monitor_results_rejects_cycle_in_progress(self):
        import ui_server
        from monitor_store import STATUS_DETECTADO, default_state, record_result, save_state

        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            state = default_state()
            record_result(state, "00Q000000000001AAA", "AR", STATUS_DETECTADO)
            save_state(self._state_file(tmp), state)
            self.assertTrue(ui_server.cycle_lock.acquire(blocking=False))
            try:
                status, payload = self._request("POST", "/api/monitor/clear-results")
            finally:
                ui_server.cycle_lock.release()

            # La limpieza se encola: con la revisión a mitad responde 202 y la
            # tarea queda pendiente hasta que el ciclo libera el navegador.
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
            self.assertEqual(ui_server.pending_operations[0]["route"], "monitor_clear_results")
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(len(saved["results"]), 1)

            # Al despachar con el ciclo libre la limpieza se ejecuta sola.
            with ui_server.run_lock:
                ui_server._drain_pending_locked()
            self.assertEqual(ui_server.pending_operations, [])
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            self.assertEqual(saved["results"], [])

    def test_clear_monitor_results_requires_token(self):
        status, _ = self._request("POST", "/api/monitor/clear-results", token=None)
        self.assertEqual(status, 403)

    def test_enqueue_operation_dedupes_the_same_task(self):
        """Apretar la misma acción dos veces mientras está ocupada no llena la
        cola: la segunda vez devuelve la posición existente, sin duplicar."""
        import ui_server

        first = ui_server.enqueue_operation("/run")
        second = ui_server.enqueue_operation("/run")
        third = ui_server.enqueue_operation("monitor_clear_results")
        self.assertEqual(first, second)
        self.assertEqual(len(ui_server.pending_operations), 2)
        self.assertEqual(third, 2)

    def test_monitor_check_enqueues_while_cycle_or_run_active(self):
        """La revisión manual con algo en curso se encola (202) en vez del
        409 'ya hay una revision en curso'; despacha al liberarse."""
        import ui_server

        ui_server.monitor_cycle_active = True
        try:
            status, payload = self._request("POST", "/api/monitor/check")
            self.assertEqual(status, 202)
            self.assertEqual(payload["status"], "encolado")
            self.assertEqual(ui_server.pending_operations[0]["route"], "monitor_check")
        finally:
            ui_server.monitor_cycle_active = False

        # Despachada sin nada en curso: dispara el ciclo manual.
        with patch("ui_server.start_manual_check", return_value=True) as check:
            with ui_server.run_lock:
                ui_server._drain_pending_locked()
            self.assertEqual(ui_server.pending_operations, [])
            check.assert_called_once()

    def test_monitor_check_stays_queued_while_a_run_is_live(self):
        """Con corrida viva el ciclo se autopausaría (run_activo): la
        revisión espera en la cola hasta que no quede nada vivo."""
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["documentacion"] = runner
        try:
            with patch("ui_server.start_manual_check") as check, patch("ui_server.TURNOS_ACTIVOS", False):
                ui_server.pending_operations.append({"route": "monitor_check", "operation": "monitor_check"})
                with ui_server.run_lock:
                    ui_server._drain_pending_locked()
                self.assertEqual(len(ui_server.pending_operations), 1)
                check.assert_not_called()
        finally:
            ui_server.running_operations.clear()

    def test_run_allowed_while_monitor_cycle_active(self):
        """El monitor trabaja en su propia ventana: documentación/cierre pueden
        arrancar en paralelo a mitad de un ciclo (cada runner abre su pestaña)."""
        import ui_server

        ui_server.monitor_cycle_active = True
        try:
            with (
                TemporaryDirectory() as tmp,
                patch.object(ui_server, "ROOT", Path(tmp)),
                patch.object(ui_server, "load_config", return_value={}),
                patch("ui_server.debugger_is_listening", return_value=True),
                patch("ui_server.debugger_http_ready", return_value=True),
                patch("ui_server.debugger_session_attachable", return_value=True),
                patch("ui_server.subprocess.Popen") as popen,
            ):
                popen.return_value.poll.return_value = None
                (Path(tmp) / "queues").mkdir()
                (Path(tmp) / "queues" / "cola_activa.json").write_text(
                    json.dumps(
                        {
                            "country": "colombia_mexico",
                            "leads": [
                                {
                                    "lead_id": "00Q000000000001AAA",
                                    "attempts": [
                                        {
                                            "result": "No contesta",
                                            "date": "1/10/2026",
                                            "time": "10:00",
                                            "call_id": "MX-001",
                                        }
                                    ],
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                status, payload = self._request("POST", "/run")
                self.assertEqual(status, 202)
                self.assertEqual(payload["status"], "iniciado")
                popen.assert_called_once()
        finally:
            ui_server.monitor_cycle_active = False

    def test_status_reports_monitor_cycle(self):
        import ui_server

        ui_server.monitor_cycle_active = True
        try:
            status, payload = self._request("GET", "/status", token=None)
            self.assertEqual(status, 200)
            self.assertTrue(payload["monitor_cycle"])
        finally:
            ui_server.monitor_cycle_active = False

    def test_monitor_payload_includes_solo_listar_and_cycle(self):
        with TemporaryDirectory() as tmp, patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
            status, payload = self._request("GET", "/api/monitor")
        self.assertEqual(status, 200)
        self.assertFalse(payload["solo_listar"])
        self.assertIn("cycle_running", payload)
        self.assertIn("bot_running", payload)


class MonitorTickTests(unittest.TestCase):
    """Un ciclo del monitor con el navegador simulado."""

    def setUp(self):
        import ui_server

        ui_server.monitor_driver = None
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()
        # El gate de calentamiento depende del reloj de pared: sin parchear,
        # un reinicio reciente pausa el ciclo y los tests quedan a merced del
        # orden/timing de la suite. "listo" es el default; cada test que
        # necesita otro estado lo parchea localmente.
        patcher = patch("ui_server.estado_calentamiento", return_value="listo")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        import ui_server

        ui_server.monitor_driver = None
        ui_server.monitor_cycle_active = False
        ui_server.monitor_window_handle = None
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()

    def _config(self, tmp):
        return {
            "browser": "edge",
            "profile_directory": "perfil",
            "ui_output_directory": "ui_output",
            "timeouts": {"page_load_seconds": 5},
        }

    def _enabled_state(self, tmp):
        from monitor_store import validate_bandejas

        state_path = Path(tmp) / "monitor_state.json"
        from monitor_store import default_state, save_state

        state = default_state()
        state["enabled"] = True
        # Sin franjas (propias o del equipo) el monitor no toma nada: el
        # estado "habilitado" del test incluye una franja que cubre todo el
        # día para que el ciclo corra.
        state["schedule"] = [{"start": "00:00", "end": "23:59"}]
        state["bandejas"] = validate_bandejas(
            [
                {
                    "code": "AR",
                    "enabled": True,
                    "url": "https://sf.example/lightning/r/Report/00O1/view",
                }
            ]
        )
        save_state(state_path, state)
        return patch("ui_server.monitor_state_path", return_value=state_path)

    def test_tick_does_nothing_when_disabled(self):
        import ui_server

        with TemporaryDirectory() as tmp:
            with patch("ui_server.monitor_state_path", return_value=self._state_file(tmp)):
                events = ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(events, [])

    def _state_file(self, tmp):
        return Path(tmp) / "monitor_state.json"

    def test_tick_pauses_while_a_run_is_active(self):
        """Sin turnos (flag apagado) una corrida viva autopausa el ciclo."""
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["documentacion"] = runner
        try:
            with (
                TemporaryDirectory() as tmp,
                self._enabled_state(tmp),
                patch("ui_server.detect_browser") as detect,
                patch("ui_server.TURNOS_ACTIVOS", False),
            ):
                events = ui_server.monitor_tick(self._config(tmp))
                self.assertEqual(events, [])
                detect.assert_not_called()
                saved = json.loads((Path(tmp) / "monitor_state.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["paused_reason"], "run_activo")
        finally:
            ui_server.running_operations.clear()

    def test_tick_pauses_outside_schedule(self):
        """Sin franja que cubra la bandeja habilitada (la única cerrada es
        de MX y su drenaje no corre porque MX está apagada): pausa."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["schedule"] = [{"start": "00:00", "end": "00:01", "bandejas": ["MX"]}]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with patch("ui_server.detect_browser") as detect:
                events = ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(events, [])
            detect.assert_not_called()
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["paused_reason"], "fuera_de_horario")

    def test_tick_pause_broadcasts_reason_to_sse(self):
        """La pausa no emite cycle_start/end: sin este broadcast la tarjeta
        de estado quedaba congelada mostrando un motivo viejo."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["schedule"] = []
            state["equipo"] = []
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                patch("ui_server.detect_browser"),
                patch("ui_server.broadcast_event") as broadcast,
            ):
                ui_server.monitor_tick(self._config(tmp))
        monitor_state_events = [
            call.args[0] for call in broadcast.call_args_list if call.args[0].get("type") == "monitor_state"
        ]
        self.assertIn("fuera_de_horario", [e.get("paused_reason") for e in monitor_state_events])

    def test_tick_cycle_broadcasts_cleared_pause(self):
        """Tras un ciclo exitoso el broadcast empuja paused_reason=None para
        que la vista salga de 'En espera' sin recargar la página."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]),
                patch("ui_server.broadcast_event") as broadcast,
            ):
                ui_server.monitor_tick(self._config(tmp))
        monitor_state_events = [
            call.args[0] for call in broadcast.call_args_list if call.args[0].get("type") == "monitor_state"
        ]
        self.assertTrue(monitor_state_events)
        last = monitor_state_events[-1]
        self.assertIsNone(last["paused_reason"])
        self.assertIn("last_cycle_at", last)

    def test_cycle_start_clears_stale_pause(self):
        """La pausa persistida es del ciclo anterior: apenas arranca un ciclo
        nuevo el estado ya no la muestra — si no, la tarjeta dice "fuera de
        horario" durante todo lo que tarda el ciclo en terminar."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["paused_reason"] = "fuera_de_horario"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            seen = {}

            def fake_run_cycle(driver, config, state_arg, timeout_seconds, **kwargs):
                saved = json.loads(state_path.read_text(encoding="utf-8"))
                seen["paused_reason"] = saved["paused_reason"]
                return []

            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", side_effect=fake_run_cycle),
            ):
                ui_server.monitor_tick(self._config(tmp))
        self.assertIsNone(seen["paused_reason"])

    def test_tick_pauses_without_any_shift(self):
        """Sin franja propia ni del equipo no hay turno: el monitor no toma
        leads — esperan en la cola."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["schedule"] = []
            state["equipo"] = []
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with patch("ui_server.detect_browser") as detect:
                events = ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(events, [])
            detect.assert_not_called()
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["paused_reason"], "fuera_de_horario")

    def test_tick_runs_when_team_shift_active(self):
        """Sin franja propia pero con franja del equipo vigente: el ciclo
        corre (los leads se reasignan a esa persona)."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["schedule"] = []
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                patch(
                    "ui_server._encargada_activa",
                    return_value={"nombre": "Ana", "franjas": [{"start": "00:00", "end": "23:59"}]},
                ),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
                cycle.assert_called_once()

    def test_manual_check_without_shift_lists_only(self):
        """Revisión manual sin turno vigente: corre en modo prueba — lista
        `detectado` sin tomar leads ni persistir el flag."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["schedule"] = []
            state["equipo"] = []
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]) as cycle,
            ):
                ui_server._monitor_cycle(self._config(tmp), force=True)
            cycle.assert_called_once()
            self.assertTrue(cycle.call_args.args[2]["solo_listar"])
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertFalse(saved["solo_listar"])

    def test_scan_log_distinguishes_qualif_without_id(self):
        """Un escaneo con propietario QUALIF pero sin ID loguea el conteo:
        distingue 'bandeja vacía' de 'fila QUALIF sin identidad' — el caso
        de AR que leía 0 sin asignar sin explicación."""
        import io
        from contextlib import redirect_stdout

        import ui_server

        scan_event = {
            "type": "bandeja_scan",
            "bandeja": "AR",
            "rows": 27,
            "unassigned": 0,
            "unassigned_owner": "AR_LEAD_QUALIF",
            "owners_seen": ["AR_LEAD_QUALIF"],
            "owner_without_id": 2,
            "horizontal_passes": 3,
        }
        output = io.StringIO()
        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[scan_event]),
                redirect_stdout(output),
            ):
                ui_server._monitor_cycle(self._config(tmp), force=True)
        log = output.getvalue()
        self.assertIn("2 QUALIF sin ID", log)
        self.assertIn("27 filas, 0 sin asignar", log)

    def test_auto_restart_after_repeated_wedged_cycles(self):
        """Tras AUTO_RESTART_AFTER_FAILURES ciclos seguidos sin conectar al
        navegador, el dedicado se reinicia solo (una vez)."""
        import time

        import ui_server
        from browser_factory import BrowserAttachError

        ui_server.consecutive_browser_failures = 0
        # Pasado el cooldown pero dentro del reinicio programado de 4 h —
        # así el único restart posible es el automático por fallos.
        ui_server.browser_started_monotonic = time.monotonic() - ui_server.AUTO_RESTART_COOLDOWN_SECONDS - 1
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                with (
                    patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                    patch(
                        "ui_server.create_driver",
                        side_effect=BrowserAttachError("El puerto de depuración parece trabado", wedged=True),
                    ),
                    patch("ui_server.restart_browser") as restart,
                ):
                    for _ in range(ui_server.AUTO_RESTART_AFTER_FAILURES + 1):
                        ui_server.monitor_tick(self._config(tmp))
                restart.assert_called_once()
        finally:
            ui_server.consecutive_browser_failures = 0
            ui_server.browser_started_monotonic = time.monotonic()

    def test_auto_restart_waits_for_threshold(self):
        """Menos ciclos fallidos que el umbral no reinician nada."""
        import time

        import ui_server
        from browser_factory import BrowserAttachError

        ui_server.consecutive_browser_failures = 0
        ui_server.browser_started_monotonic = time.monotonic() - ui_server.AUTO_RESTART_COOLDOWN_SECONDS - 1
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                with (
                    patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                    patch(
                        "ui_server.create_driver",
                        side_effect=BrowserAttachError("El puerto de depuración parece trabado", wedged=True),
                    ),
                    patch("ui_server.restart_browser") as restart,
                ):
                    for _ in range(ui_server.AUTO_RESTART_AFTER_FAILURES - 1):
                        ui_server.monitor_tick(self._config(tmp))
                restart.assert_not_called()
        finally:
            ui_server.consecutive_browser_failures = 0
            ui_server.browser_started_monotonic = time.monotonic()

    def test_auto_restart_fires_after_monitor_turn_released(self):
        """El reinicio automático no corre con el turno "monitor" tomado:
        ``restart_browser`` hace ``acquire_forever("reinicio")`` y espera a
        que el titular libere — si el titular es el mismo hilo del ciclo se
        bloquea para siempre (holder 'monitor' congelado + waiter
        'reinicio' eterno, observado en el sqlite real). El restart debe
        dispararse recién cuando el turno ya está libre."""
        import sqlite3
        import time

        import ui_server
        from browser_factory import BrowserAttachError
        from browser_lease import lease_path

        ui_server.consecutive_browser_failures = ui_server.AUTO_RESTART_AFTER_FAILURES - 1
        ui_server.browser_started_monotonic = time.monotonic() - ui_server.AUTO_RESTART_COOLDOWN_SECONDS - 1
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                config = self._config(tmp)
                config["ui_output_directory"] = str(Path(tmp) / "ui_output")
                holder_al_reiniciar = []

                def spy(cfg):
                    conn = sqlite3.connect(str(lease_path(cfg)), timeout=5)
                    try:
                        row = conn.execute("SELECT holder FROM lease WHERE id = 1").fetchone()
                        holder_al_reiniciar.append(row[0] if row else "<sin fila>")
                    finally:
                        conn.close()

                with (
                    patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                    patch(
                        "ui_server.create_driver",
                        side_effect=BrowserAttachError("El puerto de depuración parece trabado", wedged=True),
                    ),
                    patch("ui_server.restart_browser", side_effect=spy),
                ):
                    ui_server.monitor_tick(config)
                self.assertEqual(holder_al_reiniciar, [None])
        finally:
            ui_server.consecutive_browser_failures = 0
            ui_server.browser_started_monotonic = time.monotonic()

    def test_auto_restart_respects_recent_restart_cooldown(self):
        """Si el navegador se reinició hace menos del cooldown, no se
        reinicia en bucle aunque los ciclos sigan fallando."""
        import time

        import ui_server
        from browser_factory import BrowserAttachError

        ui_server.consecutive_browser_failures = 0
        ui_server.browser_started_monotonic = time.monotonic()
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                with (
                    patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                    patch(
                        "ui_server.create_driver",
                        side_effect=BrowserAttachError("El puerto de depuración parece trabado", wedged=True),
                    ),
                    patch("ui_server.restart_browser") as restart,
                ):
                    for _ in range(ui_server.AUTO_RESTART_AFTER_FAILURES + 2):
                        ui_server.monitor_tick(self._config(tmp))
                restart.assert_not_called()
        finally:
            ui_server.consecutive_browser_failures = 0
            ui_server.browser_started_monotonic = time.monotonic()

    def test_driver_wedge_error_counts_toward_auto_restart(self):
        """Un comando de sesión que cuelga (MaxRetryError/ReadTimeout) es
        wedge de navegador: cuenta para el auto-reinicio y la UI muestra el
        motivo accionable — antes quedaba 'error:MaxRetryError' para siempre."""
        import time

        from urllib3.exceptions import MaxRetryError

        import ui_server

        ui_server.consecutive_browser_failures = 0
        ui_server.browser_started_monotonic = time.monotonic() - ui_server.AUTO_RESTART_COOLDOWN_SECONDS - 1
        wedge = MaxRetryError(None, "/session/x/window/handles", Exception("read timed out"))
        driver = unittest.mock.Mock()
        driver.current_url = "https://sf.example/report"
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                with (
                    patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                    patch("ui_server.create_driver", return_value=driver),
                    patch("ui_server.ensure_monitor_window"),
                    patch("ui_server.release_driver"),
                    patch("ui_server.run_cycle", side_effect=wedge),
                    patch("ui_server.restart_browser") as restart,
                ):
                    for _ in range(ui_server.AUTO_RESTART_AFTER_FAILURES + 1):
                        ui_server.monitor_tick(self._config(tmp))
                restart.assert_called_once()
                saved = json.loads((Path(tmp) / "monitor_state.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["paused_reason"], "navegador_trabado")
        finally:
            ui_server.consecutive_browser_failures = 0
            ui_server.browser_started_monotonic = time.monotonic()

    def test_wedged_cycle_discards_dead_session_without_blocking(self):
        """Tras un wedge la sesión persistente se descarta (el próximo ciclo
        crea una nueva en vez de re-sondear el cadáver ~120 s) y el descarte
        no bloquea el fin del ciclo: quit() corre en un daemon."""
        import threading as _threading

        import ui_server

        driver = unittest.mock.Mock()
        driver.current_url = "https://sf.example/report"
        released = _threading.Event()

        def _release(*_args, **_kwargs):
            released.set()

        wedge = RuntimeError("HTTPConnectionPool: Read timed out")
        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=driver),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver", side_effect=_release),
                patch("ui_server.run_cycle", side_effect=wedge),
            ):
                ui_server.monitor_tick(self._config(tmp))
            self.assertIsNone(ui_server.monitor_driver)
            self.assertTrue(released.wait(timeout=5))

    def test_restart_browser_closes_leftover_blank_tab(self):
        """El relanzado abre about:blank como URL inicial: se cierra cuando
        quedan otras pestañas, para no acumular una vacía por reinicio."""
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        targets = [
            {"id": "blank", "url": "about:blank"},
            {"id": "app", "url": "http://127.0.0.1:8765/"},
            {"id": "sf", "url": "https://sf.example"},
        ]
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.subprocess.run"),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser"),
            patch("ui_server.wait_for_debugger", return_value=True),
            patch("ui_server.wait_for_restored_tabs"),
            patch("ui_server.open_missing_tabs"),
            patch("ui_server.debugger_tab_targets", return_value=targets),
            patch("ui_server.close_stuck_debugger_targets") as close_targets,
        ):
            ui_server.restart_browser(config)
        close_targets.assert_called_once_with("127.0.0.1:9222", url_prefixes=("about:blank",))

    def test_restart_browser_keeps_blank_when_it_is_the_only_tab(self):
        """Si about:blank es la única pestaña no se cierra: tumbaría el
        navegador entero."""
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.subprocess.run"),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser"),
            patch("ui_server.wait_for_debugger", return_value=True),
            patch("ui_server.wait_for_restored_tabs"),
            patch("ui_server.open_missing_tabs"),
            patch("ui_server.debugger_tab_targets", return_value=[{"id": "b", "url": "about:blank"}]),
            patch("ui_server.close_stuck_debugger_targets") as close_targets,
        ):
            ui_server.restart_browser(config)
        close_targets.assert_not_called()

    def test_tick_runs_cycle_and_toasts_on_taken(self):
        import ui_server

        events_result = [
            {
                "type": "lead_result",
                "bandeja": "AR",
                "status": "tomado",
                "entry": {
                    "lead_id": "00Q000000000001AAA",
                    "asignado_a": "Roger Velasco",
                    "details": {"nombre": "Ana", "apellido": "Prueba", "preferencia_contacto": "vía whatsapp"},
                },
            }
        ]
        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=object()) as create,
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.release_driver") as release,
            patch("ui_server.run_cycle", return_value=events_result),
            patch("ui_server.windows_toast") as toast,
            patch("ui_server.broadcast_event") as broadcast,
        ):
            events = ui_server.monitor_tick(self._config(tmp))
        self.assertEqual(events, events_result)
        create.assert_called_once()
        release.assert_not_called()  # la sesión del monitor sobrevive al ciclo
        toast.assert_called_once()
        # El toast dice a quién se asignó y el método de contacto.
        self.assertIn("Roger Velasco", toast.call_args.args[1])
        self.assertIn("WhatsApp", toast.call_args.args[1])
        lead_results = [c.args[0] for c in broadcast.call_args_list if c.args[0]["type"] == "lead_result"]
        self.assertEqual(lead_results, events_result)

    def test_tick_toasts_error_status(self):
        """Un lead con error de toma avisa en el toast (❌), una sola vez."""
        import ui_server
        from monitor_store import record_result

        def _cycle(driver, config, state, timeout_seconds, diag_dir=None):
            record_result(state, "00Q000000000001AAA", "AR", "error")
            return [
                {
                    "type": "lead_result",
                    "bandeja": "AR",
                    "status": "error",
                    "entry": {"lead_id": "00Q000000000001AAA", "details": {"nombre": "Ana"}},
                }
            ]

        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=object()),
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.release_driver"),
            patch("ui_server.run_cycle", side_effect=_cycle),
            patch("ui_server.windows_toast") as toast,
            patch("ui_server.broadcast_event"),
        ):
            ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(toast.call_count, 1)
            self.assertIn("Ana", toast.call_args.args[1])
            self.assertIn("error", toast.call_args.args[1])
            # Segundo ciclo: el error ya estaba registrado — no re-suena.
            ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(toast.call_count, 1)

    def test_tick_toasts_once_per_fresh_detected_lead(self):
        """El aviso "lead nuevo en bandeja" suena una vez por lead: un
        detectado que ya figura en la lista no vuelve a tostar en cada ciclo."""
        import ui_server
        from monitor_store import record_result

        detected = [
            {
                "type": "lead_result",
                "bandeja": "AR",
                "status": "detectado",
                "entry": {"lead_id": "00Q000000000001AAA"},
            }
        ]

        def _cycle(driver, config, state, timeout_seconds, diag_dir=None):
            # Como el ciclo real: registra la entrada en state.results.
            record_result(state, "00Q000000000001AAA", "AR", "detectado")
            return list(detected)

        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=object()),
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.release_driver"),
            patch("ui_server.run_cycle", side_effect=_cycle),
            patch("ui_server.windows_toast") as toast,
            patch("ui_server.broadcast_event"),
        ):
            ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(toast.call_count, 1)
            self.assertIn("nuevo", toast.call_args.args[1])

            ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(toast.call_count, 1)

    def test_toast_lines_identifican_bandeja_en_cada_estado(self):
        """Cada línea del toast nombra su bandeja con bandera — el 'color'
        de país pedido, ya que el toast de Windows no admite colores."""
        import ui_server

        events = [
            {
                "type": "lead_result",
                "bandeja": "CO",
                "status": "tomado",
                "entry": {"lead_id": "L1", "asignado_a": "Ana", "details": {"nombre": "Raul"}},
            },
            {
                "type": "lead_result",
                "bandeja": "MX",
                "status": "error",
                "entry": {"lead_id": "L2", "details": {"nombre": "Luis"}},
            },
            {
                "type": "lead_result",
                "bandeja": "AR",
                "status": "no_verificado",
                "entry": {"lead_id": "L3", "details": {"nombre": "Marta"}},
            },
            {
                "type": "lead_result",
                "bandeja": "CO",
                "status": "tomado_por_otro",
                "entry": {"lead_id": "L4", "details": {"nombre": "Juan"}},
            },
            {
                "type": "lead_result",
                "bandeja": "CO",
                "status": "detectado",
                "entry": {"lead_id": "L5", "details": {"nombre": "Ana"}},
            },
        ]
        lines = ui_server._lead_toast_lines(events, {})
        self.assertEqual(len(lines), 5)
        self.assertIn("🇨🇴 CO", lines[0])
        self.assertIn("🇲🇽 MX", lines[1])
        self.assertIn("🇦🇷 AR", lines[2])
        self.assertIn("🇨🇴 CO", lines[3])
        self.assertIn("🇨🇴 CO", lines[4])

    def test_tick_no_toast_when_notificar_off(self):
        """Con Notificar apagado el ciclo detecta pero no llama al toast."""
        import ui_server
        from monitor_store import record_result

        detected = [
            {
                "type": "lead_result",
                "bandeja": "AR",
                "status": "detectado",
                "entry": {"lead_id": "00Q000000000001AAA"},
            }
        ]

        def _cycle(driver, config, state, timeout_seconds, diag_dir=None):
            record_result(state, "00Q000000000001AAA", "AR", "detectado")
            return list(detected)

        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=object()),
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.release_driver"),
            patch("ui_server.run_cycle", side_effect=_cycle),
            patch("ui_server.windows_toast") as toast,
            patch("ui_server.broadcast_event"),
        ):
            saved = json.loads(self._state_file(tmp).read_text(encoding="utf-8"))
            saved["notificar"] = False
            self._state_file(tmp).write_text(json.dumps(saved), encoding="utf-8")
            ui_server.monitor_tick(self._config(tmp))
            toast.assert_not_called()

    def test_tick_cycle_error_waits_next_interval(self):
        import ui_server

        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", side_effect=RuntimeError("no browser")),
            patch("ui_server.windows_toast") as toast,
        ):
            events = ui_server.monitor_tick(self._config(tmp))
            self.assertEqual(events[0]["type"], "cycle_error")
            toast.assert_not_called()
            saved = json.loads((Path(tmp) / "monitor_state.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["paused_reason"].startswith("error:"))

    def test_forced_tick_ignores_toggle_and_schedule(self):
        """La revisión manual corre aunque el monitor esté apagado y fuera de franja."""
        import ui_server

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            state_path = Path(tmp) / "monitor_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["enabled"] = False
            state["schedule"] = [{"start": "00:00", "end": "00:01"}]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                patch("ui_server.within_schedule", return_value=False),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp), force=True)
                cycle.assert_called_once()

    def test_forced_tick_still_respects_active_run_and_missing_bandejas(self):
        import ui_server

        runner = unittest.mock.Mock()
        runner.poll.return_value = None
        ui_server.running_operations["documentacion"] = runner
        try:
            with TemporaryDirectory() as tmp, self._enabled_state(tmp):
                with patch("ui_server.detect_browser") as detect, patch("ui_server.TURNOS_ACTIVOS", False):
                    ui_server.monitor_tick(self._config(tmp), force=True)
                detect.assert_not_called()
                saved = json.loads((Path(tmp) / "monitor_state.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["paused_reason"], "run_activo")
        finally:
            ui_server.running_operations.clear()

    def test_start_manual_check_refuses_overlapping_cycles(self):
        import ui_server

        self.assertTrue(ui_server.cycle_lock.acquire(blocking=False))
        try:
            self.assertFalse(ui_server.start_manual_check({}))
        finally:
            ui_server.cycle_lock.release()

    def test_ensure_monitor_window_creates_and_reuses_dedicated_window(self):
        """La ventana del monitor se crea una vez y se reusa: no toca las del usuario."""
        import ui_server

        driver = unittest.mock.Mock()
        driver.window_handles = ["main", "monitor-win"]
        driver.current_window_handle = "monitor-win"
        ui_server.monitor_window_handle = None
        try:
            self.assertEqual(ui_server.ensure_monitor_window(driver), "monitor-win")
            driver.switch_to.new_window.assert_called_once_with("window")
            # Segundo ciclo: la ventana ya existe y el handle activo ES el
            # del monitor — no hay switch (cada switch_to.window dispara
            # Page.bringToFront y le robaría el foco al usuario).
            driver.switch_to.new_window.reset_mock()
            ui_server.ensure_monitor_window(driver)
            driver.switch_to.new_window.assert_not_called()
            driver.switch_to.window.assert_not_called()
        finally:
            ui_server.monitor_window_handle = None

    def test_monitor_window_widens_when_screen_allows(self):
        """Escritorio amplio: la ventana dedicada se estira hasta 1600px —
        menos pasadas del barrido horizontal en reportes anchos."""
        import ui_server

        driver = unittest.mock.Mock()
        driver.window_handles = ["main", "win"]
        driver.current_window_handle = "win"
        driver.execute_script.return_value = 1920
        ui_server.monitor_window_handle = None
        try:
            ui_server.ensure_monitor_window(driver)
            driver.set_window_rect.assert_called_once_with(x=60, y=60, width=1600, height=760)
        finally:
            ui_server.monitor_window_handle = None

    def test_monitor_window_uses_available_width_on_medium_screens(self):
        import ui_server

        driver = unittest.mock.Mock()
        driver.window_handles = ["main", "win"]
        driver.current_window_handle = "win"
        driver.execute_script.return_value = 1366
        ui_server.monitor_window_handle = None
        try:
            ui_server.ensure_monitor_window(driver)
            driver.set_window_rect.assert_called_once_with(x=60, y=60, width=1226, height=760)
        finally:
            ui_server.monitor_window_handle = None

    def test_monitor_window_keeps_fallback_on_small_or_failed_probe(self):
        """Pantalla chica o sondeo rechazado: se conserva el rectángulo de
        siempre — el barrido horizontal cubre la diferencia."""
        import ui_server

        for probe in (1280, RuntimeError("no js")):
            driver = unittest.mock.Mock()
            driver.window_handles = ["main", "win"]
            driver.current_window_handle = "win"
            if isinstance(probe, Exception):
                driver.execute_script.side_effect = probe
            else:
                driver.execute_script.return_value = probe
            ui_server.monitor_window_handle = None
            try:
                ui_server.ensure_monitor_window(driver)
                driver.set_window_rect.assert_called_once_with(x=60, y=60, width=1150, height=760)
            finally:
                ui_server.monitor_window_handle = None

    def test_ensure_monitor_window_adopts_the_restored_window(self):
        """Tras reiniciar el navegador, la ventana restaurada se adopta en vez de duplicarse."""
        import ui_server

        report = "https://sf.example/lightning/r/Report/00O1/view"
        driver = unittest.mock.Mock()
        driver.window_handles = ["main-tab", "CDwindow-REST1"]
        driver.bot_work_tab_handle = "main-tab"
        ui_server.monitor_window_handle = "stale-handle"
        try:
            with patch(
                "ui_server.debugger_tab_targets",
                return_value=[
                    {"id": "OTHER1", "url": "http://127.0.0.1:8765/"},
                    {"id": "REST1", "url": report},
                ],
            ):
                result = ui_server.ensure_monitor_window(
                    driver,
                    adopt_urls=[report],
                    debugger_address="127.0.0.1:9222",
                )
            self.assertEqual(result, "CDwindow-REST1")
            driver.switch_to.new_window.assert_not_called()
            driver.switch_to.window.assert_any_call("CDwindow-REST1")
        finally:
            ui_server.monitor_window_handle = None

    def test_ensure_monitor_window_adopts_window_left_on_a_lead(self):
        """Tras un Pick Up la ventana del monitor queda en un Lead, no en un reporte."""
        import ui_server

        lead_url = "https://sf.example/lightning/r/Lead/00QbD00000vBrugUAC/view"
        driver = unittest.mock.Mock()
        driver.window_handles = ["work", "monitor-restored"]
        driver.bot_work_tab_handle = "work"
        ui_server.monitor_window_handle = "stale-handle"
        try:
            with patch(
                "ui_server.debugger_tab_targets",
                return_value=[{"id": "monitor-restored", "url": lead_url}],
            ):
                result = ui_server.ensure_monitor_window(
                    driver,
                    adopt_urls=[lead_url, "https://sf.example/lightning/r/Report/00O1/view"],
                    debugger_address="127.0.0.1:9222",
                )
            self.assertEqual(result, "monitor-restored")
            driver.switch_to.new_window.assert_not_called()
        finally:
            ui_server.monitor_window_handle = None

    def test_ensure_monitor_window_survives_a_dead_current_handle(self):
        """La pestaña del lead quedó cerrada tras el ciclo anterior: leer
        ``current_window_handle`` muere pero el handle del monitor sigue
        vivo — hay que volver a él, no romper el ciclo."""
        from selenium.common.exceptions import NoSuchWindowException

        import ui_server

        class DeadCurrentDriver:
            def __init__(self):
                self.window_handles = ["monitor-win"]
                self.bot_work_tab_handle = None
                self.switches = []

            @property
            def current_window_handle(self):
                raise NoSuchWindowException("target window already closed")

            @property
            def switch_to(self):
                owner = self

                class _SwitchTo:
                    def window(self, handle):
                        owner.switches.append(handle)

                    def new_window(self, kind):
                        raise AssertionError("la ventana del monitor existe: no debe crear otra")

                return _SwitchTo()

        driver = DeadCurrentDriver()
        ui_server.monitor_window_handle = "monitor-win"
        try:
            self.assertEqual(ui_server.ensure_monitor_window(driver), "monitor-win")
            self.assertEqual(driver.switches, ["monitor-win"])
        finally:
            ui_server.monitor_window_handle = None

    def test_dead_window_at_cycle_end_does_not_fail_the_cycle(self):
        """La lectura final de ``current_url`` (para ``monitor_url``) puede
        morir si la pestaña se cerró: no debe marcar el ciclo como error."""
        from selenium.common.exceptions import NoSuchWindowException

        import ui_server

        class DeadUrlDriver:
            @property
            def current_url(self):
                raise NoSuchWindowException("target window already closed")

        with TemporaryDirectory() as tmp, self._enabled_state(tmp):
            with (
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=DeadUrlDriver()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]),
            ):
                ui_server._monitor_cycle(self._config(tmp), force=True)
            saved = json.loads((Path(tmp) / "monitor_state.json").read_text(encoding="utf-8"))
        self.assertIsNone(saved.get("paused_reason"))

    def test_ensure_monitor_window_creates_new_when_nothing_to_adopt(self):
        """Sin ventana restaurada que adoptar, se crea una nueva."""
        import ui_server

        driver = unittest.mock.Mock()
        driver.window_handles = ["main-tab"]
        driver.bot_work_tab_handle = "main-tab"
        driver.current_window_handle = "new-win"
        ui_server.monitor_window_handle = None
        try:
            with patch("ui_server.debugger_tab_targets", return_value=[]):
                ui_server.ensure_monitor_window(
                    driver,
                    adopt_urls=["https://sf.example/report"],
                    debugger_address="127.0.0.1:9222",
                )
            driver.switch_to.new_window.assert_called_once_with("window")
        finally:
            ui_server.monitor_window_handle = None

    def test_ensure_monitor_window_closes_the_blank_work_tab(self):
        """La pestaña about:blank que abre create_driver no queda huérfana."""
        import ui_server

        driver = unittest.mock.Mock()
        driver.window_handles = ["work-tab", "monitor-win"]
        driver.current_window_handle = "work-tab"
        driver.bot_work_tab_handle = "work-tab"
        ui_server.monitor_window_handle = "monitor-win"
        try:
            ui_server.ensure_monitor_window(driver)
            driver.close.assert_called_once()  # solo cierra la pestaña de trabajo
            driver.switch_to.window.assert_called_with("monitor-win")
        finally:
            ui_server.monitor_window_handle = None

    def test_release_driver_can_keep_the_monitor_window(self):
        """close_tab=False libera la sesión sin cerrar la ventana del monitor."""
        from browser_factory import release_driver

        driver = unittest.mock.Mock()
        driver.attached_to_persistent_browser = True
        release_driver(driver, close_tab=False)
        driver.close.assert_not_called()
        driver.quit.assert_called_once()

    def test_monitor_driver_reuses_a_live_session(self):
        """El próximo ciclo no paga otra NEW_SESSION: la sesión viva se reusa."""
        import ui_server

        driver = unittest.mock.Mock()  # current_url responde: sesión viva
        ui_server.monitor_driver = driver
        result = ui_server._monitor_driver(self._config(""), "edge", Path("msedge.exe"), "127.0.0.1:9222")
        self.assertIs(result, driver)

    def test_monitor_driver_recreates_a_dead_session(self):
        """Una sesión que ya no responde se descarta y se crea una sola vez."""
        import ui_server

        class DeadDriver:
            attached_to_persistent_browser = False

            @property
            def current_url(self):
                raise ConnectionError("muerta")

            def quit(self):
                pass

        ui_server.monitor_driver = DeadDriver()
        fresh = unittest.mock.Mock()
        with (
            patch("ui_server.create_driver", return_value=fresh) as create,
            patch("ui_server.release_driver"),
        ):
            result = ui_server._monitor_driver(self._config(""), "edge", Path("msedge.exe"), "127.0.0.1:9222")
        self.assertIs(result, fresh)
        create.assert_called_once()

    def test_second_tick_reuses_the_monitor_session(self):
        """Dos ciclos seguidos = una sola creación de sesión (antes: dos)."""
        import ui_server

        driver = unittest.mock.Mock()
        driver.current_url = "https://sf.example/lightning/r/Report/00O1/view"
        with (
            TemporaryDirectory() as tmp,
            self._enabled_state(tmp),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=driver) as create,
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.run_cycle", return_value=[]),
            patch("ui_server.broadcast_event"),
        ):
            config = self._config(tmp)
            ui_server.monitor_tick(config)
            ui_server.monitor_tick(config)
        create.assert_called_once()

    def test_restart_browser_discards_the_monitor_session(self):
        """Tras matar el navegador la sesión persistente queda inválida."""
        import ui_server

        ui_server.monitor_driver = unittest.mock.Mock()
        config = {"browser": "edge", "debugger_address": "127.0.0.1:9222", "profile_directory": "perfil"}
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.subprocess.run"),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser"),
            patch("ui_server.wait_for_debugger", return_value=False),
        ):
            ui_server.restart_browser(config)
        self.assertIsNone(ui_server.monitor_driver)
        self.assertIsNone(ui_server.monitor_window_handle)

    def test_restart_browser_kills_dedicated_profile_when_no_listener(self):
        """Un Edge del perfil con --remote-debugging-port=0 no escucha el
        puerto esperado: sin buscarlo por user-data-dir el relanzamiento
        chocaría con el lock del perfil."""
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        calls = []
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch("ui_server.dedicated_profile_pids", return_value=["4242"]),
            patch("ui_server.subprocess.run", side_effect=lambda *a, **k: calls.append(a[0])),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser") as launch,
            patch("ui_server.wait_for_debugger", return_value=False),
        ):
            ui_server.restart_browser(config)
        self.assertTrue(any("4242" in call for call in calls))
        launch.assert_called_once()

    def test_restart_browser_waits_for_profile_processes_to_die(self):
        """El reinicio debe esperar a que los procesos del perfil dedicado
        mueran antes de relanzar: un Edge cerrándose aún tiene el lock del
        user-data-dir y el nuevo arranque se delega al proceso que muere
        (el puerto nunca abre → loop de navegador_trabado)."""
        import ui_server

        config = {
            "browser": "edge",
            "debugger_address": "127.0.0.1:9222",
            "profile_directory": "perfil",
            "salesforce_url": "https://sf.example",
        }
        pid_calls = []
        with (
            patch("ui_server.find_listening_pid", return_value=None),
            patch(
                "ui_server.dedicated_profile_pids",
                side_effect=lambda profile: pid_calls.append(["4242"] if len(pid_calls) < 3 else []) or pid_calls[-1],
            ),
            patch("ui_server.subprocess.run"),
            patch("ui_server.debugger_is_listening", return_value=False),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.launch_persistent_browser") as launch,
            patch("ui_server.wait_for_debugger", return_value=False),
        ):
            ui_server.restart_browser(config)
        # Esperó hasta que el perfil quedó sin procesos antes de relanzar.
        self.assertGreaterEqual(len(pid_calls), 2)
        launch.assert_called_once()

    def test_dedicated_profile_pids_matches_user_data_dir(self):
        """El listado por proceso reconoce el perfil dedicado con y sin
        comillas, y no confunde perfiles hermanos ni otros ejecutables."""
        import types
        import ui_server

        output = "\n".join(
            [
                '111|"C:\\Edge\\msedge.exe" --user-data-dir="C:\\Perfil\\edge-profile" --remote-debugging-port=0',
                "222|msedge.exe --user-data-dir=C:\\Otro\\perfil",
                "333|msedge.exe --type=renderer",
            ]
        )
        with patch(
            "ui_server.subprocess.run",
            return_value=types.SimpleNamespace(stdout=output),
        ):
            pids = ui_server.dedicated_profile_pids(Path("C:/Perfil/edge-profile"))
        self.assertEqual(pids, ["111"])


class DrenajePostCierreTests(unittest.TestCase):
    """Drenaje post-cierre por obligación, no por tiempo: una franja que
    cerró deja una marca persistida y el próximo tick corre el scan aunque
    la gracia haya vencido (ciclo trabado) o el server se haya reiniciado
    — caso real del 17-dic: un ciclo de 10 min se comió la gracia y el
    lead ingresado 11:55 quedó huérfano hasta el día siguiente."""

    def setUp(self):
        import ui_server

        ui_server.monitor_driver = None
        ui_server.monitor_cycle_active = False
        ui_server.monitor_window_handle = None
        ui_server.running_operations.clear()
        ui_server.pending_operations.clear()
        patcher = patch("ui_server.estado_calentamiento", return_value="listo")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        import ui_server

        ui_server.monitor_driver = None
        ui_server.monitor_cycle_active = False
        ui_server.monitor_window_handle = None

    def _config(self, tmp):
        return {
            "browser": "edge",
            "profile_directory": "perfil",
            "ui_output_directory": "ui_output",
            "timeouts": {"page_load_seconds": 5},
        }

    def _state_path(self, tmp):
        return Path(tmp) / "monitor_state.json"

    def _cerrada_state(self, tmp):
        """AR habilitada, franja propia 09:00–10:00 (los tests simulan las
        10:30: fuera de gracia) y equipo vacío."""
        from monitor_store import default_state, save_state, validate_bandejas

        state_path = self._state_path(tmp)
        state = default_state()
        state["enabled"] = True
        state["schedule"] = [{"start": "09:00", "end": "10:00", "bandejas": ["AR"]}]
        state["equipo"] = []
        state["bandejas"] = validate_bandejas(
            [{"code": "AR", "enabled": True, "url": "https://sf.example/lightning/r/Report/00O1/view"}]
        )
        save_state(state_path, state)
        return patch("ui_server.monitor_state_path", return_value=state_path)

    @staticmethod
    def _fixed(hour, minute):
        from datetime import datetime

        fixed = datetime(2026, 12, 17, hour, minute)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        return FixedDatetime

    def _clock(self, hour, minute):
        from contextlib import contextmanager

        fixed = self._fixed(hour, minute)

        @contextmanager
        def _frozen():
            with (
                patch("monitor_store.datetime", fixed),
                patch("lead_monitor.datetime", fixed),
                patch("ui_server.datetime", fixed),
            ):
                yield

        return _frozen()

    def _saved(self, tmp):
        return json.loads(self._state_path(tmp).read_text(encoding="utf-8"))

    def test_drenaje_corre_scan_fuera_de_gracia(self):
        """Franja cerrada 10:00, son las 10:30: sin gracia el monitor debe
        correr el drenaje marcado en vez de pausar — y al completar el
        scan la marca queda hecha."""
        import ui_server

        scan = {"type": "bandeja_scan", "bandeja": "AR", "rows": 5, "unassigned": 0}
        with (
            TemporaryDirectory() as tmp,
            self._cerrada_state(tmp),
            self._clock(10, 30),
            patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
            patch("ui_server.create_driver", return_value=object()),
            patch("ui_server.ensure_monitor_window"),
            patch("ui_server.release_driver"),
            patch("ui_server.run_cycle", return_value=[scan]) as cycle,
        ):
            ui_server.monitor_tick(self._config(tmp))
            cycle.assert_called_once()
            saved = self._saved(tmp)
            self.assertIsNone(saved["paused_reason"])
            entry = saved["drenajes_pendientes"]["AR"]
            self.assertEqual(entry["franja_end"], "10:00")
            self.assertTrue(entry["hecho"])

    def test_ciclo_trabado_no_consume_el_drenaje(self):
        """El caso del 17-dic: el ciclo que cubre el cierre falla — la
        marca queda pendiente y el próximo tick corre el drenaje aunque
        la ventana de gracia haya expirado hace rato."""
        import ui_server

        with TemporaryDirectory() as tmp, self._cerrada_state(tmp):
            with (
                self._clock(10, 1),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", side_effect=RuntimeError("wedged")),
            ):
                # Ciclo de gracia trabado: la bandeja nunca se scaneó.
                ui_server.monitor_tick(self._config(tmp))
            marks = self._saved(tmp)["drenajes_pendientes"]
            # En gracia todavía no se marca; el fallo tampoco generó hecho.
            self.assertNotIn("AR", marks)

            scan = {"type": "bandeja_scan", "bandeja": "AR", "rows": 3, "unassigned": 0}
            with (
                self._clock(10, 35),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[scan]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
            cycle.assert_called_once()
            entry = self._saved(tmp)["drenajes_pendientes"]["AR"]
            self.assertTrue(entry["hecho"])

    def test_drenaje_corre_una_sola_vez(self):
        """Con el drenaje hecho y sin franja activa el monitor vuelve a
        pausar con fuera_de_horario — no reabre el día."""
        import ui_server

        with TemporaryDirectory() as tmp, self._cerrada_state(tmp):
            scan = {"type": "bandeja_scan", "bandeja": "AR", "rows": 0, "unassigned": 0}
            with (
                self._clock(10, 30),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[scan]),
            ):
                ui_server.monitor_tick(self._config(tmp))
            with (
                self._clock(10, 31),
                patch("ui_server.detect_browser") as detect,
                patch("ui_server.run_cycle") as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
            detect.assert_not_called()
            cycle.assert_not_called()
            saved = self._saved(tmp)
            self.assertEqual(saved["paused_reason"], "fuera_de_horario")

    def test_drenaje_sobrevive_reinicio(self):
        """Marca pendiente escrita en disco (server caído al cierre): el
        primer tick del arranque corre el drenaje."""
        import ui_server

        with TemporaryDirectory() as tmp, self._cerrada_state(tmp):
            state_path = self._state_path(tmp)
            state = self._saved(tmp)
            state["drenajes_pendientes"] = {"AR": {"franja_end": "10:00", "fecha": "2026-12-17", "hecho": False}}
            state_path.write_text(json.dumps(state), encoding="utf-8")
            scan = {"type": "bandeja_scan", "bandeja": "AR", "rows": 1, "unassigned": 0}
            with (
                self._clock(10, 45),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[scan]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
            cycle.assert_called_once()
            self.assertTrue(self._saved(tmp)["drenajes_pendientes"]["AR"]["hecho"])

    def test_franja_nueva_limpia_drenaje_pendiente(self):
        """Arranca la franja de la tarde de la misma bandeja: la marca del
        cierre de la mañana se limpia — los ciclos normales ya drenan."""
        import ui_server

        with TemporaryDirectory() as tmp, self._cerrada_state(tmp):
            state_path = self._state_path(tmp)
            state = self._saved(tmp)
            state["schedule"] = [
                {"start": "09:00", "end": "10:00", "bandejas": ["AR"]},
                {"start": "14:00", "end": "18:00", "bandejas": ["AR"]},
            ]
            state["drenajes_pendientes"] = {"AR": {"franja_end": "10:00", "fecha": "2026-12-17", "hecho": False}}
            state_path.write_text(json.dumps(state), encoding="utf-8")
            with (
                self._clock(14, 5),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
            cycle.assert_called_once()
            self.assertNotIn("AR", self._saved(tmp)["drenajes_pendientes"])

    def test_solo_listar_corre_drenaje_como_lectura(self):
        """En modo prueba el drenaje corre igual — el flag solo_listar lo
        mantiene como lectura, igual que la gracia."""
        import ui_server

        with TemporaryDirectory() as tmp, self._cerrada_state(tmp):
            state_path = self._state_path(tmp)
            state = self._saved(tmp)
            state["solo_listar"] = True
            state_path.write_text(json.dumps(state), encoding="utf-8")
            scan = {"type": "bandeja_scan", "bandeja": "AR", "rows": 2, "unassigned": 1}
            with (
                self._clock(10, 30),
                patch("ui_server.detect_browser", return_value=("edge", Path("msedge.exe"))),
                patch("ui_server.create_driver", return_value=object()),
                patch("ui_server.ensure_monitor_window"),
                patch("ui_server.release_driver"),
                patch("ui_server.run_cycle", return_value=[scan]) as cycle,
            ):
                ui_server.monitor_tick(self._config(tmp))
            cycle.assert_called_once()
            saved = self._saved(tmp)
            self.assertTrue(saved["solo_listar"])
            self.assertTrue(saved["drenajes_pendientes"]["AR"]["hecho"])


class AperturaApiTests(unittest.TestCase):
    """Endpoints de la recogida de apertura: preview solo-lectura (831/832),
    confirmación exclusiva con comprobante por lead (833/834) y la lista de
    disponibles para Distribuir leads."""

    def setUp(self):
        from monitor_store import default_state, validate_bandejas

        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config = {
            "ui_output_directory": str(Path(self._tmp.name)),
            "timeouts": {"page_load_seconds": 1},
            "lead_list_fields": {},
            "browser": {},
        }
        self.state = default_state()
        self.state["bandejas"] = validate_bandejas(
            [
                {
                    "code": "AR",
                    "enabled": True,
                    "url": "https://example.lightning.force.com/lightning/r/Report/00O123/view",
                    "unassigned_owner": "AR_LEAD_QUALIF",
                    "expected_status": "Nuevo",
                    "tz_offset": 0,
                }
            ]
        )
        self.state["schedule"] = [{"start": "08:00", "end": "17:59"}]
        self.state["equipo"] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("token-x", self.config))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        import ui_server

        ui_server.apertura_previews.clear()
        self.addCleanup(ui_server.apertura_previews.clear)
        self._state_patch = patch("ui_server.monitor_read_state", return_value=self.state)
        self._state_patch.start()
        self.addCleanup(self._state_patch.stop)

    def _post(self, path, payload, token="token-x"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _get(self, path, token="token-x"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _lead(self, lead_id, fecha):
        from report_reader import VisibleLead

        return VisibleLead(
            lead_id=lead_id,
            created_at="",
            details={"estado_candidato": "Nuevo", "fecha_creacion": fecha},
        )

    def _rango(self):
        from datetime import datetime, timedelta

        base = datetime.now() - timedelta(days=3)
        return (
            base.replace(hour=18, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M"),
            (base + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M"),
            base,
        )

    def _lectura_ok(self, leads):
        return (
            patch("ui_server._attach_monitor_driver", return_value=object()),
            patch("ui_server.open_report"),
            patch("ui_server.report_session_lost", return_value=False),
            patch("ui_server.read_bandeja_leads", return_value=(len(leads), leads)),
        )

    def test_preview_pide_barrido_completo_del_reporte(self):
        """La grilla de Lightning solo renderiza el viewport (~35 filas):
        la preview pide el barrido vertical completo — 139 pendientes no
        pueden quedar reducidos a la primera página."""
        desde, hasta, _ = self._rango()
        with (
            patch("ui_server._attach_monitor_driver", return_value=object()),
            patch("ui_server.open_report"),
            patch("ui_server.report_session_lost", return_value=False),
            patch("ui_server.read_bandeja_leads", return_value=(0, [])) as lector,
        ):
            status, _ = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 200)
        self.assertTrue(lector.call_args.kwargs.get("full"))

    def test_preview_sin_token_403(self):
        desde, hasta, _ = self._rango()
        status, _ = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta}, token=None)
        self.assertEqual(status, 403)

    def test_preview_rango_invalido_400(self):
        desde, hasta, _ = self._rango()
        status, body = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": hasta, "hasta": desde})
        self.assertEqual(status, 400)
        self.assertIn("Desde", body["error"])

    def test_preview_bandeja_desconocida_400(self):
        desde, hasta, _ = self._rango()
        status, _ = self._post("/api/apertura/preview", {"bandeja": "XX", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 400)

    def test_preview_lista_clasificados_sin_tocar_leads(self):
        """La preview clasifica cada QUALIF por su hora de creación sin
        abrir registros ni llamar a take_lead (REQ-832)."""
        from datetime import timedelta

        desde, hasta, base = self._rango()
        # Franja nocturna del equipo dentro del rango: el lead de las 22:00
        # es de otro turno — excluido `turno_personal`, no elegible.
        self.state["equipo"] = [{"nombre": "Ana", "franjas": [{"start": "21:00", "end": "23:59", "bandejas": ["AR"]}]}]
        nocturno = (base + timedelta(days=1)).replace(hour=3, minute=30).strftime("%d/%m/%Y %I:%M %p")
        en_franja_equipo = base.replace(hour=22, minute=0).strftime("%d/%m/%Y %I:%M %p")
        fuera = base.replace(hour=10, minute=0).strftime("%d/%m/%Y %I:%M %p")
        leads = [
            self._lead("00Q000000000001AAA", nocturno),
            self._lead("00Q000000000002AAA", en_franja_equipo),
            self._lead("00Q000000000003AAA", fuera),
        ]
        driver_patch, open_patch, lost_patch, read_patch = self._lectura_ok(leads)
        with (
            driver_patch,
            open_patch,
            lost_patch,
            read_patch,
            patch("ui_server.take_lead") as take,
        ):
            status, body = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 200)
        take.assert_not_called()
        self.assertTrue(body["preview_id"])
        self.assertEqual([c["lead_id"] for c in body["candidatos"]], ["00Q000000000001AAA"])
        excluidos = {e["lead_id"]: e["clasificacion"] for e in body["excluidos"]}
        self.assertEqual(
            excluidos,
            {"00Q000000000002AAA": "turno_personal", "00Q000000000003AAA": "fuera_de_rango"},
        )

    def test_preview_lectura_fallida_es_fallo_no_cero(self):
        """Una lectura rota nunca se presenta como "cero pendientes" (832)."""
        desde, hasta, _ = self._rango()
        with (
            patch("ui_server._attach_monitor_driver", side_effect=RuntimeError("sin navegador")),
            patch("ui_server._drop_monitor_driver_async"),
        ):
            status, body = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 502)
        self.assertIn("no se pudo leer", body["error"])

    def test_preview_reintenta_una_vez_tras_sesion_trabada(self):
        """El patrón recurrente del WebDriver: la sesión responde el probe
        pero un comando cuelga. Se descarta y se reintenta una vez — como
        hace el ciclo del monitor — antes de devolver error."""
        desde, hasta, _ = self._rango()
        llamadas = {"attach": 0}

        def attach(_cfg, _state):
            llamadas["attach"] += 1
            if llamadas["attach"] == 1:
                raise RuntimeError("Read timed out")
            return object()

        with (
            patch("ui_server._attach_monitor_driver", side_effect=attach),
            patch("ui_server._drop_monitor_driver_async") as drop,
            patch("ui_server.open_report"),
            patch("ui_server.report_session_lost", return_value=False),
            patch("ui_server.read_bandeja_leads", return_value=(0, [])),
        ):
            status, _ = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 200)
        self.assertEqual(llamadas["attach"], 2)
        drop.assert_called_once()

    def test_preview_dos_fallos_seguidos_siguen_siendo_502(self):
        desde, hasta, _ = self._rango()
        with (
            patch("ui_server._attach_monitor_driver", side_effect=RuntimeError("trabado")),
            patch("ui_server._drop_monitor_driver_async") as drop,
        ):
            status, body = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 502)
        drop.assert_called_once()

    def test_preview_ocupado_409(self):
        """Con el navegador ocupado por un ciclo, la recogida espera (833)."""
        import ui_server

        desde, hasta, _ = self._rango()
        with ui_server.cycle_lock:
            status, _ = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 409)

    def _preview(self, leads):
        desde, hasta, _ = self._rango()
        driver_patch, open_patch, lost_patch, read_patch = self._lectura_ok(leads)
        with driver_patch, open_patch, lost_patch, read_patch:
            status, body = self._post("/api/apertura/preview", {"bandeja": "AR", "desde": desde, "hasta": hasta})
        self.assertEqual(status, 200)
        return body["preview_id"]

    def test_confirm_preview_desconocido_400(self):
        status, _ = self._post("/api/apertura/confirm", {"preview_id": "no-existe", "lead_ids": ["00Q1"]})
        self.assertEqual(status, 400)

    def test_confirm_sin_ids_elegibles_400(self):
        desde, hasta, base = self._rango()
        nocturno = base.replace(hour=23, minute=30).strftime("%d/%m/%Y %I:%M %p")
        preview_id = self._preview([self._lead("00Q000000000001AAA", nocturno)])
        status, _ = self._post(
            "/api/apertura/confirm",
            {"preview_id": preview_id, "lead_ids": ["00Q999999999999AAA"]},
        )
        self.assertEqual(status, 400)

    def test_confirm_toma_elegibles_y_persiste(self):
        """Confirma un elegible: take_lead corre sin equipo ni WhatsApp, el
        lote persiste el comprobante y el lead queda disponible (833/834)."""
        from monitor_store import STATUS_TOMADO

        desde, hasta, base = self._rango()
        nocturno = base.replace(hour=23, minute=30).strftime("%d/%m/%Y %I:%M %p")
        en_franja = base.replace(hour=10, minute=0).strftime("%d/%m/%Y %I:%M %p")
        leads = [self._lead("00Q000000000001AAA", nocturno), self._lead("00Q000000000002AAA", en_franja)]
        preview_id = self._preview(leads)
        with (
            patch("ui_server._attach_monitor_driver", return_value=object()),
            patch(
                "ui_server.take_lead",
                return_value=(STATUS_TOMADO, "Jose Manuel", "", ""),
            ) as take,
        ):
            status, body = self._post(
                "/api/apertura/confirm",
                {
                    "preview_id": preview_id,
                    "lead_ids": ["00Q000000000001AAA", "00Q999999999999AAA"],
                },
            )
        self.assertEqual(status, 200)
        take.assert_called_once()
        self.assertEqual(take.call_args.kwargs["equipo"], None)
        self.assertFalse(take.call_args.kwargs["enviar_whatsapp"])
        self.assertEqual(
            body["resultados"],
            [{"lead_id": "00Q000000000001AAA", "estado": "tomado_confirmado", "propietario": "Jose Manuel"}],
        )
        self.assertEqual(body["rechazados"], ["00Q999999999999AAA"])
        # El comprobante persiste y queda disponible para Distribuir.
        status, disp = self._get("/api/apertura/disponibles?bandeja=AR")
        self.assertEqual(status, 200)
        self.assertEqual([d["lead_id"] for d in disp["disponibles"]], ["00Q000000000001AAA"])

    def test_disponibles_sin_token_403(self):
        status, _ = self._get("/api/apertura/disponibles", token=None)
        self.assertEqual(status, 403)

    def test_disponibles_incluye_detalle_de_lotes(self):
        """Cada lote devuelve sus leads con estado y propietario — la UI
        reconstruye la tabla de resultados tras recargar la página."""
        from apertura_store import ESTADO_TOMADO_CONFIRMADO, ESTADO_ERROR, create_lote, update_lead

        store_dir = Path(self._tmp.name) / "apertura"
        lote = create_lote(store_dir, bandeja="AR", desde="d", hasta="h", lead_ids=["00Q1", "00Q2"])
        update_lead(store_dir, lote["lote_id"], "00Q1", ESTADO_TOMADO_CONFIRMADO, propietario="Jose")
        update_lead(store_dir, lote["lote_id"], "00Q2", ESTADO_ERROR)
        status, body = self._get("/api/apertura/disponibles")
        self.assertEqual(status, 200)
        lotes = body["lotes"]
        self.assertEqual(len(lotes), 1)
        leads = {lead["lead_id"]: lead for lead in lotes[0]["leads"]}
        self.assertEqual(leads["00Q1"]["estado"], ESTADO_TOMADO_CONFIRMADO)
        self.assertEqual(leads["00Q1"]["propietario"], "Jose")
        self.assertEqual(leads["00Q2"]["estado"], ESTADO_ERROR)

    def test_mezclar_unifica_por_lead_id(self):
        """Duplicado archivo+apertura → una fila con el destino del archivo;
        disponible nuevo → fila marcada 'apertura' (REQ-835)."""
        from apertura_store import ESTADO_TOMADO_CONFIRMADO, create_lote, update_lead

        store_dir = Path(self._tmp.name) / "apertura"
        lote = create_lote(store_dir, bandeja="AR", desde="d", hasta="h", lead_ids=["00Q1", "00Q2"])
        update_lead(store_dir, lote["lote_id"], "00Q1", ESTADO_TOMADO_CONFIRMADO)
        update_lead(store_dir, lote["lote_id"], "00Q2", ESTADO_TOMADO_CONFIRMADO)
        status, body = self._post(
            "/api/apertura/mezclar",
            {
                "filas": [{"lead_id": "00Q1", "persona": "Ana", "nombre": "Maria"}],
                "lead_ids": ["00Q1", "00Q2", "00Q9"],
            },
        )
        self.assertEqual(status, 200)
        # La fila del archivo queda intacta y la nueva lleva origen.
        self.assertEqual(body["filas"][0]["persona"], "Ana")
        nueva = body["filas"][1]
        self.assertEqual(nueva["lead_id"], "00Q2")
        self.assertEqual(nueva["origen"], "apertura")
        self.assertEqual(body["agregados"], 1)
        self.assertEqual(body["duplicados"], ["00Q1"])
        self.assertEqual(body["omitidos"], ["00Q9"])

    def test_mezclar_sin_token_403(self):
        status, _ = self._post("/api/apertura/mezclar", {"filas": [], "lead_ids": []}, token=None)
        self.assertEqual(status, 403)


class HistorialApiTests(unittest.TestCase):
    """GET /api/historial: consolidado normalizado de las 4 colas con
    filtros por cola, estado y rango de fechas."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # El historial vive bajo DOCUMENTADOR_HISTORY_DIR cuando está puesta
        # (el harness la apunta a un temporal global): este test la ata a su
        # propio temporal para sembrar y leer lo mismo que el endpoint.
        env = patch.dict(
            os.environ,
            {"DOCUMENTADOR_HISTORY_DIR": str(Path(self._tmp.name) / "ui_output" / "monitor_history")},
        )
        env.start()
        self.addCleanup(env.stop)
        self.queue_dir = Path(self._tmp.name) / "queues"
        self.queue_dir.mkdir()
        self.config = {
            "ui_output_directory": str(Path(self._tmp.name) / "ui_output"),
            "queue_directory": str(self.queue_dir),
            "timeouts": {"page_load_seconds": 1},
            "lead_list_fields": {},
            "browser": {},
        }
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("token-x", self.config))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)

    def _get(self, path, token="token-x"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _post(self, path, payload, token="token-x"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _write_json(self, name, entries):
        (self.queue_dir / name).write_text(json.dumps(entries), encoding="utf-8")

    def _write_jsonl(self, name, lines):
        (self.queue_dir / name).write_text("\n".join(lines), encoding="utf-8")

    def _seed(self):
        self._write_json(
            "cola_activa.resultado.json",
            [
                {
                    "lead_id": "00Q1",
                    "run_id": "run_doc",
                    "status": "guardado",
                    "at": "2026-11-25T10:00:00+00:00",
                    "elapsed_seconds": 18.0,
                    "country": "argentina",
                    "source_file": "leads.csv",
                }
            ],
        )
        self._write_json(
            "cola_cierre_activa.resultado.json",
            [
                {
                    "lead_id": "00Q2",
                    "run_id": "run_cierre",
                    "status": "cerrado_verificado",
                    "at": "2026-11-26T11:00:00+00:00",
                    "elapsed_seconds": 30.0,
                    "reason": "ilocalizable",
                    "country": "argentina",
                }
            ],
        )
        self._write_json(
            "cola_distribucion_activa.resultado.json",
            [
                {
                    "lead_id": "00Q3",
                    "run_id": "run_dist",
                    "status": "reasignado",
                    "at": "2026-11-26T12:00:00+00:00",
                    "elapsed_seconds": 5.0,
                    "persona": "Ana",
                    "modo": "real",
                }
            ],
        )
        self._write_jsonl(
            "cola_laboratorio_activa.resultado.json",
            [
                json.dumps(
                    {
                        "lead_id": "00Q4",
                        "run_id": "run_lab",
                        "status": "documentado_enviado",
                        "at": "2026-11-26T13:00:00+00:00",
                        "elapsed_seconds": 60.0,
                        "engine": "agent_browser",
                    }
                ),
                "{linea rota",
            ],
        )

    def test_sin_token_403(self):
        status, _ = self._get("/api/historial", token=None)
        self.assertEqual(status, 403)

    def test_consolida_las_cuatro_colas_con_shape_normalizado(self):
        self._seed()
        status, body = self._get("/api/historial")
        self.assertEqual(status, 200)
        por_cola = {e["cola"]: e for e in body["entries"]}
        self.assertEqual(set(por_cola), {"documentar", "cierre", "distribucion", "laboratorio"})
        for entry in por_cola.values():
            for key in ("cola", "run_id", "at", "lead_id", "status", "elapsed_seconds", "extra"):
                self.assertIn(key, entry)
        self.assertEqual(por_cola["cierre"]["extra"]["reason"], "ilocalizable")
        self.assertEqual(por_cola["laboratorio"]["lead_id"], "00Q4")

    def test_linea_rota_de_jsonl_no_rompe_la_fuente(self):
        self._seed()
        status, body = self._get("/api/historial?cola=laboratorio")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["entries"]), 1)

    def test_filtro_por_cola_status_y_rango_de_fechas(self):
        self._seed()
        status, body = self._get("/api/historial?cola=cierre&status=revision")
        self.assertEqual(status, 200)
        self.assertEqual(body["entries"], [])
        status, body = self._get("/api/historial?desde=2026-11-26&hasta=2026-11-26")
        colas = {e["cola"] for e in body["entries"]}
        self.assertNotIn("documentar", colas)
        self.assertIn("cierre", colas)

    def test_archivo_faltante_aporta_cero_entradas(self):
        self._write_json(
            "cola_activa.resultado.json",
            [{"lead_id": "00Q1", "run_id": "r", "status": "guardado", "at": "2026-11-26T00:00:00Z"}],
        )
        status, body = self._get("/api/historial")
        self.assertEqual(status, 200)
        self.assertEqual({e["cola"] for e in body["entries"]}, {"documentar"})

    def test_historial_suma_corridas_congeladas_de_laboratorio(self):
        """El activo del laboratorio se limpia por corrida: las anteriores
        viven en laboratorio_<run>.resultado.jsonl y deben aparecer."""
        self._write_jsonl(
            "laboratorio_run_viejo.resultado.jsonl",
            [
                json.dumps(
                    {
                        "lead_id": "00Q9",
                        "run_id": "run_viejo",
                        "status": "documentado_enviado",
                        "at": "2026-11-20T10:00:00+00:00",
                    }
                )
            ],
        )
        self._write_jsonl(
            "cola_laboratorio_activa.resultado.json",
            [
                json.dumps(
                    {
                        "lead_id": "00Q4",
                        "run_id": "run_nuevo",
                        "status": "no_elegible",
                        "at": "2026-11-26T13:00:00+00:00",
                    }
                )
            ],
        )
        status, body = self._get("/api/historial?cola=laboratorio")
        self.assertEqual(status, 200)
        self.assertEqual({e["run_id"] for e in body["entries"]}, {"run_viejo", "run_nuevo"})

    def test_run_ya_congelada_no_se_duplica_desde_el_activo(self):
        """La última corrida vive en el congelado Y en el activo: una sola vez."""
        entry = {
            "lead_id": "00Q9",
            "run_id": "run_dup",
            "status": "documentado_enviado",
            "at": "2026-11-20T10:00:00+00:00",
        }
        self._write_jsonl("laboratorio_run_dup.resultado.jsonl", [json.dumps(entry)])
        self._write_jsonl("cola_laboratorio_activa.resultado.json", [json.dumps(entry)])
        status, body = self._get("/api/historial?cola=laboratorio")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["entries"]), 1)

    def test_historial_suma_corridas_congeladas_de_distribucion(self):
        self._write_json(
            "distribucion_run_viejo.resultado.json",
            [
                {
                    "lead_id": "00Q8",
                    "run_id": "run_viejo",
                    "status": "reasignado",
                    "at": "2026-11-19T10:00:00+00:00",
                }
            ],
        )
        self._write_json(
            "cola_distribucion_activa.resultado.json",
            [
                {
                    "lead_id": "00Q3",
                    "run_id": "run_nuevo",
                    "status": "reasignado",
                    "at": "2026-11-26T12:00:00+00:00",
                }
            ],
        )
        status, body = self._get("/api/historial?cola=distribucion")
        self.assertEqual(status, 200)
        self.assertEqual({e["run_id"] for e in body["entries"]}, {"run_viejo", "run_nuevo"})

    def test_freeze_resultados_por_run_es_idempotente_y_separa_corridas(self):
        import ui_server

        self._write_json(
            "cola_distribucion_activa.resultado.json",
            [
                {"lead_id": "A", "run_id": "r1", "status": "reasignado"},
                {"lead_id": "B", "run_id": "r1", "status": "ya_asignado"},
                {"lead_id": "C", "run_id": "r2", "status": "reasignado"},
            ],
        )
        ui_server.freeze_resultados_por_run(
            self.queue_dir / "cola_distribucion_activa.resultado.json", self.queue_dir, "distribucion"
        )
        r1 = json.loads((self.queue_dir / "distribucion_r1.resultado.json").read_text(encoding="utf-8"))
        r2 = json.loads((self.queue_dir / "distribucion_r2.resultado.json").read_text(encoding="utf-8"))
        self.assertEqual(len(r1), 2)
        self.assertEqual(len(r2), 1)
        # Segunda pasada no duplica.
        ui_server.freeze_resultados_por_run(
            self.queue_dir / "cola_distribucion_activa.resultado.json", self.queue_dir, "distribucion"
        )
        r1b = json.loads((self.queue_dir / "distribucion_r1.resultado.json").read_text(encoding="utf-8"))
        self.assertEqual(len(r1b), 2)

    def test_lectura_aporta_sus_resultados_al_historial(self):
        self._write_json(
            "cola_lectura_activa.resultado.json",
            [
                {
                    "lead_id": "00Q7",
                    "run_id": "run_lectura",
                    "status": "leido",
                    "at": "2026-11-26T15:00:00+00:00",
                    "n_intentos": 3,
                }
            ],
        )
        status, body = self._get("/api/historial")
        self.assertEqual(status, 200)
        lectura = [e for e in body["entries"] if e["cola"] == "lectura"]
        self.assertEqual(len(lectura), 1)
        self.assertEqual(lectura[0]["extra"]["n_intentos"], 3)

    def _seed_monitor_history(self):
        hdir = Path(self._tmp.name) / "ui_output" / "monitor_history"
        hdir.mkdir(parents=True, exist_ok=True)
        (hdir / "monitor_20261130.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"tipo": "power", "at": "2026-11-30T10:00:00+00:00", "estado": "on"}),
                    json.dumps({"tipo": "power", "at": "2026-11-30T11:00:00+00:00", "estado": "off"}),
                    json.dumps(
                        {"tipo": "cycle", "at": "2026-11-30T10:02:00+00:00", "ok": True, "en_franja": True, "dur_s": 10}
                    ),
                    json.dumps(
                        {
                            "tipo": "lead",
                            "at": "2026-11-30T10:03:00+00:00",
                            "status": "tomado",
                            "bandeja": "AR",
                            "latencia_s": 600,
                        }
                    ),
                    json.dumps(
                        {
                            "tipo": "error",
                            "at": "2026-11-30T10:06:00+00:00",
                            "clase": "TimeoutException",
                            "bandeja": "AR",
                        }
                    ),
                    "{linea rota",
                ]
            ),
            encoding="utf-8",
        )

    def test_monitor_historial_sin_token_403(self):
        status, _ = self._get("/api/monitor/historial", token=None)
        self.assertEqual(status, 403)
        status, _ = self._get("/api/monitor/historial/export", token=None)
        self.assertEqual(status, 403)

    def test_monitor_historial_agrega_eventos_del_rango(self):
        self._seed_monitor_history()
        status, body = self._get("/api/monitor/historial?desde=2026-11-30&hasta=2026-11-30")
        self.assertEqual(status, 200)
        self.assertEqual(body["uptime_seconds"], 3600)
        self.assertEqual(body["ciclos"], {"ok": 1, "error": 0})
        self.assertEqual(body["leads"]["tomados"], 1)
        self.assertEqual(body["errores"]["por_tipo"], {"TimeoutException": 1})
        self.assertEqual(body["eventos"]["lead"], 1)

    def test_monitor_historial_export_ndjson(self):
        self._seed_monitor_history()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/monitor/historial/export?hasta=2026-11-30")
        request.add_header("X-Bot-Token", "token-x")
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "application/x-ndjson")
            self.assertIn("monitor_historial_", response.headers.get("Content-Disposition"))
            lines = [line for line in response.read().decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 5)  # la línea rota no se exporta
        for line in lines:
            self.assertIn("tipo", json.loads(line))

    def test_monitor_toggle_registra_evento_power(self):
        status, _ = self._post("/api/monitor/toggle", {}, token="token-x")
        self.assertEqual(status, 200)
        hdir = Path(self._tmp.name) / "ui_output" / "monitor_history"
        events = [e for e in monitor_history.iter_events(hdir) if e.get("tipo") == "power"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["motivo"], "toggle_usuario")
        self.assertEqual(events[0]["estado"], "on")
        self.assertIn("equipo", events[0]["origen"])

    def test_record_cycle_history_vuelca_ciclo_leads_y_errores(self):
        import ui_server

        cfg = dict(self.config)
        state = {"bot_owner": "Ana", "solo_listar": False}
        events = [
            {"type": "bandeja_scan", "bandeja": "AR", "rows": 30, "unassigned": 2},
            {
                "type": "lead_result",
                "bandeja": "AR",
                "status": "tomado",
                "entry": {
                    "lead_id": "00QAAA000000000AAA",
                    "at": "2026-11-30T10:03:00+00:00",
                    "details": {"fecha_creacion": "30/11/2026 09:50 AM", "nombre": "X"},
                    "asignado_a": "Ana",
                },
            },
            {"type": "bandeja_error", "bandeja": "CO", "error": "TimeoutException"},
        ]
        ui_server._record_cycle_history(cfg, state, events, 42.0, en_franja=True)
        hdir = Path(self._tmp.name) / "ui_output" / "monitor_history"
        tipos = [e["tipo"] for e in monitor_history.iter_events(hdir)]
        self.assertEqual(tipos.count("cycle"), 1)
        self.assertEqual(tipos.count("lead"), 1)
        self.assertEqual(tipos.count("error"), 1)
        lead = next(e for e in monitor_history.iter_events(hdir) if e["tipo"] == "lead")
        self.assertEqual(lead["bandeja"], "AR")
        self.assertEqual(lead["asignado_a"], "Ana")
        self.assertIsNotNone(lead.get("latencia_s"))
        self.assertNotIn("nombre", lead)  # sin PII: details no viajan
        cycle = next(e for e in monitor_history.iter_events(hdir) if e["tipo"] == "cycle")
        self.assertTrue(cycle["ok"])
        self.assertTrue(cycle["en_franja"])
        self.assertEqual(cycle["bandejas"][0]["sin_asignar"], 2)

    def test_laboratorio_timestamp_se_normaliza_a_at(self):
        self._write_jsonl(
            "cola_laboratorio_activa.resultado.json",
            [
                json.dumps(
                    {
                        "lead_id": "00Q5",
                        "run_id": "run_lab2",
                        "status": "documentado_enviado",
                        "timestamp": "2026-11-27T07:24:58",
                        "elapsed_seconds": 29.0,
                    }
                )
            ],
        )
        _, body = self._get("/api/historial?cola=laboratorio")
        self.assertEqual(body["entries"][0]["at"], "2026-11-27T07:24:58")

    def test_entrada_legada_sin_run_id_se_agrupa_sin_run(self):
        self._write_json(
            "cola_activa.resultado.json",
            [{"lead_id": "00Q9", "status": "guardado", "at": "2026-11-26T00:00:00Z"}],
        )
        _, body = self._get("/api/historial")
        self.assertEqual(body["entries"][0]["run_id"], "sin_run")


class LaboratorioResultsApiTests(unittest.TestCase):
    """GET /api/laboratorio/results?run_id=…: resultados históricos por
    corrida con los ejes del journal (doc/send/evidencia) en cada lead."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.queue_dir = Path(self._tmp.name) / "queues"
        self.queue_dir.mkdir()
        self.ui_output = Path(self._tmp.name) / "ui_output"
        self.config = {
            "ui_output_directory": str(self.ui_output),
            "queue_directory": str(self.queue_dir),
            "timeouts": {"page_load_seconds": 1},
            "lead_list_fields": {},
            "browser": {},
        }
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("token-x", self.config))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)

    def _get(self, path, token="token-x"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            request.add_header("X-Bot-Token", token)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def _seed_run(self):
        from laboratory_store import LaboratoryStore, store_path_for

        store = LaboratoryStore(store_path_for(self.ui_output))
        store.ensure_campaign("camp_ejes")
        store.register_run("run_ejes", "camp_ejes", "real", "selenium")
        store.begin_operation("camp_ejes", "00Q1", "selenium", 2, "2 INT Se envía WhatsApp")
        store.advance(
            "camp_ejes",
            "00Q1",
            "terminal",
            doc_status="confirmada",
            send_status="confirmado",
            evidence={"outcome": "confirmado", "reason": "toast_positivo", "events": []},
        )
        store.begin_operation("camp_ejes", "00Q2", "selenium", 1, "1 INT Se envía WhatsApp")
        store.finish_run("run_ejes", "finalizado")
        (self.queue_dir / "laboratorio_run_ejes.resultado.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"lead_id": "00Q1", "run_id": "run_ejes", "status": "documentado_enviado"}),
                    json.dumps({"lead_id": "00Q2", "run_id": "run_ejes", "status": "bloqueado"}),
                ]
            ),
            encoding="utf-8",
        )

    def test_resultados_por_corrida_traen_los_ejes_del_journal(self):
        self._seed_run()
        status, body = self._get("/api/laboratorio/results?run_id=run_ejes")
        self.assertEqual(status, 200)
        por_lead = {e["lead_id"]: e for e in body["results"]}
        j1 = por_lead["00Q1"]["journal"]
        self.assertEqual(j1["doc_status"], "confirmada")
        self.assertEqual(j1["send_status"], "confirmado")
        self.assertEqual(j1["evidence"]["outcome"], "confirmado")
        self.assertEqual(j1["evidence"]["reason"], "toast_positivo")
        # La evidencia cruda (eventos/toasts) no sale por la API.
        self.assertNotIn("events", j1["evidence"])
        j2 = por_lead["00Q2"]["journal"]
        self.assertEqual(j2["doc_status"], "pendiente")
        self.assertEqual(j2["send_status"], "pendiente")

    def test_run_id_invalido_no_sale_del_directorio(self):
        status, _ = self._get("/api/laboratorio/results?run_id=../x")
        self.assertEqual(status, 400)

    def test_resultados_sin_run_id_no_llevan_journal(self):
        # Sin run_id el endpoint sirve el activo del repositorio y no
        # enriquece: ninguna entrada puede traer journal.
        status, body = self._get("/api/laboratorio/results")
        self.assertEqual(status, 200)
        self.assertTrue(all("journal" not in e for e in body["results"]))


if __name__ == "__main__":
    unittest.main()
