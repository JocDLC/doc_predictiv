"""Remediación one-off: documenta envíos de WhatsApp que YA salieron pero no
quedaron escritos en la ficha.

Caso 2026-12-05: el run ``lab_bd_enviar_whatsapp_05_12_2026`` se despachó
segundos después del reinicio automático del navegador; el Save de "Otra
información" no persistió en 5 leads (``error_verificacion``/``bloqueado``)
y 1 quedó ``no_confirmado``. El operador confirmó que los WhatsApp sí
salieron: este script escribe la MISMA línea de intento que el diario
reservó (mismo N y misma hora — nunca recalcula el timestamp), verifica la
persistencia como ``send_for_lead`` y marca el diario/reserva como
``confirmado`` para que ningún run futuro reenvíe.

Uso::

    python document_wa_sent.py --dry-run            # solo lee y muestra
    python document_wa_sent.py                      # escribe y verifica
    python document_wa_sent.py --campaign <id>      # otra campaña
"""

import argparse
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

from comment_reader import OTHER_INFORMATION_LABELS, next_attempt_number
from comment_writer import compose_other_information
from laboratory_browser import normalize_persisted_text
from laboratory_store import (
    SEND_CONFIRMADO,
    STAGE_TERMINAL,
    LaboratoryStore,
    operation_id,
    store_path_for,
)
from run_laboratory_queue import FIELD_RENDER_WAIT_SECONDS, make_browser
from salesforce_session import load_config

ROOT = Path(__file__).parent
DEFAULT_CAMPAIGN = "lab_bd_enviar_whatsapp_05_12_2026"


def pending_doc_operations(store: LaboratoryStore, campaign_id: str) -> list[dict]:
    """Leads con envío confirmado por el operador cuya línea no persistió."""
    with closing(store._connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM operations WHERE campaign_id = ?"
            " AND send_status = 'bloqueado' AND attempt_line IS NOT NULL AND attempt_line != ''"
            " ORDER BY updated_at",
            (campaign_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def ambiguous_operations(store: LaboratoryStore, campaign_id: str) -> list[dict]:
    """Leads documentados cuyo envío quedó ambiguo: pasan a confirmado."""
    with closing(store._connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM operations WHERE campaign_id = ? AND send_status IN ('no_confirmado', 'indeterminado')"
            " ORDER BY updated_at",
            (campaign_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def mark_confirmed(store: LaboratoryStore, campaign_id: str, lead_id: str, review_reason: str) -> None:
    """Refleja en el diario un envío ya ocurrido: operación terminal
    confirmada + reserva ``confirmado`` (INSERT OR IGNORE — los bloqueados
    nunca llegaron a reservar clic)."""
    store.advance(
        campaign_id,
        lead_id,
        STAGE_TERMINAL,
        doc_status="confirmada",
        send_status=SEND_CONFIRMADO,
        review_reason=review_reason,
    )
    with closing(store._connect()) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO send_reservations"
            " (org_source, lead_id, channel, state, campaign_id, operation_id, reserved_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                store.org_source,
                lead_id,
                store.channel,
                SEND_CONFIRMADO,
                campaign_id,
                operation_id(campaign_id, lead_id),
                time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
            ),
        )
        conn.execute(
            "UPDATE send_reservations SET state = ? WHERE org_source = ? AND lead_id = ? AND channel = ?",
            (SEND_CONFIRMADO, store.org_source, lead_id, store.channel),
        )
        conn.commit()


def document_pending(browser, op: dict, campaign_id: str, save_verify_seconds: int, dry_run: bool) -> str:
    """Escribe la línea reservada en "Otra información" y verifica — el mismo
    flujo de documentación de ``send_for_lead``, sin reserva ni clic."""
    lead_id = op["lead_id"]
    attempt_line = str(op["attempt_line"])
    body = attempt_line.split(" INT ", 1)[1] if " INT " in attempt_line else attempt_line
    browser.open_record(lead_id)
    if not browser.is_authenticated():
        return "bloqueado:sesion"
    if browser.current_record_id() != lead_id:
        return "bloqueado:id_invalido"
    existing = browser.wait_field_text(OTHER_INFORMATION_LABELS, FIELD_RENDER_WAIT_SECONDS)
    if existing is None:
        return "bloqueado:campo_ilegible"
    if normalize_persisted_text(body) in normalize_persisted_text(existing):
        return "ya_documentado"
    next_int = next_attempt_number(existing)
    prepared = compose_other_information(existing, next_int, body)
    if dry_run:
        return f"dry_run: escribiría '{next_int} INT {body}'"
    browser.write_and_save_field(OTHER_INFORMATION_LABELS, "Otra información", prepared, 30)
    deadline = time.monotonic() + save_verify_seconds
    while time.monotonic() < deadline:
        persisted = browser.field_text(OTHER_INFORMATION_LABELS)
        if persisted is not None and normalize_persisted_text(persisted) == normalize_persisted_text(prepared):
            return "documentado"
        time.sleep(1.0)
    return "error_verificacion"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", default=DEFAULT_CAMPAIGN)
    parser.add_argument("--dry-run", action="store_true", help="solo lee; no escribe ni marca el diario")
    args = parser.parse_args()

    config = load_config()
    ui_output = ROOT / config.get("ui_output_directory", "ui_output")
    org_source = urlparse(str(config.get("salesforce_url") or "")).netloc
    store = LaboratoryStore(store_path_for(ui_output), org_source=org_source)
    save_verify = int(config.get("timeouts", {}).get("save_verify_seconds", 15))

    pending = pending_doc_operations(store, args.campaign)
    ambiguous = ambiguous_operations(store, args.campaign)
    print(f"Campaña {args.campaign}: {len(pending)} por documentar, {len(ambiguous)} ambiguos.")
    for op in ambiguous:
        print(f"  ambiguo -> confirmado: {op['lead_id']} ({op['attempt_line']})")
        if not args.dry_run:
            mark_confirmed(store, args.campaign, op["lead_id"], "envío externo confirmado por operador")
    if not pending:
        return 0

    browser = make_browser("selenium", config)
    results = {}
    try:
        for op in pending:
            outcome = document_pending(browser, op, args.campaign, save_verify, args.dry_run)
            print(f"  {op['lead_id']}: {outcome}")
            results[outcome.split(":")[0]] = results.get(outcome.split(":")[0], 0) + 1
            if outcome == "documentado":
                mark_confirmed(store, args.campaign, op["lead_id"], "envío externo confirmado por operador")
    finally:
        try:
            browser.abort()
        except Exception:  # noqa: BLE001
            pass
    print(f"Resumen: {results}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
