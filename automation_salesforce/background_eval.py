"""Evalúa JavaScript en pestañas de fondo sin robar el foco de Windows.

Cada ``driver.switch_to.window`` dispara ``Page.bringToFront``: la ventana
de Edge salta al frente e interrumpe al operario. Este módulo ofrece la
alternativa — sesión CDP plana sobre el WebSocket del navegador:
``Target.attachToTarget(flatten)`` + ``Runtime.evaluate`` por sessionId
ejecutan el script dentro del target sin activarlo (verificado en vivo:
``GetForegroundWindow`` no cambia antes/después).
"""

from __future__ import annotations

import json
import urllib.request

import websocket

DEFAULT_TIMEOUT_SECONDS = 15


def _browser_ws_url(debugger_address: str, timeout_seconds: float) -> str:
    """``webSocketDebuggerUrl`` del navegador (endpoint nivel browser)."""
    host, _, port = str(debugger_address or "").rpartition(":")
    url = f"http://{host or '127.0.0.1'}:{port}/json/version"
    with urllib.request.urlopen(url, timeout=timeout_seconds) as response:
        return json.loads(response.read())["webSocketDebuggerUrl"]


def _list_page_targets(debugger_address: str, timeout_seconds: float) -> list[dict]:
    """Targets ``page`` del depurador: una entrada por pestaña abierta."""
    host, _, port = str(debugger_address or "").rpartition(":")
    url = f"http://{host or '127.0.0.1'}:{port}/json/list"
    with urllib.request.urlopen(url, timeout=timeout_seconds) as response:
        targets = json.loads(response.read())
    return [target for target in targets if target.get("type") == "page"]


def eval_in_page_targets(
    debugger_address: str,
    script: str,
    url_re=None,
    target_ids=None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ws_factory=None,
) -> dict:
    """Evalúa ``script`` en cada target ``page`` (filtrable por ``url_re``).

    Devuelve ``{target_id: valor}`` con el resultado ``returnByValue`` de
    cada target que respondió. Un target que falla (cerrado entre listado
    y attach, eval rechazada) se omite sin abortar el resto. Si el canal
    no puede abrirse, devuelve ``{}`` — los callers deciden si degrada.

    ``url_re``: regex compilada opcional sobre ``target.url`` — solo los
    targets que matchean reciben el eval (p. ej. limitar a Salesforce).
    ``target_ids``: conjunto opcional de ids a evaluar — acota el pase a
    targets ya identificados (p. ej. clic solo donde se halló algo).
    ``ws_factory``: seam de tests — ``websocket.create_connection``.
    """
    try:
        ws_url = _browser_ws_url(debugger_address, timeout_seconds)
        targets = _list_page_targets(debugger_address, timeout_seconds)
    except (OSError, ValueError, KeyError):
        return {}
    if url_re is not None:
        targets = [target for target in targets if url_re.search(str(target.get("url") or ""))]
    if target_ids is not None:
        targets = [target for target in targets if target.get("id") in target_ids]
    if not targets:
        return {}

    factory = ws_factory or websocket.create_connection
    try:
        ws = factory(ws_url, timeout=timeout_seconds)
    except Exception:  # noqa: BLE001 — sin canal plano, el caller degrada
        return {}

    message_id = 0

    def send(method: str, params: dict | None = None, session_id: str | None = None) -> dict | None:
        nonlocal message_id
        message_id += 1
        message = {"id": message_id, "method": method, "params": params or {}}
        if session_id:
            message["sessionId"] = session_id
        try:
            ws.send(json.dumps(message))
            while True:
                reply = json.loads(ws.recv())
                if reply.get("id") == message_id:
                    return reply
        except Exception:  # noqa: BLE001 — target/socket roto: se omite
            return None

    results: dict[str, object] = {}
    try:
        for target in targets:
            target_id = target.get("id")
            if not target_id:
                continue
            reply = send("Target.attachToTarget", {"targetId": target_id, "flatten": True})
            session_id = (reply or {}).get("result", {}).get("sessionId")
            if not session_id:
                continue
            try:
                # Los scripts del bot están escritos para ``execute_script``
                # (cuerpo de función con ``return``): se envuelven en una
                # IIFE porque Runtime.evaluate evalúa una expresión.
                reply = send(
                    "Runtime.evaluate",
                    {"expression": f"(() => {{\n{script}\n}})()", "returnByValue": True},
                    session_id=session_id,
                )
                if reply and "error" not in reply:
                    results[target_id] = reply.get("result", {}).get("result", {}).get("value")
            finally:
                send("Target.detachFromTarget", {"sessionId": session_id})
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001 — cierre best-effort
            pass
    return results
