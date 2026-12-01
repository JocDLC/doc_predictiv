from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path


def mask_lead_id(lead_id: str) -> str:
    value = str(lead_id or "")
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def create_logger(log_directory: Path) -> logging.Logger:
    log_directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("salesforce_read_only")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    filename = log_directory / f"read_only_{datetime.now():%Y%m%d}.log"
    handler = logging.FileHandler(filename, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def capture_failure(driver, screenshot_directory: Path, name: str) -> Path:
    """Captura la pantalla del error; si la ventana murió, deja una nota.

    Una pestaña cerrada/crasheada (Edge: 'target window already closed')
    hacía que el propio registro del error abortara toda la tanda. La captura
    es mejor-esfuerzo: sin ventana se escribe un .txt con el tipo de excepción
    y la cola sigue procesando.
    """
    screenshot_directory.mkdir(parents=True, exist_ok=True)
    target = screenshot_directory / f"{datetime.now():%Y%m%d_%H%M%S}_{name}.png"
    try:
        driver.save_screenshot(str(target))
    except Exception as error:  # noqa: BLE001 — la captura nunca frena la cola
        target = target.with_suffix(".sin_captura.txt")
        target.write_text(f"captura no disponible: {type(error).__name__}\n", encoding="utf-8")
    return target
