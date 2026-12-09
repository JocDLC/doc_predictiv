"""Confirmación de envío WhatsApp por la lista relacionada "Lead Whatsapp Details".

Fallback cuando el toast verde no aparece o el observer no lo capturó:
tras pulsar ``Send To Whatsapp``, la pestaña ``Relacionado`` de la ficha
muestra una fila en la lista "Lead Whatsapp Details" con Contact Status
"Waiting Whatsapp Confirmation" — su presencia prueba el envío aunque el
toast se haya perdido.

El JS es autocontenido (prefijo ``waRel*``): cada adaptador inyecta su
recolector de elementos (``elements``, ``waAll()``, ``allElements()``)
reemplazando ``{els}`` en los cuerpos.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

# Ventana de sondeo de la pestaña Relacionado tras el clic de envío.
WA_RELATED_WAIT_SECONDS = 15
# Una fila cuyo Sent Date supere esta antigüedad es de un envío anterior.
WA_RELATED_FRESH_SECONDS = 30 * 60

WA_RELATED_HELPERS = r"""
function waRelNorm(value) {
    return String(value || '')
        .toLocaleLowerCase()
        .normalize('NFD')
        .replace(/[̀-ͯ]/g, '')

        .trim()
        .replace(/\s+/g, ' ');
}

