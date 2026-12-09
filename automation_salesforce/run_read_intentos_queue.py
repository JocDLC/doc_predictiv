"""Lee el campo de intentos de un lote de Leads en Salesforce (solo lectura).

Por cada Lead de la cola abre el registro, localiza el campo de intentos del
país (``Otra información`` en Argentina, ``Comentario`` en Colombia/México),
cuenta las líneas ``N INT`` y graba el resultado en
``queues/cola_lectura_activa.resultado.json``. Nunca escribe en Salesforce:
la única salida son los resultados locales.

Si la sesión de Salesforce no está activa el runner aborta sin esperar input
de consola (el servidor lo lanza desatendido).
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from selenium.common.exceptions import TimeoutException, WebDriverException
from urllib3.exceptions import HTTPError

from browser_lease import acquire_forever, open_lease
from browser_factory import (
    create_driver,
    detect_browser,
    is_driver_wedge,
    is_window_lost,
    release_driver,
    revive_driver_or_none,
)
from comment_reader import build_record_url, field_result_if_found, find_field_text
from country_fields import field_display, field_key, field_labels, normalize_country
from lectura_store import (
    STATUS_ERROR,
    STATUS_LEIDO,
    STATUS_SIN_CAMPO,
    count_attempts,
    last_attempt_line,
    lectura_result_entry,
    load_lectura_queue_file,
    record_result,
    results_path_for,
)
from local_audit import capture_failure, create_logger, mask_lead_id
from productivity_metrics import (
    metrics_path_for,
    round_elapsed_seconds,
    summarize_results,
    write_metrics,
)
from run_document_queue import new_run_id, output_override, parse_queue_args, queue_directory_from_config
from salesforce_session import (
    ROOT,
    is_authenticated,
    load_config,
    local_path,
    wait_for_lightning_ready,
)

OPTION_KEYS = ("--run-id", "--results", "--metrics")


def wait_field_ready(driver, labels: tuple[str, ...], timeout_seconds: int, poll_seconds: float = 0.6) -> bool:
    """Espera a que el campo del país exista en el registro tras la navegación.

    ``wait_for_lightning_ready`` solo garantiza el shell de Lightning; en la
    consola el registro llega después como pestaña y una lectura inmediata
    devolvía "campo ausente" en falso. Devuelve True si el campo existe (aun
    vacío) y False si no apareció dentro del plazo.
    """
    deadline = time.monotonic() + timeout_seconds
    max_polls = max(2, int(timeout_seconds))
    polls = 0
    while polls < max_polls and time.monotonic() < deadline:
        if field_result_if_found(driver, labels):
            return True
        polls += 1
        time.sleep(poll_seconds)
    return bool(field_result_if_found(driver, labels))


def fail_lead(
    driver,
    screenshot_directory,
    logger,
    results_path,
    lead_id: str,
    run_id: str,
    reason,
    elapsed_seconds: float | None = None,
    stage_seconds: dict[str, float] | None = None,
    status: str = STATUS_ERROR,
    country: str = "",
    field: str = "",
) -> dict:
    """Registra un fallo de lectura sin exponer datos ni detener el resto."""
    screenshot = capture_failure(driver, screenshot_directory, "read_intentos_error")
    reason_text = f"{type(reason).__name__}: {reason}" if isinstance(reason, Exception) else str(reason)
    logger.error(
        "Lectura no completada: lead=%s captura=%s motivo=%s",
        mask_lead_id(lead_id),
        screenshot.name,
        reason_text,
    )
    extra = {"motivo": reason_text[:300]}
    if country:
        extra["country"] = country
    if field:
        extra["field"] = field
    entry = lectura_result_entry(
        lead_id,
        status,
        run_id,
        elapsed_seconds,
        stage_seconds,
        extra=extra,
    )
    record_result(results_path, entry)
    return entry


def read_one_lead(
    driver,
    lead: dict[str, str],
    config: dict,
    results_path: Path,
    screenshot_directory: Path,
    logger,
    run_id: str,
    country: str,
) -> dict:
    """Lee el campo de intentos de un Lead y devuelve su entrada de resultado."""
    lead_id = lead["lead_id"]
    country = normalize_country(country)
    attempts_labels = field_labels(country, "attempts")
    attempts_field = field_key(country, "attempts")
    attempts_display = field_display(country, "attempts")
    timeout_seconds = config["timeouts"]["page_load_seconds"]
    record_url = build_record_url(
        config["salesforce_url"],
        lead_id,
        config.get("record_object_api_name", "Lead"),
    )
    stage_seconds: dict[str, float] = {}
    lead_started_at = time.monotonic()

    def fail(reason, status=STATUS_ERROR):
        return fail_lead(
            driver,
            screenshot_directory,
            logger,
            results_path,
            lead_id,
            run_id,
            reason,
            elapsed_seconds=time.monotonic() - lead_started_at,
            stage_seconds=stage_seconds,
            status=status,
            country=country,
            field=attempts_field,
        )

    stage_started_at = time.monotonic()
    driver.get(record_url)
    wait_for_lightning_ready(driver, timeout_seconds)
    stage_seconds["navigation"] = time.monotonic() - stage_started_at

    stage_started_at = time.monotonic()
    if not wait_field_ready(driver, attempts_labels, timeout_seconds):
        stage_seconds["field_read"] = time.monotonic() - stage_started_at
        return fail(
            ValueError(f"No se encontró el campo {attempts_display} en el registro."),
            status=STATUS_SIN_CAMPO,
        )
    field_text = find_field_text(driver, attempts_labels)
    stage_seconds["field_read"] = time.monotonic() - stage_started_at

    entry = lectura_result_entry(
        lead_id,
        STATUS_LEIDO,
        run_id,
        time.monotonic() - lead_started_at,
        stage_seconds,
        extra={
            "country": country,
            "field": attempts_field,
            "n_intentos": count_attempts(field_text),
            "ultimo_intento": last_attempt_line(field_text),
            "field_value": field_text,
        },
    )
    record_result(results_path, entry)
    logger.info(
        "Lectura completada: lead=%s intentos=%s",
        mask_lead_id(lead_id),
        entry["n_intentos"],
    )
    return entry


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    queue_path, auto_mode, options = parse_queue_args(argv)
    if not queue_path:
        print("Uso: python run_read_intentos_queue.py [--auto] [--run-id <id>] queues/<lectura>.json")
        return 2

    config = load_config()
    queue_directory = queue_directory_from_config(config)
    try:
        queue_file = load_lectura_queue_file(queue_path, queue_directory)
        leads = queue_file["leads"]
        results_path = output_override(options.get("results", ""), queue_directory, "resultados")
        metrics_path = output_override(options.get("metrics", ""), queue_directory, "métricas")
    except ValueError as error:
        print(f"Cola de lectura inválida: {error}")
        return 2

    results_path = results_path or results_path_for(queue_path)
    metrics_path = metrics_path or metrics_path_for(results_path)
    run_id = options.get("run_id") or queue_file["run_id"] or new_run_id()
    # El modo de país quedó congelado en la cola: el campo a leer se deriva
    # de él y no puede cambiar a mitad de la ejecución.
    country = normalize_country(queue_file["country"])
    stats: dict[str, int] = {}
    batch_results: list[dict] = []
    logger = create_logger(ROOT / config["log_directory"])
    screenshot_directory = ROOT / config["screenshot_directory"]
    browser, executable = detect_browser(config["browser"])
    profile_directory = local_path(config["profile_directory"])
    driver = create_driver(
        browser,
        executable,
        profile_directory,
        config.get("debugger_address", "127.0.0.1:9222"),
    )

    try:
        # El runner es desatendido: sin sesión activa aborta con mensaje claro
        # en vez de quedar colgado esperando un input de consola imposible.
        driver.get(config["salesforce_url"])
        if not is_authenticated(driver):
            print(
                "No hay sesión activa de Salesforce en el navegador del bot. "
                "Iniciá sesión (con 2FA) en la pestaña de Salesforce y volvé a intentar."
            )
            return 1
        batch_started_at = time.monotonic()
        # Testigo del navegador: un lead por turno; si el epoch cambió la
        # sesión se recrea antes del próximo lead (ver distribución).
        try:
            testigo = open_lease(config)
        except Exception:  # noqa: BLE001 — la coordinación nunca corta el trabajo
            testigo = None
        titular = f"lectura-{os.getpid()}"
        epoch_visto = testigo.epoch() if testigo is not None else 0
        # Presupuesto de sesiones de repuesto (ver distribución).
        revive_budget = 3
        run_aborted = False

        def revive_driver():
            nuevo = revive_driver_or_none(
                driver,
                release=release_driver,
                create=lambda: create_driver(
                    browser,
                    executable,
                    profile_directory,
                    config.get("debugger_address", "127.0.0.1:9222"),
                ),
            )
            if nuevo is None:
                raise RuntimeError("no se pudo reattachar la sesión WebDriver")
            return nuevo

        for index, lead in enumerate(leads, start=1):
            print(f"\n=== Lectura {index}/{len(leads)} ===")
            cortar_latido = acquire_forever(testigo, titular, "bot")
            try:
                if testigo is not None and testigo.epoch() != epoch_visto:
                    epoch_visto = testigo.epoch()
                    driver = revive_driver()
                entry = read_one_lead(
                    driver,
                    lead,
                    config,
                    results_path,
                    screenshot_directory,
                    logger,
                    run_id,
                    country,
                )
            except (ValueError, TimeoutException, WebDriverException, HTTPError) as error:
                if is_window_lost(error):
                    # Pestaña cerrada con sesión viva: se repone una ventana
                    # sin consumir presupuesto y se reintenta el lead.
                    try:
                        driver.switch_to.new_window("tab")
                        entry = read_one_lead(
                            driver,
                            lead,
                            config,
                            results_path,
                            screenshot_directory,
                            logger,
                            run_id,
                            country,
                        )
                    except (ValueError, TimeoutException, WebDriverException, HTTPError) as retry_error:
                        entry = fail_lead(
                            driver,
                            screenshot_directory,
                            logger,
                            results_path,
                            lead["lead_id"],
                            run_id,
                            retry_error,
                            country=country,
                        )
                elif is_driver_wedge(error) and revive_budget > 0:
                    # Sesión muerta: reattach y un solo reintento del lead.
                    revive_budget -= 1
                    logger.error(
                        "Sesión WebDriver trabada; reattach y reintento: lead=%s",
                        mask_lead_id(lead["lead_id"]),
                    )
                    try:
                        driver = revive_driver()
                    except Exception as fatal:  # noqa: BLE001 — reattach falló: driver quedó liberado
                        # Sin sesión nueva todo lead posterior wedgea igual:
                        # se corta la corrida y el resto queda pendiente.
                        logger.error("Reattach fallido; se corta la corrida: %s", fatal)
                        entry = fail_lead(
                            None,
                            screenshot_directory,
                            logger,
                            results_path,
                            lead["lead_id"],
                            run_id,
                            error,
                            country=country,
                        )
                        stats[entry["status"]] = stats.get(entry["status"], 0) + 1
                        batch_results.append(entry)
                        print(f"Resultado: {entry['status']}")
                        run_aborted = True
                        break
                    try:
                        entry = read_one_lead(
                            driver,
                            lead,
                            config,
                            results_path,
                            screenshot_directory,
                            logger,
                            run_id,
                            country,
                        )
                    except (ValueError, TimeoutException, WebDriverException, HTTPError) as error:
                        entry = fail_lead(
                            driver,
                            screenshot_directory,
                            logger,
                            results_path,
                            lead["lead_id"],
                            run_id,
                            error,
                            country=country,
                        )
                else:
                    entry = fail_lead(
                        driver,
                        screenshot_directory,
                        logger,
                        results_path,
                        lead["lead_id"],
                        run_id,
                        error,
                        country=country,
                    )
            finally:
                # Turno cedido siempre al terminar el lead (nunca a mitad).
                if cortar_latido is not None:
                    cortar_latido()
                if testigo is not None:
                    testigo.release(titular)
            stats[entry["status"]] = stats.get(entry["status"], 0) + 1
            batch_results.append(entry)
            print(f"Resultado: {entry['status']}")
    finally:
        release_driver(driver)

    cycle_elapsed = round_elapsed_seconds(time.monotonic() - batch_started_at)
    if auto_mode:
        write_metrics(metrics_path, summarize_results(batch_results, cycle_elapsed))
    print("\nResumen de lectura:")
    for status, count in sorted(stats.items()):
        print(f"  {status}: {count}")
    print(f"Tiempo total: {cycle_elapsed}s")
    print(f"Resultados: {results_path}")
    return 1 if run_aborted else 0


if __name__ == "__main__":
    raise SystemExit(main())
