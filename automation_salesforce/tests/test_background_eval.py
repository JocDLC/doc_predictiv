"""Tests del eval CDP plano: ejecuta JS en pestañas de fondo sin activarlas."""

import json
import re
import unittest
from unittest.mock import patch

from background_eval import eval_in_page_targets


class FakeWebSocket:
    """Socket CDP en memoria: responde según el método del mensaje enviado."""

    def __init__(self, replies_by_method=None, fail_if=None):
        self.sent = []
        self.closed = False
        self.replies_by_method = replies_by_method or {}
        self.fail_if = fail_if
        self._last = None

    def send(self, payload):
        message = json.loads(payload)
        self.sent.append(message)
        self._last = message

    def recv(self):
        message = self._last
        if self.fail_if and self.fail_if(message):
            raise OSError("target roto")
        if message["method"] == "Target.attachToTarget":
            result = {"sessionId": f"s-{message['params']['targetId']}"}
        else:
            result = self.replies_by_method.get(message["method"], {})
            if callable(result):
                result = result(message)
        return json.dumps({"id": message["id"], "result": result})

    def close(self):
        self.closed = True


def _targets(*pairs):
    return [{"id": tid, "type": "page", "url": url} for tid, url in pairs]


def _eval_reply(message):
    return {"result": {"value": "eval-ok"}}


class EvalInPageTargetsTests(unittest.TestCase):
    def _run(self, ws, url_re=None, target_ids=None, targets=None):
        targets = targets if targets is not None else _targets(("t1", "https://x.lightning.force.com/lead"))
        with (
            patch("background_eval._browser_ws_url", return_value="ws://127.0.0.1:9222/devtools/browser/x"),
            patch("background_eval._list_page_targets", return_value=targets),
        ):
            return eval_in_page_targets(
                "127.0.0.1:9222",
                "return 'probe'",
                url_re=url_re,
                target_ids=target_ids,
                ws_factory=lambda *args, **kwargs: ws,
            )

    def test_evalua_y_devuelve_valor_por_target(self):
        ws = FakeWebSocket({"Runtime.evaluate": _eval_reply})
        results = self._run(ws)
        self.assertEqual(results, {"t1": "eval-ok"})
        # El script viaja envuelto en IIFE (los scripts del bot usan return).
        self.assertIn("(() => {", ws.sent[1]["params"]["expression"])
        methods = [m["method"] for m in ws.sent]
        self.assertEqual(
            methods,
            ["Target.attachToTarget", "Runtime.evaluate", "Target.detachFromTarget"],
        )
        # El attach pidió sesión plana y el eval viajó con sessionId.
        self.assertTrue(ws.sent[0]["params"]["flatten"])
        self.assertIn("sessionId", ws.sent[1])
        self.assertTrue(ws.closed)

    def test_url_re_omite_pestanas_ajenas(self):
        targets = _targets(
            ("t-sf", "https://x.lightning.force.com/lead/00Q"),
            ("t-mail", "https://mail.google.com/inbox"),
        )
        ws = FakeWebSocket({"Runtime.evaluate": _eval_reply})
        results = self._run(ws, url_re=re.compile(r"lightning", re.I), targets=targets)
        self.assertEqual(set(results), {"t-sf"})

    def test_target_ids_acota_el_pase(self):
        targets = _targets(("t1", "https://x/a"), ("t2", "https://x/b"))
        ws = FakeWebSocket({"Runtime.evaluate": _eval_reply})
        results = self._run(ws, target_ids={"t2"}, targets=targets)
        self.assertEqual(set(results), {"t2"})

    def test_target_roto_no_aborta_al_resto(self):
        targets = _targets(("t-roto", "https://x/a"), ("t-ok", "https://x/b"))
        ws = FakeWebSocket(
            {"Runtime.evaluate": _eval_reply},
            fail_if=lambda m: m["method"] == "Target.attachToTarget" and m["params"].get("targetId") == "t-roto",
        )
        results = self._run(ws, targets=targets)
        self.assertEqual(set(results), {"t-ok"})

    def test_canal_caido_devuelve_vacio(self):
        with patch("background_eval._browser_ws_url", side_effect=OSError("refused")):
            self.assertEqual(eval_in_page_targets("127.0.0.1:9222", "x"), {})
        ws_fail = eval_in_page_targets(
            "127.0.0.1:9222",
            "x",
            ws_factory=lambda *a, **k: (_ for _ in ()).throw(OSError("ws down")),
        )
        # Sin targets listados no llega ni a abrir el ws — cubre ambos cortes.
        self.assertEqual(ws_fail, {})

    def test_sin_targets_devuelve_vacio_sin_abrir_ws(self):
        opened = []

        def factory(*args, **kwargs):
            opened.append(True)
            return FakeWebSocket()

        with (
            patch("background_eval._browser_ws_url", return_value="ws://x"),
            patch("background_eval._list_page_targets", return_value=[]),
        ):
            self.assertEqual(eval_in_page_targets("127.0.0.1:9222", "x", ws_factory=factory), {})
        self.assertEqual(opened, [])


if __name__ == "__main__":
    unittest.main()
