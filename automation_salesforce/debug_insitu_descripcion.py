"""Diagnóstico in situ del cierre dual Otra información + Descripción.

Abre un Lead real en una pestaña NUEVA del Edge dedicado del bot y ejercita
la ruta exacta del cambio: lapiz de Otra información -> tipear OTRA INFO +
DESCRIPCION en la misma sesión (extra= de prepare_other_information) ->
verificar -> CANCELAR. NO guarda nada en Salesforce: tipea un texto de
prueba reconocible y descarta la edición.

Verifica la incógnita del diseño: que el editor de Descripción aparezca en
el MISMO formulario que abre el lapiz de Otra información.

Uso: python debug_insitu_descripcion.py [lead_id]
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from selenium.common.exceptions import TimeoutException, WebDriverException

from browser_factory import create_driver, detect_browser, release_driver
from comment_reader import OTHER_INFORMATION_LABELS, find_field_text, find_field_value
from comment_writer import EDITOR_PRESENT_ATOMIC_SCRIPT, prepare_other_information
from lead_closure import (
    CLOSURE_HELPERS_SCRIPT,
    DESCRIPTION_FIELD_LABELS,
    execute_in_any_frame,
)
from salesforce_session import wait_for_lightning_ready

ROOT = Path(__file__).parent
DEBUGGER = "127.0.0.1:9222"
PRUEBA = "PRUEBA-DESCRIPCION"

CANCEL_CLICK_ATOMIC_SCRIPT = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
const labels = ['cancelar', 'cancel'];
const cands = elements.filter(el => isVisible(el) && el.matches('button')
    && labels.includes(normalize(el.textContent)));
const target = cands[0] || null;
if (!target) {
    return 'not_found';
}
target.click();
return 'clicked';
"""
)


def load_config() -> dict:
    with (ROOT / "config.json").open(encoding="utf-8") as file:
        return json.load(file)


def editor_present(driver, labels) -> bool:
    """El editor del campo está renderizado en el formulario abierto."""
    return execute_in_any_frame(driver, EDITOR_PRESENT_ATOMIC_SCRIPT, list(labels)) == "found"


def cancel_edit(driver) -> str:
    return execute_in_any_frame(driver, CANCEL_CLICK_ATOMIC_SCRIPT)


def main() -> int:
    lead_id = sys.argv[1] if len(sys.argv) > 1 else ""
    if not lead_id:
        print("Uso: python debug_insitu_descripcion.py <lead_id>  (lead del layout Colombia/México)")
        return 2
    config = load_config()
    timeout = config["timeouts"]["page_load_seconds"]
    browser, executable = detect_browser(config["browser"])
    profile = Path(os.path.expandvars(config["profile_directory"])).expanduser()
    driver = create_driver(browser, executable, profile, DEBUGGER)
    try:
        url = f"{config['salesforce_url'].rstrip('/')}/lightning/r/Lead/{lead_id}/view"
        driver.execute_script(f"window.open('{url}', '_blank');")
        time.sleep(2)
        driver.switch_to.window(driver.window_handles[-1])
        wait_for_lightning_ready(driver, timeout)
        time.sleep(2)

        print("== Lectura previa ==")
        otra_actual = find_field_value(driver, timeout, OTHER_INFORMATION_LABELS)
        desc_actual = find_field_value(driver, timeout, DESCRIPTION_FIELD_LABELS)
        print("  Otra información:", repr(otra_actual[:80]))
        print("  Descripción:     ", repr(desc_actual[:80]))

        print("== Edición dual (tipea PRUEBA en ambos, luego CANCELA) ==")
        try:
            prepare_other_information(
                driver,
                PRUEBA,
                timeout,
                labels=OTHER_INFORMATION_LABELS,
                display_name="Otra información",
                extra=((DESCRIPTION_FIELD_LABELS, PRUEBA, "Descripción"),),
            )
            print("  Otra información: editor OK, texto tipeado y verificado")
            print("  Descripción:      editor OK en el MISMO formulario, texto tipeado")
        except (TimeoutException, ValueError, WebDriverException) as error:
            print(f"  FALLO: {type(error).__name__}: {error}")
            print("  Descripción editor presente:", editor_present(driver, DESCRIPTION_FIELD_LABELS))
        outcome = cancel_edit(driver)
        time.sleep(1.5)
        print(f"  Cancelar: {outcome}")

        print("== Relectura post-cancelar (debe ser idéntica a la previa) ==")
        otra_post = find_field_text(driver, OTHER_INFORMATION_LABELS)
        desc_post = find_field_text(driver, DESCRIPTION_FIELD_LABELS)
        print("  Otra información:", repr(otra_post[:80]))
        print("  Descripción:     ", repr(desc_post[:80]))
        sin_cambios = otra_post == otra_actual and desc_post == desc_actual
        print("RESULTADO:", "OK — nada persistido" if sin_cambios else "REVISAR — el valor cambió tras cancelar")
        return 0 if sin_cambios else 1
    finally:
        release_driver(driver)


if __name__ == "__main__":
    sys.exit(main())
