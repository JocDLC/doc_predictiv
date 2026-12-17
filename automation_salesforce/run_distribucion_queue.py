"""Distribuye un lote de Leads hacia las personas destino indicadas en la cola.

La UI local guarda ``queues/cola_distribucion.json`` con los pares
``lead_id``/``persona`` ya revisados en la vista previa y el servidor lanza
este runner desatendido (sin input de consola). Por cada Lead se abre el
registro y se lee el propietario:

- ya es el destino → ``ya_asignado`` (idempotente, sin tocar);
- es una cola excluida (``SKIP_OWNERS``: frío/exportados) → ``cola_excluida``;
- es la cola de ingreso (``unassigned_owner`` de las bandejas del monitor,
  ej. ``AR_LEAD_QUALIF``) → Pick Up + guardado best-effort del panel
  "Contact Client" y ``reassign_owner``;
- cualquier otro propietario → ``reassign_owner`` directo al destino.

El runner nunca escribe en ``Otra información`` ni en otros campos: solo
cambia el propietario, verificado por relectura. Los resultados quedan en
``cola_distribucion.resultado.json`` junto a la cola.

Con ``modo: "prueba"`` en la cola corre ``simulate_one_lead``: mismo
recorrido de lectura y clasificación, y para los leads que se reasignarían
abre el modal "Cambiar propietario" solo para verificar que el nombre
destino existe en el lookup — siempre lo cancela. Nunca pulsa Pick Up ni
confirma nada: los estados salen con prefijo ``prueba_``.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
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
from closure_store import record_result
from distribucion_loader import load_distribucion_queue
from lead_closure import normalized_key
from lead_monitor import (
    OWNER_VERIFY_TIMEOUT_SECONDS,
    POLL_SECONDS,
    _panel_outcome_saved,
    _reread_owner_after_refresh,
    close_console_tab,
    open_record,
    owner_is_unassigned,
    press_pick_up,
    read_record_owner,
    reassign_owner,
    save_contact_panel_if_present,
    verify_persona_option,
    wait_record_owner,
)
from comment_reader import FIELD_STRUCTURE_SCRIPT, field_result_in_any_frame
from local_audit import capture_failure, create_logger, mask_lead_id
from monitor_store import BANDEJA_CODES, STATE_FILE_NAME, default_unassigned_owner, load_state
from productivity_metrics import (
    metrics_path_for,
    round_elapsed_seconds,
    summarize_cycle_results,
    write_metrics,
)
from run_document_queue import new_run_id, output_override, parse_queue_args, queue_directory_from_config
from salesforce_session import ROOT, is_authenticated, load_config, local_path

# Colas fuera de la distribución: leads ya en frío o exportados a otros canales.
# Colas de frío/export: el lead ya fue gestionado por otro canal — nunca se
# reasigna, solo se lista como ``cola_excluida`` (listas viejas incluidas).
SKIP_OWNERS = (
    "AR_LEAD_COLD",
    "AR_LEAD_EXPORT_GETLEAD",
    "AR_LEAD_LEADIT_EXPORT",
    "MX_LEAD_COLD",
    "MX_LEAD_EXPORT_GETLEAD",
    "CO_LEAD_COLD",
    "CO_LEAD_EXPORT_GETLEAD",
)

STATUS_REASIGNADO = "reasignado"
STATUS_YA_ASIGNADO = "ya_asignado"
STATUS_COLA_EXCLUIDA = "cola_excluida"
STATUS_PICKUP_ERROR = "pickup_error"
STATUS_INACCESIBLE = "lead_inaccesible"
STATUS_ERROR = "error"

# Estados de la simulación (modo prueba): nada se escribe en Salesforce.
STATUS_PRUEBA_YA_ASIGNADO = "prueba_ok:ya_asignado"
STATUS_PRUEBA_COLA_EXCLUIDA = "prueba_ok:cola_excluida"
STATUS_PRUEBA_REASIGNAR = "prueba_ok:reasignar"
STATUS_PRUEBA_PICKUP_Y_REASIGNAR = "prueba_ok:pickup_y_reasignar"
STATUS_PRUEBA_NOMBRE_NO_ENCONTRADO = "prueba_nombre_no_encontrado"
STATUS_PRUEBA_INACCESIBLE = "prueba_inaccesible"
STATUS_PRUEBA_ERROR = "prueba_error"

# Etiquetas que puede tener el campo Propietario en otros layouts: la sonda
# diagnóstica las busca para distinguir "sin permiso" de "otra etiqueta".
OWNER_FIELD_PROBE_LABELS = (
    "propietario del candidato",
    "propietario del lead",
    "propietario",
    "lead owner",
    "owner",
    "responsable",
)


def owner_page_diagnostic(driver) -> str:
    """Evidencia de la página cuando el campo Propietario no se leyó:
    título, cola de la URL y si existe alguna etiqueta de propietario.
    Distingue un registro sin acceso de un campo con otra etiqueta o un
    render que llegó tarde — el dato que 'propietario_ilegible' solo no da."""
    parts = []
    try:
        title = (driver.title or "").strip()
        url = (driver.current_url or "").strip()
    except (AttributeError, WebDriverException):
        title = url = ""
    if title:
        parts.append(f"titulo:{title[:60]!r}")
    if url:
        parts.append(f"url:{url[-60:]}")
    try:
        structure = field_result_in_any_frame(driver, FIELD_STRUCTURE_SCRIPT, OWNER_FIELD_PROBE_LABELS)
        parts.append(f"etiqueta_owner:{'si' if structure.get('label_found') else 'no'}")
    except WebDriverException:
        parts.append("etiqueta_owner:error")
    return " | ".join(parts)


def _read_record_owner(driver, timeout_seconds: float, screenshot_directory: Path, logger, lead_id: str) -> str:
    """Lee el propietario con rescate: si la primera lectura llega vacía
    (el campo a veces renderiza tarde) refresh + relectura antes de
    rendirse —el mismo rescate que el post-pickup—. Sin lectura deja
    screenshot y log: el diagnóstico textual lo arma el llamador."""
    owner = wait_record_owner(driver)
    if not owner:
        owner = _reread_owner_after_refresh(driver, timeout_seconds)
    if not owner:
        capture_failure(driver, screenshot_directory, "distribucion")
        logger.error("Lead sin propietario legible: lead=%s", mask_lead_id(lead_id))
    return owner


def _same_person(first: str, second: str) -> bool:
    """Match por nombre normalizado en ambos sentidos (como ``_encargada_para_lead``)."""
    a = normalized_key(first or "")
    b = normalized_key(second or "")
    return bool(a and b) and (a in b or b in a)


def _owner_in(owner: str, candidates) -> bool:
    return any(owner_is_unassigned(owner, candidate) for candidate in candidates)


def _wait_owner_out_of_queue(driver, queue_owners, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        owner = read_record_owner(driver)
        if owner and not _owner_in(owner, queue_owners):
            return True
        time.sleep(POLL_SECONDS)
    return False


def _ingreso_owners(config: dict) -> list[str]:
    """Colas de ingreso = ``unassigned_owner`` de las bandejas del monitor;
    sin estado todavía, los defaults por código de bandeja."""
    state_path = ROOT / config.get("ui_output_directory", "ui_output") / STATE_FILE_NAME
    try:
        state = load_state(state_path)
    except (OSError, ValueError):
        state = {}
    owners = [b["unassigned_owner"] for b in state.get("bandejas") or [] if b.get("unassigned_owner")]
    return owners or [default_unassigned_owner(code) for code in BANDEJA_CODES]


def _result_entry(
    lead_id: str,
    persona: str,
    status: str,
    run_id: str,
    started_at: float,
    propietario: str = "",
    detail: str = "",
    modo: str = "",
    nombre: str = "",
) -> dict:
    entry = {
        "lead_id": lead_id,
        "persona": persona,
        "status": status,
        "run_id": run_id,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_seconds": round_elapsed_seconds(time.monotonic() - started_at),
    }
    if nombre:
        entry["nombre"] = nombre
    if modo:
        entry["modo"] = modo
    if propietario:
        entry["propietario_observado"] = propietario
    if detail:
        entry["detalle"] = detail
    return entry


def distribute_one_lead(
    driver,
    lead: dict[str, str],
    config: dict,
    ingreso_owners: list[str],
    results_path: Path,
    screenshot_directory: Path,
    logger,
    run_id: str,
) -> dict:
    """Resuelve el propietario de un lead y lo deja en la persona destino."""
    lead_id = lead["lead_id"]
    persona = lead["persona"]
    nombre = str(lead.get("nombre") or "")
    timeout_seconds = config["timeouts"]["page_load_seconds"]
    started_at = time.monotonic()

    def record(status: str, propietario: str = "", detail: str = "") -> dict:
        entry = _result_entry(
            lead_id, persona, status, run_id, started_at, propietario, detail, modo="real", nombre=nombre
        )
        record_result(results_path, entry)
        return entry

    try:
        open_record(driver, config, lead_id, timeout_seconds)
    except (TimeoutException, WebDriverException) as error:
        capture_failure(driver, screenshot_directory, "distribucion")
        logger.error("Lead inaccesible: lead=%s motivo=%s", mask_lead_id(lead_id), type(error).__name__)
        return record(STATUS_INACCESIBLE, detail=type(error).__name__)

    try:
        owner = _read_record_owner(driver, timeout_seconds, screenshot_directory, logger, lead_id)
        if not owner:
            return record(STATUS_INACCESIBLE, detail=f"propietario_ilegible | {owner_page_diagnostic(driver)}")
        if _same_person(owner, persona):
            return record(STATUS_YA_ASIGNADO, propietario=owner)
        if _owner_in(owner, SKIP_OWNERS):
            return record(STATUS_COLA_EXCLUIDA, propietario=owner)
        panel_detail = ""
        if _owner_in(owner, ingreso_owners):
            if press_pick_up(driver) != "clicked":
                return record(STATUS_PICKUP_ERROR, propietario=owner, detail="sin_boton_pickup")
            if not _wait_owner_out_of_queue(driver, ingreso_owners, OWNER_VERIFY_TIMEOUT_SECONDS):
                owner = _reread_owner_after_refresh(driver, timeout_seconds)
                if not owner or _owner_in(owner, ingreso_owners):
                    return record(STATUS_PICKUP_ERROR, propietario=owner, detail="propietario_no_cambio")
            # El panel "Contact Client" post-pickup se guarda best-effort sin
            # escribir marcas: la distribución no documenta comentarios. Ventana
            # corta + sin recarga: el lote no frena ~40 s por lead sin panel —
            # los pendientes se reintentan en el barrido diferido del final de
            # la corrida con la espera completa. Si no quedó guardado (render
            # tardío, pestaña no cubierta, error) queda señalado en detalle
            # para revisión manual — antes salía "reasignado" con el Save sin
            # apretar y nadie se enteraba.
            panel_outcome = save_contact_panel_if_present(
                driver, timeout_seconds, wait_seconds=6, reload_when_missing=False
            )
            if not _panel_outcome_saved(panel_outcome):
                panel_detail = f"panel:{panel_outcome} — revisar Save manual"
        outcome = reassign_owner(driver, persona, timeout_seconds)
        return record(outcome, propietario=owner, detail=panel_detail)
    finally:
        # La ficha se abrió en una workspace tab nueva de la consola: se
        # cierra siempre para no acumular tabs donde el panel CTI puede
        # montarse en segundo plano. Si open_record falló no llega acá —
        # la tab activa podría ser otra cosa y no se toca.
        close_console_tab(driver)


def _format_lookup_diag(diagnostics: dict) -> str:
    """Resumen de lo que el lookup mostraba cuando el nombre no apareció."""
    if not diagnostics:
        return ""
    if diagnostics.get("dialog_cerrado"):
        return "el diálogo se cerró antes de leer el desplegable"
    opciones = " / ".join(str(o) for o in diagnostics.get("options") or []) or "ninguna"
    return f"input: {diagnostics.get('inputValue')!r} · opciones vistas: {opciones}"


def _consumir_apertura(config: dict, lead_id: str, status: str, modo: str, run_id: str) -> None:
    """Marca el lead de apertura como consumido cuando la corrida REAL lo
    confirma ``reasignado``/``ya_asignado``: no se vuelve a ofrecer en
    Distribuir. Bookkeeping best-effort — nunca corta la corrida."""
    if modo == "prueba" or status not in (STATUS_REASIGNADO, STATUS_YA_ASIGNADO):
        return
    try:
        import apertura_store

        apertura_store.marcar_consumidos(
            ROOT / config.get("ui_output_directory", "ui_output") / "apertura",
            [lead_id],
            run_id,
        )
    except Exception:  # noqa: BLE001 — la marca es contable, no de negocio
        pass


def simulate_one_lead(
    driver,
    lead: dict[str, str],
    config: dict,
    ingreso_owners: list[str],
    results_path: Path,
    screenshot_directory: Path,
    logger,
    run_id: str,
) -> dict:
    """Simula la distribución de un lead sin escribir nada en Salesforce.

    Mismo recorrido que ``distribute_one_lead``: abre el registro, lee el
    propietario y clasifica la acción que haría la corrida real. Para los
    leads que se reasignarían verifica además que el nombre destino existe
    en el lookup del modal "Cambiar propietario" —que siempre se cancela—.
    NUNCA pulsa Pick Up ni confirma el modal: los estados llevan prefijo
    ``prueba_`` para distinguirlos de una corrida real.
    """
    lead_id = lead["lead_id"]
    persona = lead["persona"]
    nombre = str(lead.get("nombre") or "")
    timeout_seconds = config["timeouts"]["page_load_seconds"]
    started_at = time.monotonic()

    def record(status: str, propietario: str = "", detail: str = "") -> dict:
        entry = _result_entry(
            lead_id, persona, status, run_id, started_at, propietario, detail, modo="prueba", nombre=nombre
        )
        record_result(results_path, entry)
        return entry

    try:
        open_record(driver, config, lead_id, timeout_seconds)
    except (TimeoutException, WebDriverException) as error:
        capture_failure(driver, screenshot_directory, "distribucion")
        logger.error("Lead inaccesible: lead=%s motivo=%s", mask_lead_id(lead_id), type(error).__name__)
        return record(STATUS_PRUEBA_INACCESIBLE, detail=type(error).__name__)

    try:
        owner = _read_record_owner(driver, timeout_seconds, screenshot_directory, logger, lead_id)
        if not owner:
            return record(STATUS_PRUEBA_INACCESIBLE, detail=f"propietario_ilegible | {owner_page_diagnostic(driver)}")
        if _same_person(owner, persona):
            return record(STATUS_PRUEBA_YA_ASIGNADO, propietario=owner)
        if _owner_in(owner, SKIP_OWNERS):
            return record(STATUS_PRUEBA_COLA_EXCLUIDA, propietario=owner)

        # Tanto la cola de ingreso como otro propietario reasignarían: la
        # simulación solo verifica que el nombre destino existe en el lookup.
        # ``diagnostics`` vuelca qué mostraba el desplegable si la opción no
        # aparece — el dato que explica un "nombre no encontrado".
        diagnostics: dict = {}
        outcome = verify_persona_option(driver, persona, timeout_seconds, diagnostics)
        if outcome == "reasignacion_error:opcion":
            detail = _format_lookup_diag(diagnostics)
            return record(STATUS_PRUEBA_NOMBRE_NO_ENCONTRADO, propietario=owner, detail=detail)
        if outcome != "opcion_ok":
            paso = outcome.split(":", 1)[-1]
            return record(f"{STATUS_PRUEBA_ERROR}:{paso}", propietario=owner)
        if _owner_in(owner, ingreso_owners):
            return record(STATUS_PRUEBA_PICKUP_Y_REASIGNAR, propietario=owner)
        return record(STATUS_PRUEBA_REASIGNAR, propietario=owner)
    finally:
        close_console_tab(driver)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    queue_path, _auto_mode, options = parse_queue_args(argv)
    if not queue_path:
        print("Uso: python run_distribucion_queue.py [--auto] [--run-id <id>] queues/<distribucion>.json")
        return 2

    config = load_config()
    queue_directory = queue_directory_from_config(config)
    try:
        queue_file = load_distribucion_queue(queue_path, queue_directory)
        leads = queue_file["leads"]
        modo = queue_file["modo"]
        results_path = output_override(options.get("results", ""), queue_directory, "resultados")
    except ValueError as error:
        print(f"Cola de distribución inválida: {error}")
        return 2

    results_path = results_path or Path(queue_path).expanduser().resolve().with_suffix(".resultado.json")
    # Junto al resultado: mismo patrón que las métricas de documentar/cierre.
    metrics_path = metrics_path_for(results_path)
    run_id = options.get("run_id") or queue_file["run_id"] or new_run_id()
    ingreso_owners = _ingreso_owners(config)
    stats: dict[str, int] = {}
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

    cycle_started = time.monotonic()
    batch_results: list[dict] = []
    process_lead = simulate_one_lead if modo == "prueba" else distribute_one_lead
    etiqueta = "Simulación" if modo == "prueba" else "Distribución"
    try:
        # Runner desatendido: sin sesión aborta con mensaje claro.
        driver.get(config["salesforce_url"])
        if not is_authenticated(driver):
            print(
                "No hay sesión activa de Salesforce en el navegador del bot. "
                "Iniciá sesión (con 2FA) en la pestaña de Salesforce y volvé a intentar."
            )
            return 1
        # La corrida arranca de verdad: recién acá se limpia el resultado
        # activo — si el navegador no conectó o no hay sesión, la lista
        # anterior sigue visible en la UI en vez de quedar vacía.
        results_path.unlink(missing_ok=True)
        # Testigo del navegador: un lead siempre corre con el turno tomado
        # y la sesión se recrea si el epoch cambió (reinicio coordinado).
        # Si el testigo no abre, se trabaja en solitario (nunca bloquea).
        try:
            testigo = open_lease(config)
        except Exception:  # noqa: BLE001 — degradación segura del testigo
            testigo = None
        titular = f"distribucion-{os.getpid()}"
        epoch_visto = testigo.epoch() if testigo is not None else 0
        # Presupuesto de sesiones de repuesto: un navegador que muere más de
        # N veces en la misma corrida está roto de verdad y conviene cortar
        # los reintentos (cada attach al puerto trabado cuesta hasta 15 s).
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

        def failure_entry(reason):
            capture_failure(driver, screenshot_directory, "distribucion")
            logger.error(
                "Distribución fallida: lead=%s motivo=%s",
                mask_lead_id(lead["lead_id"]),
                type(reason).__name__,
            )
            entry = _result_entry(
                lead["lead_id"],
                lead["persona"],
                f"{STATUS_PRUEBA_ERROR}:excepcion" if modo == "prueba" else STATUS_ERROR,
                run_id,
                started_at,
                detail=type(reason).__name__,
                modo=modo,
                nombre=str(lead.get("nombre") or ""),
            )
            record_result(results_path, entry)
            return entry

        for index, lead in enumerate(leads, start=1):
            print(f"\n=== {etiqueta} {index}/{len(leads)} ===")
            started_at = time.monotonic()
            cortar_latido = acquire_forever(testigo, titular, "bot")
            try:
                if testigo is not None and testigo.epoch() != epoch_visto:
                    # El navegador se reinició desde el último lead: la sesión
                    # vieja apunta a un proceso muerto y hay que recrearla.
                    epoch_visto = testigo.epoch()
                    driver = revive_driver()
                entry = process_lead(
                    driver,
                    lead,
                    config,
                    ingreso_owners,
                    results_path,
                    screenshot_directory,
                    logger,
                    run_id,
                )
            except (ValueError, TimeoutException, WebDriverException, HTTPError) as error:
                if is_window_lost(error):
                    # La pestaña se cerró pero la sesión sigue viva: se repone
                    # una ventana sin consumir presupuesto y se reintenta una vez.
                    try:
                        driver.switch_to.new_window("tab")
                        entry = process_lead(
                            driver,
                            lead,
                            config,
                            ingreso_owners,
                            results_path,
                            screenshot_directory,
                            logger,
                            run_id,
                        )
                    except (ValueError, TimeoutException, WebDriverException, HTTPError) as retry_error:
                        entry = failure_entry(retry_error)
                elif is_driver_wedge(error) and revive_budget > 0:
                    # Sesión muerta: antes el wedge cascada marcaba 'error' a
                    # todo el resto del lote. Se descarta la sesión, se
                    # adjunta una nueva y se reintenta el lead una sola vez.
                    revive_budget -= 1
                    logger.error(
                        "Sesión WebDriver trabada; reattach y reintento: lead=%s",
                        mask_lead_id(lead["lead_id"]),
                    )
                    try:
                        driver = revive_driver()
                    except Exception as fatal:  # noqa: BLE001 — el reattach falló: driver quedó liberado
                        # Sin sesión nueva todo lead posterior wedgea igual:
                        # se corta la corrida y los leads restantes quedan
                        # pendientes para el próximo ciclo (no 'error').
                        logger.error("Reattach fallido; se corta la corrida: %s", fatal)
                        entry = failure_entry(error)
                        _consumir_apertura(config, lead["lead_id"], entry["status"], modo, run_id)
                        stats[entry["status"]] = stats.get(entry["status"], 0) + 1
                        batch_results.append(entry)
                        print(f"Resultado: {entry['status']}")
                        run_aborted = True
                        break
                    try:
                        entry = process_lead(
                            driver,
                            lead,
                            config,
                            ingreso_owners,
                            results_path,
                            screenshot_directory,
                            logger,
                            run_id,
                        )
                    except (ValueError, TimeoutException, WebDriverException, HTTPError) as retry_error:
                        entry = failure_entry(retry_error)
                else:
                    entry = failure_entry(error)
            finally:
                # El turno se cede siempre: el monitor u otro bot lo toma
                # apenas termina este lead (nunca se libera a mitad).
                if cortar_latido is not None:
                    cortar_latido()
                if testigo is not None:
                    testigo.release(titular)
            _consumir_apertura(config, lead["lead_id"], entry["status"], modo, run_id)
            stats[entry["status"]] = stats.get(entry["status"], 0) + 1
            batch_results.append(entry)
            print(f"Resultado: {entry['status']}")
        # Barrido diferido del panel: los leads cuyo "Contact Client" no
        # renderizó en la ventana corta del lote reciben una segunda pasada
        # con la espera completa al final. Así el lote no frena ~40 s por
        # lead sin panel y el Save tardío del adaptador CTI igual se aprieta.
        if modo != "prueba" and not run_aborted:
            timeout_seconds = config["timeouts"]["page_load_seconds"]
            pendientes = [
                r for r in batch_results if str(r.get("detalle") or "").startswith("panel:")
            ]
            if pendientes:
                print(f"\n=== Panel diferido: {len(pendientes)} pendiente(s) ===")
            for r in pendientes:
                try:
                    open_record(driver, config, r["lead_id"], timeout_seconds)
                    try:
                        outcome = save_contact_panel_if_present(driver, timeout_seconds)
                    finally:
                        close_console_tab(driver)
                except (TimeoutException, WebDriverException, ValueError):
                    continue
                if _panel_outcome_saved(outcome):
                    actualizado = dict(r)
                    actualizado.pop("detalle", None)
                    actualizado["panel_resuelto"] = outcome
                    record_result(results_path, actualizado)
    finally:
        release_driver(driver)
        # Persiste lo acumulado aunque la corrida se corte a mitad: el tiempo
        # total del ciclo queda disponible para la UI y la consola.
        if batch_results:
            write_metrics(
                metrics_path,
                summarize_cycle_results(batch_results, time.monotonic() - cycle_started),
            )

    cycle_elapsed = round_elapsed_seconds(time.monotonic() - cycle_started)
    print(f"\nResumen de {etiqueta.lower()}:")
    for status, count in sorted(stats.items()):
        print(f"  {status}: {count}")
    print(f"Tiempo total: {cycle_elapsed}s")
    print(f"Resultados: {results_path}")
    if batch_results:
        print(f"Métricas: {metrics_path}")
    return 1 if run_aborted else 0


if __name__ == "__main__":
    sys.exit(main())
