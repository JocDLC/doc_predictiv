"""Reglas de layout global de documentador_predictivo.html.

El body es ``display:flex``: un flex item con ``margin: 0 auto`` ignora
``align-items: stretch`` y se mide a ``max-content``. Si ``.container`` no
declara un ancho propio, cualquier contenido ancho (la tabla de leads del
monitor llega a ~1600px) estira la página entera y el usuario ve todo
cortado en pantallas angostas — el scroll debía quedar dentro de
``.monitor-table-wrap``, no en el documento.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
UI_PAGE = REPOSITORY_ROOT / "documentador_predictivo.html"


def stylesheet() -> str:
    html = UI_PAGE.read_text(encoding="utf-8")
    return re.search(r"<style>([\s\S]*?)</style>", html).group(1)


def rule_body(selector: str, css: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


class LayoutGlobalTest(unittest.TestCase):
    def test_container_declara_ancho_propio(self) -> None:
        # Sin width propio el container se mide a max-content por el
        # margin:auto + flex del body → scroll horizontal de página.
        body = rule_body(".container", stylesheet())
        self.assertRegex(body, r"\bwidth\s*:\s*100%")
        self.assertIn("margin: 0 auto", body)  # sigue centrada en >1200px

    def test_container_monitor_wide_sigue_sin_tope(self) -> None:
        # El monitor usa toda la pantalla; el fix no puede reintroducir el
        # tope de 1200px en la variante ancha.
        body = rule_body(".container.monitor-wide", stylesheet())
        self.assertIn("max-width: none", body)


if __name__ == "__main__":
    unittest.main()