function waRelVis(el) {
    if (!el || !el.isConnected) return false;
    const style = window.getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden'
        && style.opacity !== '0' && el.getClientRects().length > 0;
}
function waRelAncestors(el, maxDepth) {
    const out = [];
    let current = el;
    for (let d = 0; d < maxDepth && current; d++) {
        out.push(current);
        const root = current.getRootNode ? current.getRootNode() : null;
        current = current.parentElement || (root && root.host) || null;
    }
    return out;
}
function waRelTab(els) {
    // Pestaña "Relacionado" del tabset Detalles/Relacionado/Actividad.
    const isTabish = el => waRelVis(el) && el.matches
        && el.matches('a, [role="tab"], button, [role="button"]')
        && String(el.textContent || '').trim().length < 30;
    const strict = els.find(el => isTabish(el)
        && /^(relacionado|related)$/.test(waRelNorm(el.textContent || '')));
    if (strict) return strict;
    return els.find(el => isTabish(el)
        && /\brelacionado\b|\brelated\b/.test(waRelNorm(el.textContent || ''))) || null;
}
function waRelTabClick(els) {
    const tab = waRelTab(els);
    if (!tab) return null;
    const host = tab.closest('li');
    const activeRe = /slds-is-active|is-active|aria-current|selected/;
    const active = tab.getAttribute('aria-selected') === 'true'
        || activeRe.test(tab.className || '')
        || (host && activeRe.test(host.className || ''));
    if (!active) tab.click();
    return active ? 'ya_activo' : 'clicked';
}
function waRelListScope(titleEl) {
    // La tarjeta de lista relacionada: primer ancestro del encabezado que
    // ya contiene filas (hermana la tabla dentro de la misma tarjeta).
    for (const scope of waRelAncestors(titleEl, 14)) {
        if (!scope || !scope.querySelectorAll || scope === document.body
            || scope === document.documentElement) continue;
        if (scope.querySelectorAll('tr, [role="row"]').length) return scope;
    }
    return null;
}
function waRelWhatsappSections(els) {
    const sections = [];
    for (const el of els) {
        if (!waRelVis(el) || !el.matches) continue;
        if (!el.matches('span, a, h1, h2, h3, div, lightning-formatted-text')) continue;
        const txt = waRelNorm(el.textContent || '');
        if (txt.length > 80 || !/whatsapp/.test(txt)) continue;
        const scope = waRelListScope(el);
        if (scope && !sections.includes(scope)) sections.push(scope);
    }
    return sections;
}
function waRelRowsPayload(els) {
    // null mientras la lista no existe/todavía no trae filas de datos;
    // {rows: [{cells: [...]}]} cuando hay filas (excluye encabezados th).
    const rows = [];
    for (const scope of waRelWhatsappSections(els)) {
        for (const row of scope.querySelectorAll('tr, [role="row"]')) {
            if (!waRelVis(row)) continue;
            const cells = [...row.querySelectorAll('td, [role="gridcell"], [role="cell"]')]
                .map(c => String(c.textContent || '').trim())
                .filter(Boolean);
            if (cells.length) rows.push({ cells });
        }
    }
    return rows.length ? { rows: rows.slice(0, 12) } : null;
}
"""

WA_RELATED_TAB_CLICK_BODY = "return waRelTabClick({els});\n"
WA_RELATED_ROWS_BODY = "return waRelRowsPayload({els});\n"

# Estados que prueban el envío (o su espera) y estados de falla real.
_RELATED_STATUS_RE = re.compile(
    r"waiting|espera|pendient|queued|en cola|deliver|entreg|enviad|sent\b|confirm|recib|leid",
    re.IGNORECASE,
)
_RELATED_NEGATIVE_RE = re.compile(
    r"fail|error|no enviad|not sent|rechaz|cancel|bounce|undeliver",
    re.IGNORECASE,
)
# "5/12/2026 11:23", "5/12/2026, 9:23 AM" — Sent Date localizado.
_RELATED_DATE_RE = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})\D{0,4}?(\d{1,2}):(\d{2})\s*([ap]\.?\s?m\.?|am|pm)?",
    re.IGNORECASE,
)


def _related_sent_date(text: str, now: datetime | None = None) -> datetime | None:
    """Fecha+hora de la fila; ``None`` si no hay formato reconocible.

    El formato dd/mm vs mm/dd es ambiguo: se prueban ambas lecturas y se
    elige la más cercana a ``now`` — la fecha real de envío siempre está
    minutos atrás, nunca meses.
    """
    match = _RELATED_DATE_RE.search(text)
    if not match:
        return None
    first, second, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    hour, minute = int(match.group(4)), int(match.group(5))
    meridiem = (match.group(6) or "").replace(".", "").replace(" ", "").lower()
    if meridiem.startswith("p") and hour < 12:
        hour += 12
    if meridiem.startswith("a") and hour == 12:
        hour = 0
    moment = now or datetime.now()
    candidates = []
    for day, month in ((first, second), (second, first)):
        try:
            candidates.append(datetime(year, month, day, hour, minute))
        except ValueError:
            pass
    if not candidates:
        return None
    return min(candidates, key=lambda cand: abs((moment - cand).total_seconds()))


def related_row_confirms(cells, now: datetime | None = None) -> bool:
    """True si la fila (lista de textos de celda) prueba un envío reciente.

    Exige un estado tipo envío/espera y descarta estados de falla. Si la
    fila trae un Sent Date reconocible debe ser reciente; sin fecha
    parseable se acepta el estado (regla del usuario: la fila existe =
    enviado) y queda registrada en el journal.
    """
    texts = [str(cell) for cell in cells if str(cell).strip()]
    joined = " | ".join(texts)
    if _RELATED_NEGATIVE_RE.search(joined):
        return False
    if not any(_RELATED_STATUS_RE.search(cell) for cell in texts):
        return False
    sent_at = _related_sent_date(joined, now)
    if sent_at is None:
        return True
    moment = now or datetime.now()
    return abs((moment - sent_at).total_seconds()) <= WA_RELATED_FRESH_SECONDS


def confirm_whatsapp_by_related(
    eval_body,
    timeout_seconds: float = WA_RELATED_WAIT_SECONDS,
    poll_seconds: float = 0.5,
    els: str = "elements",
) -> dict:
    """Abre la pestaña Relacionado y sondea la lista "Lead Whatsapp Details".

    ``eval_body`` ejecuta un cuerpo JS en el contexto correcto de cada
    motor (documento principal Selenium, eval del transporte agent) y
    ``els`` es el recolector de elementos de ese contexto (``elements``,
    ``waAll()``, ``allElements()``). Devuelve ``{"state": "confirmado",
    "row": ..., "rows": [...]}`` o ``{"state": <motivo>}`` con motivo
    ``sin_tab`` | ``sin_lista`` | ``sin_fila_fresca`` | ``error:<Tipo>``.
    """
    tab_body = WA_RELATED_TAB_CLICK_BODY.replace("{els}", els)
    rows_body = WA_RELATED_ROWS_BODY.replace("{els}", els)
    try:
        clicked = eval_body(tab_body)
    except Exception as error:  # noqa: BLE001 — outcome, no excepción
        return {"state": f"error:{type(error).__name__}"}
    if clicked not in ("clicked", "ya_activo"):
        return {"state": "sin_tab"}
    deadline = time.monotonic() + timeout_seconds
    rows_seen: list = []
    while time.monotonic() < deadline:
        try:
            payload = eval_body(rows_body)
        except Exception as error:  # noqa: BLE001
            return {"state": f"error:{type(error).__name__}"}
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if rows:
            rows_seen = [row.get("cells", []) for row in rows]
            for cells in rows_seen:
                if related_row_confirms(cells):
                    return {"state": "confirmado", "row": cells, "rows": rows_seen[:5]}
        time.sleep(poll_seconds)
    return {"state": "sin_fila_fresca" if rows_seen else "sin_lista", "rows": rows_seen[:5]}
