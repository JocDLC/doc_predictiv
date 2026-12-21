"""Ciclo del Monitor de Bandeja: detecta leads sin asignar y los toma con Pick Up.

El módulo expone funciones pequeñas sobre el driver para que los tests puedan
sustituirlas sin Selenium real. La política de tiempos y el loop viven en
``ui_server.py``; aquí está solo la lógica de un ciclo.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from selenium.common.exceptions import TimeoutException, WebDriverException

import background_eval
from comment_reader import (
    build_record_url,
    execute_in_any_frame_deep,
    field_result_if_found,
    find_field_text,
    normalize_label,
    text_without_field_label,
)
from comment_reader import strip_edit_button_label as _strip_edit_button_label
from comment_writer import (
    OTHER_INFORMATION_LABELS,
    SAVE_SETTLE_SECONDS,
    prepare_other_information,
    save_edit_form,
    scroll_toward_other_information,
)
from lead_closure import (
    CLOSURE_HELPERS_SCRIPT,
    MODAL_CONFIRM_SCRIPT,
    OWNER_FIELD_LABELS,
    RECORD_ACTION_SCRIPT,
    execute_in_any_frame,
    normalized_key,
    normalized_value,
)
from monitor_store import (
    PAUSE_SESSION_LOST,
    STATUS_DETECTADO,
    STATUS_ERROR,
    STATUS_NO_VERIFICADO,
    STATUS_TOMADO,
    STATUS_TOMADO_POR_OTRO,
    record_result,
    should_process,
    within_schedule,
)
from apertura import (
    CLASIF_REVISION,
    CLASIF_TURNO_PERSONAL,
    classify_lead,
    creation_moment_local,
)
from report_reader import read_full_report, read_report_horizontal
from salesforce_session import is_authenticated, wait_for_lightning_ready
from whatsapp_related import (
    WA_RELATED_HELPERS,
    WA_RELATED_WAIT_SECONDS,
    confirm_whatsapp_by_related,
)

# El botón de la barra de acciones del registro; normalize() en el script
# ya baja a minúsculas y quita acentos.
PICK_UP_LABELS = ("pick up", "pickup", "recoger")
OWNER_FIELD_TIMEOUT_SECONDS = 10
OWNER_VERIFY_TIMEOUT_SECONDS = 15
OWNER_DIALOG_OPEN_WAIT_SECONDS = 8
POLL_SECONDS = 0.5

# Devolución a la cola: acción y confirmación del diálogo "Cambiar propietario",
# más el conmutador de tipo (Usuarios → Colas) y las etiquetas del menú de
# overflow donde puede esconderse la acción.
CHANGE_OWNER_ACTION_LABELS = ("cambiar propietario", "change owner")
CHANGE_OWNER_CONFIRM_LABELS = ("cambiar propietario", "change owner")
OWNER_SCOPE_QUEUE_LABELS = ("colas", "queues", "queue", "cola")
OVERFLOW_MENU_LABELS = ("mostrar mas acciones", "mas acciones", "show more actions", "more actions")
QUEUE_SEARCH_TIMEOUT_SECONDS = 15
# El lookup del modal tarda en quedar listo: escribir apenas aparece el
# input deja el texto pero NO dispara la búsqueda (como pegar enseguida a
# mano). Settle corto antes de tipear + un re-tipeo si no hay opciones.
OWNER_LOOKUP_SETTLE_SECONDS = 3

# Panel "Contact Client" que Lightning muestra tras el Pick Up: solo hay que
# pulsar su Save para que la toma quede firme (sin escribir en su sección).
# Marca histórica: se reconoce al leer documentación previa, no se agrega
# al tomar ni al reasignar un lead.
BOT_TAKE_MARK = "Asignado"
PANEL_WAIT_SECONDS = 15
# Reintento corto tras la espera inicial: el panel puede renderizar tarde
# (bajo carga) y quedar abierto sin su Save si no se vuelve a mirar.
LATE_PANEL_WAIT_SECONDS = 4
# Último recurso cuando el panel nunca apareció: espera breve y recarga de
# la ficha — a veces es un error transitorio de Salesforce al montarlo (el
# reload además descarta formularios de edición colgados que lo tapan).
RELOAD_PANEL_WAIT_SECONDS = 3
# El encabezado "Contact Client" se ve antes que su cuerpo (un iframe del
# adaptador CTI que monta el Save tarde): con el shell visible se concede
# esta espera extra para que el cuerpo termine de cargar.
PANEL_BODY_EXTRA_SECONDS = 10
# Reintento diferido del Save (cambio reintento-save-panel-diferido):
# cuando el adaptador CTI tarda más que la ventana de la toma, el Save
# pendiente se reintenta en ciclos siguientes — acotado por intentos y
# por frescura desde la toma.
PANEL_RETRY_MAX = 5
PANEL_RETRY_WINDOW_SECONDS = 900

# Primer contacto por WhatsApp (cambio envio-whatsapp-automatico): solo
# bandeja AR + toggle de UI + preferencia "vía whatsapp". El intento se
# documenta en "Otra información" con el formato de los auxiliares y en
# lugar de la marca Asignado, antes de pulsar el botón del encabezado.
WA_TOAST_WAIT_SECONDS = 15
# Línea documentada por humano o bot: ``N INT ...`` (1 INT Se envía WhatsApp,
# 1 INT Cliente contesta, ...). Si ya existe, el lead está gestionado y no
# se duplica ni marca ni intento.
_INTENT_LINE_RE = re.compile(r"\b\d+\s*int\b", re.IGNORECASE)
# Tras el Save del panel la zona de detalles se reconstruye (render lazy);
# sin esta espera el campo se lee como "" siendo "no renderizado", no "vacío".
FIELD_RENDER_WAIT_SECONDS = 8

_CONTACT_PANEL_HELPERS = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
function scopeHasExactSave(scope) {
    const descendants = [];
    collect(scope, new Set(), descendants);
    return descendants.some(el => isVisible(el) && el.matches('button')
        && ['save', 'guardar'].includes(normalize(el.textContent)));
}
function scopeLooksLikeContactPanel(scope) {
    // Firma estructural: el panel real trae "Save & SendEmail" además del
    // Save pelado — o al menos un campo de comentarios junto al Save.
    const descendants = [];
    collect(scope, new Set(), descendants);
    const hasEmailButton = descendants.some(el => isVisible(el)
        && el.matches('button') && /email|correo/.test(normalize(el.textContent)));
    const hasTextarea = descendants.some(el => isVisible(el)
        && el.matches('textarea, [contenteditable="true"]'));
    return hasEmailButton || hasTextarea;
}
function isFloating(el) {
    // Paneles docked/composer/overlays propios: contenedor flotante aunque
    // no use las clases estándar de modal/panel.
    return el && getComputedStyle(el).position === 'fixed';
}
function contactPanel() {
    // 1) Por título conocido (Contact Client / Estatus de la llamada...).
    const anchors = elements.filter(el => isVisible(el) && el.children.length === 0
        && /contact client|contactar|estatus de la llamada|estado de la llamada/.test(
            normalize(el.textContent)));
    for (const anchor of anchors) {
        for (const scope of ancestors(anchor, 10)) {
            if (scopeHasExactSave(scope)) {
                return scope;
            }
        }
    }
    // 2) Por estructura: botón Save exacto dentro de un contenedor de panel
    //    (selectores conocidos O cualquier ancestro flotante — el panel
    //    real puede ser un docked composer / overlay con clases propias)
    //    que también tiene SendEmail o un textarea de comentarios.
    const saveButtons = elements.filter(el => isVisible(el) && el.matches('button')
        && ['save', 'guardar'].includes(normalize(el.textContent)));
    for (const button of saveButtons) {
        for (const scope of ancestors(button, 12)) {
            if (!scope.matches) {
                continue;
            }
            const knownContainer = scope.matches(
                '[role="dialog"], [role="alertdialog"], .slds-modal__container, '
                + '.slds-panel, .slds-docked-composer, section[class*="modal"], '
                + 'lightning-quick-action-panel, lightning-modal');
            if (!knownContainer && !isFloating(scope)) {
                continue;
            }
            if (scopeHasExactSave(scope) && scopeLooksLikeContactPanel(scope)) {
                return scope;
            }
        }
    }
    return null;
}
function panelSaveButton(panel) {
    const descendants = [];
    collect(panel, new Set(), descendants);
    // Coincidencia exacta: excluye "Save & SendEmail" y similares.
    return descendants.find(el => isVisible(el) && el.matches('button')
        && ['save', 'guardar'].includes(normalize(el.textContent))) || null;
}
function panelShell() {
    // El shell del panel existe aunque su cuerpo (iframe del adaptador con
    // el Save) todavía no cargó: el encabezado "Contact Client" ya se ve.
    return elements.find(el => isVisible(el) && el.children.length === 0
        && /contact client|contactar|estatus de la llamada|estado de la llamada/.test(
            normalize(el.textContent))) || null;
}
// Diagnóstico cuando el panel no se detecta: encabezados de los
// diálogos/paneles visibles + cadena de ancestros de cada botón
// Save/SendEmail visible, para descubrir contenedores no conocidos.
function domChain(el) {
    const parts = [];
    let current = el;
    while (current && current !== document.body && parts.length < 8) {
        const tag = current.tagName ? current.tagName.toLowerCase() : '?';
        const cls = ((current.getAttribute && current.getAttribute('class')) || '')
            .split(/\s+/).filter(name => name).slice(0, 2).join('.');
        const role = current.getAttribute && current.getAttribute('role');
        const pos = current.ownerDocument ? getComputedStyle(current).position : '';
        parts.push(tag + (cls ? '.' + cls : '') + (role ? '[role=' + role + ']' : '')
            + (pos === 'fixed' ? '{fixed}' : ''));
        current = current.parentElement || (current.getRootNode && current.getRootNode().host);
    }
    return parts.join(' < ');
}
function panelDiagnostics() {
    const findings = [];
    for (const el of elements) {
        if (!isVisible(el) || !el.matches || !el.matches(
            '[role="dialog"], [role="alertdialog"], .slds-modal__container, '
            + '.slds-panel, .slds-docked-composer, section[class*="modal"], '
            + 'lightning-quick-action-panel, lightning-modal')) {
            continue;
        }
        const descendants = [];
        collect(el, new Set(), descendants);
        const heading = descendants.find(child => child.matches
            && child.matches('h1, h2, h3, [class*="title"], [class*="header"]')
            && child.textContent.trim());
        findings.push('panel:' + normalize((heading || el).textContent).slice(0, 60));
    }
    const buttons = elements.filter(el => isVisible(el) && el.matches('button')
        && (['save', 'guardar'].includes(normalize(el.textContent))
            || /email|correo/.test(normalize(el.textContent))));
    for (const button of buttons.slice(0, 4)) {
        findings.push('btn:' + normalize(button.textContent).slice(0, 20) + ' < ' + domChain(button));
    }
    if (panelShell()) findings.push('shell:contact_client');
    const frames = document.querySelectorAll('iframe, frame');
    findings.push('iframes:' + frames.length + ' ' + [...frames].slice(0, 4)
        .map(f => (f.getAttribute('src') || '').split('/').slice(0, 3).join('/') || 'inline')
        .join(', '));
    return findings.slice(0, 8);
}
"""
)

PANEL_PRESENT_SCRIPT = (
    _CONTACT_PANEL_HELPERS
    + "if (contactPanel()) return 'found'; return panelShell() ? 'shell' : 'missing';"
)
PANEL_SAVE_CLICK_SCRIPT = (
    _CONTACT_PANEL_HELPERS + "const p = contactPanel(); if (!p) return 'no_panel'; "
    "const b = panelSaveButton(p); if (!b) return 'no_button'; b.click(); return 'clicked';"
)
# Qué diálogos/paneles hay visibles cuando el panel no se detectó (diagnóstico).
PANEL_DIAGNOSTIC_SCRIPT = _CONTACT_PANEL_HELPERS + "return panelDiagnostics();"

_SEND_WHATSAPP_HELPERS = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
function whatsappSendButton() {
    // Botón del ribbon de acciones del registro ("Send To Whatsapp").
    const candidates = elements.filter(el => isVisible(el)
        && el.matches('button, [role="button"], a')
        && /whatsapp/.test(normalize(el.textContent)));
    return candidates.find(el => /send to whatsapp|send whatsapp|enviar whatsapp/.test(
        normalize(el.textContent))) || null;
}
function confirmationToast() {
    // Toast verde "Message sent to Whatsapp! Please follow the sending
    // status of this message." — puede vivir en contenedores del shell.
    return elements.find(el => isVisible(el) && el.matches(
        '[class*="toast"], [role="status"], [role="alert"], .slds-notify, '
        + '[class*="notify"], lightning-toast-container')
        && /whatsapp/.test(normalize(el.textContent))
        && /sent|enviad|exit|status|seguimiento/.test(normalize(el.textContent))) || null;
}
"""
)
SEND_WHATSAPP_CLICK_SCRIPT = (
    _SEND_WHATSAPP_HELPERS + "const b = whatsappSendButton(); if (!b) return 'sin_boton'; b.click(); return 'clicked';"
)
WA_TOAST_PRESENT_SCRIPT = _SEND_WHATSAPP_HELPERS + "return confirmationToast() ? 'found' : 'missing';"
WA_TOAST_CLOSE_SCRIPT = (
    _SEND_WHATSAPP_HELPERS
    + r"""
const t = confirmationToast(); if (!t) return 'sin_toast';
const descendants = []; collect(t, new Set(), descendants);
const close = descendants.find(el => isVisible(el) && el.matches('button, [role="button"]')
    && (/close|cerrar/.test(normalize((el.getAttribute('title') || '') + ' '
        + (el.getAttribute('aria-label') || '')))
        || el.matches('.slds-notify__close, [class*="close"]')));
if (!close) return 'sin_cierre';
close.click(); return 'closed';
"""
)

_OWNER_DIALOG_HELPERS = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
function ownerDialog() {
    const dialogs = elements.filter(element => isVisible(element) && element.matches(
        '[role="dialog"], [role="alertdialog"], .slds-modal__container, section[class*="modal"], lightning-modal'));
    for (const dialog of dialogs) {
        const descendants = [];
        collect(dialog, new Set(), descendants);
        if (descendants.some(el => el.matches('h1, h2, h3, [class*="title"], .slds-modal__header')
            && /propietario|owner/i.test(normalize(el.textContent)))) {
            return dialog;
        }
    }
    return null;
}
function dialogDescendants(dialog) {
    const descendants = [];
    collect(dialog, new Set(), descendants);
    return descendants;
}
function ownerSearchInput(dialog) {
    return dialogDescendants(dialog).find(el => isVisible(el) && el.matches('input')
        && /buscar|search/.test(normalize(el.getAttribute('placeholder') || ''))) || null;
}
"""
)

# Lectura estricta del valor persistido de Otra información: solo los
# elementos de salida del campo (formatted-text / static / inputs) — excluye
# las hojas sueltas del contenedor donde vive la etiqueta accesible del
# lápiz ("Modificar Otra información"). Así se distingue el valor real
# guardado del ruido del DOM.
OTHER_INFO_VALUE_SCRIPT = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
const labels = arguments[0];
function fieldContainers(element) {
    const containers = [];
    let current = element;
    while (current) {
        if (current.matches && current.matches(
            'records-record-layout-item, lightning-output-field, .slds-form-element'
        )) {
            containers.push(current);
        }
        const root = current.getRootNode ? current.getRootNode() : null;
        current = current.parentElement || (root && root.host) || null;
    }
    return containers;
}
for (const element of elements) {
    if (!isVisible(element) || !labels.includes(normalize(element.textContent))) {
        continue;
    }
    for (const container of fieldContainers(element)) {
        const descendants = [];
        collect(container, new Set(), descendants);
        const preferred = descendants.filter(child => child.matches && child.matches(
            'lightning-formatted-text, lightning-base-formatted-text, '
            + '.slds-form-element__static, [data-output-element-id], '
            + 'textarea, input:not([type="hidden"])'
        ));
        for (const child of preferred) {
            const isFormControl = child.matches('textarea, input, select');
            const raw = isFormControl ? child.value : (child.innerText || child.textContent || '');
            const lines = String(raw).split(/\r?\n/).map(line => line.trim());
            const labelIndex = lines.findIndex(line => labels.includes(normalize(line)));
            const value = labelIndex >= 0
                ? lines.slice(labelIndex + 1).filter(Boolean).join('\n').trim()
                : raw.trim();
            if (value) {
                return { found: true, text: value };
            }
        }
        if (preferred.length) {
            return { found: true, text: '' };
        }
    }
}
return { found: false, text: '' };
"""
)

# ¿Está abierto el diálogo "Cambiar propietario"?
OWNER_DIALOG_OPEN_SCRIPT = _OWNER_DIALOG_HELPERS + "return ownerDialog() ? 'open' : 'closed';"

# Error inline del modal (p. ej. "Jose Manuel de la Colina ya posee este
# registro"): Salesforce rechaza el cambio y DEJA el diálogo abierto sobre
# la ficha — bloquea los pasos siguientes hasta que alguien lo cierre.
OWNER_DIALOG_ERROR_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const dialog = ownerDialog();
if (!dialog) return null;
const hits = [];
for (const el of dialogDescendants(dialog)) {
    if (!isVisible(el)) continue;
    if (!el.matches('[role="alert"], .slds-notify, [class*="theme_error"],'
        + ' [class*="slds-theme--error"], [class*="errorMessage"],'
        + ' lightning-messages, .slds-scope .slds-text-color_error')) continue;
    const txt = normalize(el.textContent);
    if (txt && !hits.includes(txt)) hits.push(txt);
    if (hits.length >= 3) break;
}
return hits.length ? hits.join(' | ') : null;
"""
)

_CONSOLE_TAB_HELPERS = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
function classOf(element) {
    return String((element.getAttribute && element.getAttribute('class')) || '');
}
function isActiveConsoleTab(element) {
    return /tab/i.test(classOf(element))
        && (/slds-is-active|\bactive\b|selected/i.test(classOf(element))
            || element.getAttribute('aria-selected') === 'true');
}
"""
)

# Cierra la workspace tab activa de la consola: cada ``driver.get`` a la ficha
# la abre como tab nueva que nadie cierra — con 15+ tabs viejas el panel CTI
# "Contact Client" puede montarse en una pestaña en segundo plano sin Save
# (outcome ``panel_otra_tab_sin_save``). La tab se elige ANTES de buscar el
# closer: en in-situ el chequeo por ancestros clickeó el primer closer del
# DOM (la bandeja "LEADS ARG") porque contenedores compartidos como
# ``SECTION.tabContent.active`` también matchean ``isActiveConsoleTab``.
# Solo se cierra la tab marcada activa (clase + aria-selected real),
# prefiriendo nivel workspace (``context-bar__item``) sobre subtabs.
CONSOLE_TAB_CLOSE_SCRIPT = (
    _CONSOLE_TAB_HELPERS
    + r"""
const tabItems = elements.filter(el => isVisible(el)
    && el.tagName === 'LI'
    && /oneConsoleTabItem|tabItem/i.test(classOf(el)));
const active = tabItems.filter(isActiveConsoleTab);
const workspace = active.filter(el => /context-bar__item/i.test(classOf(el))
    && !/sub-tabs__item/i.test(classOf(el)));
const candidates = workspace.length ? workspace : active;
const selected = candidates.find(el => el.getAttribute('aria-selected') === 'true'
    || !!el.querySelector('[aria-selected="true"]')) || candidates[0];
if (!selected) return 'sin_tab_activa';
const descendants = [];
collect(selected, new Set(), descendants);
const closer = descendants.find(el => isVisible(el)
    && el.matches('button, [role="button"], lightning-primitive-icon, lightning-icon, span, a')
    && (/cerrar|close/i.test(normalize((el.getAttribute('title') || '') + ' '
        + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('data-label') || '')))
        || /\bclose\b/i.test(classOf(el))));
if (!closer) return 'sin_cierre';
closer.click();
return 'clicked';
"""
)

# Si la ficha tenía cambios sin guardar, Salesforce pide confirmar el cierre:
# se acepta (el Save del panel ya se hizo — o no aplicaba — en el paso previo).
CONSOLE_TAB_DISMISS_SCRIPT = (
    _CONSOLE_TAB_HELPERS
    + r"""
const labels = ['descartar', 'discard', 'salir', 'leave', 'cerrar', 'close',
    'no guardar', "don't save", 'dont save', 'cerrar sin guardar'];
const dialogs = elements.filter(el => isVisible(el) && el.matches(
    '[role="dialog"], [role="alertdialog"], .slds-modal__container,'
    + ' section[class*="modal"], lightning-modal'));
for (const dialog of dialogs) {
    const descendants = [];
    collect(dialog, new Set(), descendants);
    const button = descendants.find(el => isVisible(el)
        && el.matches('button, [role="button"], a')
        && labels.includes(normalize(el.textContent)));
    if (button) {
        button.click();
        return 'confirmado';
    }
}
return 'sin_dialogo';
"""
)

# Abre el menú de overflow de la barra de acciones (donde puede vivir la acción).
OPEN_OVERFLOW_MENU_SCRIPT = (
    CLOSURE_HELPERS_SCRIPT
    + r"""
const labels = arguments[0];
const candidates = elements.filter(el => isVisible(el) && el.matches(
    'button, lightning-button-menu, lightning-button-icon')
    && labels.includes(normalize(
        el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent)));
if (candidates.length !== 1) return candidates.length ? 'ambiguous' : 'not_found';
candidates[0].click();
return 'clicked';
"""
)

# En el diálogo, clic en el conmutador de tipo de propietario (el botón que
# precede al input "Buscar …" dentro del mismo combobox agrupado).
OPEN_OWNER_SCOPE_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const dialog = ownerDialog();
if (!dialog) return 'no_dialog';
const input = ownerSearchInput(dialog);
if (!input) return 'no_input';
for (const scope of ancestors(input, 8)) {
    const descendants = [];
    collect(scope, new Set(), descendants);
    const trigger = descendants.find(el => isVisible(el) && el !== input && el.matches(
        'button, [role="button"], [role="combobox"]'));
    if (trigger) {
        trigger.click();
        return 'clicked';
    }
}
return 'not_found';
"""
)

# Con el conmutador abierto, elige "Colas" entre las opciones visibles.
PICK_QUEUE_SCOPE_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const wanted = arguments[0];
const options = elements.filter(el => isVisible(el) && el.matches(
    '[role="option"], lightning-base-combobox-item, [class*="slds-listbox__option"], li, a')
    && wanted.includes(normalize(el.textContent)));
if (!options.length) return 'not_found';
options[0].scrollIntoView({block: 'nearest', inline: 'nearest'});
options[0].click();
return 'clicked';
"""
)

# Devuelve el input de búsqueda del diálogo (para send_keys desde Python).
OWNER_SEARCH_INPUT_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const dialog = ownerDialog();
return dialog ? ownerSearchInput(dialog) : null;
"""
)

# Con los resultados de búsqueda visibles, elige la opción cuyo texto contiene
# el nombre pedido. Las opciones "Buscar 'X'" / "Mostrar todos los resultados"
# también contienen el texto: abren la vista expandida del lookup y no
# seleccionan nada — se filtran. Si la vista expandida ya está abierta, se
# clica la fila del resultado.
PICK_QUEUE_RESULT_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const wanted = normalize(arguments[0]);
const isAction = el => /buscar|mostrar|ver todos|show all|search/i.test(
    normalize(el.textContent).slice(0, 40));
const options = elements.filter(el => isVisible(el) && el.matches(
    '[role="option"], lightning-base-combobox-item, [class*="slds-listbox__option"], li')
    && normalize(el.textContent).includes(wanted));
const records = options.filter(el => !isAction(el));
const pick = records[0] || null;
if (pick) {
    pick.scrollIntoView({block: 'nearest', inline: 'nearest'});
    pick.click();
    return 'clicked';
}
// Vista expandida "Resultados": la fila del registro.
const rows = elements.filter(el => isVisible(el) && el.matches(
    'tr, [role="row"], records-record-picker-row')
    && normalize(el.textContent).includes(wanted));
if (!rows.length) return 'not_found';
const row = rows[rows.length - 1];
(row.querySelector('button, [role="button"], input[type="radio"]') || row).click();
return 'clicked';
"""
)


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def owner_is_unassigned(value: str, unassigned_owner: str) -> bool:
    return _compact(value) == _compact(unassigned_owner)


def status_is_expected(value: str, expected_status: str) -> bool:
    return normalized_value(value).casefold() == normalized_value(expected_status).casefold()


# --- Costuras de Selenium (los tests las sustituyen con unittest.mock) --------


def open_report(driver, bandeja: dict, timeout_seconds: int) -> None:
    driver.get(bandeja["url"])
    wait_for_lightning_ready(driver, timeout_seconds)


def report_session_lost(driver, timeout_seconds: int = 5) -> bool:
    """La sesión se cayó si la URL final no es Lightning autenticado."""
    return not is_authenticated(driver, timeout_seconds)


def read_bandeja_leads(
    driver,
    bandeja: dict,
    timeout_seconds: int,
    record_object_api_name: str,
    field_aliases: dict[str, list[str]],
    diagnostics: list | None = None,
    full: bool = False,
):
    if full:
        return read_full_report(
            driver,
            timeout_seconds,
            record_object_api_name,
            field_aliases,
            diagnostics,
            unassigned_owner=bandeja["unassigned_owner"],
        )
    return read_report_horizontal(
        driver,
        timeout_seconds,
        record_object_api_name,
        field_aliases,
        diagnostics,
        unassigned_owner=bandeja["unassigned_owner"],
    )


def open_record(driver, config: dict, lead_id: str, timeout_seconds: int) -> None:
    driver.get(
        build_record_url(
            config["salesforce_url"],
            lead_id,
            config.get("record_object_api_name", "Lead"),
        )
    )
    wait_for_lightning_ready(driver, timeout_seconds)


# Pausa entre el clic en la "x" de la tab y la búsqueda del diálogo de
# confirmación ("cambios sin guardar") que Salesforce puede mostrar.
CONSOLE_TAB_SETTLE_SECONDS = 0.6


def close_console_tab(driver) -> str:
    """Cierra la workspace tab activa de la consola (la ficha abierta del lead).

    ``open_record`` navega con ``driver.get`` y el Service Console abre cada
    ficha como tab nueva que nadie cierra: con 15+ tabs viejas el panel CTI
    "Contact Client" puede renderizar en una pestaña en segundo plano, lejos
    de su Save (outcome ``panel_otra_tab_sin_save``). Best-effort — fuera de
    consola o sin cierre en la tab → ``sin_tab_activa``; excepción → ``error``.

    Nunca propaga: corre desde ``finally`` en el loop del lote y una acción
    cosmética no puede matar la corrida ni pisar el resultado del lead.
    """
    try:
        outcome = execute_in_any_frame(driver, CONSOLE_TAB_CLOSE_SCRIPT)
    except Exception:
        return "error"
    if outcome != "clicked":
        return outcome or "sin_tab_activa"
    time.sleep(CONSOLE_TAB_SETTLE_SECONDS)
    try:
        if execute_in_any_frame(driver, CONSOLE_TAB_DISMISS_SCRIPT) == "confirmado":
            return "cerrada_confirmada"
    except Exception:
        pass
    return "cerrada"


_PREVIEW_TRAILER = re.compile(r"\s*(vista previa|preview)\s*$", re.IGNORECASE)


def _clean_owner_text(text: str) -> str:
    """El lookup de Propietario arrastra el enlace "Vista previa"; lo quita del
    nombre mostrado y de las comparaciones de propietario."""
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    while lines and normalize_label(lines[-1]) in ("vista previa", "preview"):
        lines.pop()
    return _PREVIEW_TRAILER.sub("", "\n".join(lines)).rstrip()


def read_record_owner(driver) -> str:
    return _clean_owner_text(find_field_text(driver, OWNER_FIELD_LABELS))


def wait_record_owner(driver, timeout_seconds: int = OWNER_FIELD_TIMEOUT_SECONDS) -> str:
    deadline = time.monotonic() + timeout_seconds
    owner = ""
    while time.monotonic() < deadline:
        owner = read_record_owner(driver)
        if owner:
            return owner
        time.sleep(POLL_SECONDS)
    return owner


def press_pick_up(driver) -> str:
    """Clic en Pick Up; devuelve 'clicked' | 'not_found' | 'ambiguous'."""
    return execute_in_any_frame(driver, RECORD_ACTION_SCRIPT, list(PICK_UP_LABELS))


def wait_owner_changed(driver, unassigned_owner: str, timeout_seconds: int) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        owner = read_record_owner(driver)
        if owner and not owner_is_unassigned(owner, unassigned_owner):
            return True
        time.sleep(POLL_SECONDS)
    return False


def _reread_owner_after_refresh(driver, timeout_seconds: int) -> str:
    """Relee el propietario tras refrescar la ficha. El guardado del Pick
    Up puede tardar más que la ventana de verificación y dejar el campo
    viejo en el DOM — una sola recarga distingue un clic fallido de un
    guardado tardío."""
    try:
        driver.refresh()
        wait_for_lightning_ready(driver, timeout_seconds)
    except WebDriverException:
        pass
    return wait_record_owner(driver)


def _read_other_information(driver) -> str | None:
    """Lee ``Otra información`` esperando a que la ficha lo renderice.

    ``None`` = el campo no apareció (sección aún sin renderizar o ausente del
    layout); ``""`` = renderizado y vacío. ``find_field_text`` no distingue
    esos casos — y sobre "" se habría pisado el contenido real al escribir.
    """
    deadline = time.monotonic() + FIELD_RENDER_WAIT_SECONDS
    while True:
        result = field_result_if_found(driver, OTHER_INFORMATION_LABELS)
        if result:
            return _strip_edit_button_label(
                text_without_field_label(result["text"], OTHER_INFORMATION_LABELS),
                OTHER_INFORMATION_LABELS,
            )
        if time.monotonic() >= deadline:
            return None
        if not scroll_toward_other_information(driver, OTHER_INFORMATION_LABELS):
            time.sleep(POLL_SECONDS)


def _other_information_has_mark(text: str) -> bool:
    return normalized_value(BOT_TAKE_MARK).casefold() in normalized_value(text).casefold()


def _lead_documented(text: str) -> bool:
    """El campo ya registra la gestión: la marca ``Asignado`` o una línea de
    intento documentada (``N INT ...``) por humano o bot. Si existe, nunca
    se duplica ni se pisa — el lead ya fue gestionado."""
    return _other_information_has_mark(text) or bool(_INTENT_LINE_RE.search(text or ""))


def _strip_take_mark_lines(text: str) -> str:
    """Quita líneas cuyo contenido completo es ``Asignado``.

    Rama WhatsApp: el campo debe quedar solo con la línea de intento. El
    guardado del panel "Contact Client" (o la asignación misma) puede agregar
    ``Asignado`` al campo — para esos leads es contaminación, no marca.
    """
    lines = [line for line in str(text or "").splitlines() if normalize_label(line) != "asignado"]
    return "\n".join(lines).strip()


def _drop_injected_take_mark(driver, timeout_seconds: int) -> str:
    """Quita líneas ``Asignado`` que el Save del panel "Contact Client" o
    un flow hayan inyectado en ``Otra información``.

    La toma del bot no es un contacto: la palabra cuenta ante Compliance
    como lead ya gestionado. Solo abre la edición cuando el valor
    persistido realmente trae algo que limpiar — el resto del contenido
    queda intacto. Devuelve ``sin_comentario``, ``asignado_quitado`` o el
    error del paso que falló.
    """
    try:
        persisted = _read_other_information_value(driver)
        if persisted is None:
            persisted = _read_other_information(driver)
    except (WebDriverException, AttributeError):
        return "sin_comentario"
    if persisted is None:
        return "sin_comentario"
    clean = _strip_take_mark_lines(_strip_edit_button_label(persisted, OTHER_INFORMATION_LABELS))
    if clean == persisted.strip():
        return "sin_comentario"
    for _ in range(2):
        try:
            prepare_other_information(driver, clean, timeout_seconds)
            save_edit_form(driver, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError) as error:
            return f"limpieza_error:{type(error).__name__}"
        try:
            persisted = _read_other_information_value(driver)
            if persisted is None:
                persisted = _read_other_information(driver)
        except (WebDriverException, AttributeError):
            persisted = None
        if persisted is None:
            return "limpieza_no_confirmada"
        clean = _strip_take_mark_lines(_strip_edit_button_label(persisted, OTHER_INFORMATION_LABELS))
        if clean == persisted.strip():
            return "asignado_quitado"
    return "limpieza_no_confirmada"


def _whatsapp_attempt_line(tz_offset: int = 0) -> str:
    """Documentación del primer contacto con el formato de los auxiliares.

    ``tz_offset`` es la diferencia horaria del país del lead respecto a la
    hora local donde corre el bot (Colombia): para AR (+2) las 9:00
    locales se documentan como 11:00.
    """
    moment = datetime.now() + timedelta(hours=tz_offset)
    return f"1 INT Se envía WhatsApp {moment:%d/%m/%Y %H:%M}"


def _wants_whatsapp_send(bandeja: dict, details: dict | None, enabled: bool) -> bool:
    """La rama de envío aplica solo a AR + toggle + preferencia whatsapp."""
    if not enabled or bandeja.get("code") != "AR":
        return False
    preference = normalize_label((details or {}).get("preferencia_contacto") or "")
    return "whatsapp" in preference


def _read_other_information_value(driver) -> str | None:
    """Lectura estricta del valor persistido — solo los elementos de salida
    del campo, sin la etiqueta accesible del lápiz ni hojas sueltas del
    contenedor. Es la verdad de lo que quedó guardado; ``None`` cuando el
    campo no se renderiza con elemento de salida propio."""
    result = execute_in_any_frame(driver, OTHER_INFO_VALUE_SCRIPT, list(OTHER_INFORMATION_LABELS))
    if isinstance(result, dict) and result.get("found"):
        return text_without_field_label(result["text"], OTHER_INFORMATION_LABELS)
    return None


def _ensure_take_mark(
    driver,
    timeout_seconds: int,
    mark_text: str = BOT_TAKE_MARK,
    drop_take_mark: bool = False,
) -> str:
    """Garantiza ``mark_text`` en ``Otra información`` — y saneado.

    ``mark_text`` es ``Asignado`` por defecto o la línea de intento
    ``1 INT Se envía WhatsApp ...`` cuando el lead pidió ese canal: en ambos
    casos es la evidencia de la toma/gestión. El Save del panel "Contact
    Client" recarga la ficha: una escritura bien hecha puede perderse en
    ese repintado, así que se relee y reintenta una vez. La lectura
    estricta verifica lo *persistido*: si el valor guardado trae la
    etiqueta del lápiz ("Modificar Otra información"), se reescribe limpio
    aunque la evidencia ya esté — repara valores contaminados de tomas
    anteriores.

    ``drop_take_mark`` (rama WhatsApp): además trata cualquier línea
    ``Asignado`` solitaria como contaminación — el estatuto del panel
    "Contact Client" puede inyectarla — y la elimina del valor persistido;
    el campo queda solo con la línea de intento.
    """
    wrote = False
    for _ in range(2):
        current = _read_other_information(driver)
        if current is None:
            # Sin campo visible no se escribe a ciegas: con "" la escritura
            # pisaría el contenido que la lectura ciega no vio.
            return "marca_no_confirmada" if wrote else "campo_ausente"
        persisted = _read_other_information_value(driver)
        basis = persisted if persisted is not None else current
        clean = _strip_edit_button_label(basis, OTHER_INFORMATION_LABELS)
        if drop_take_mark:
            clean = _strip_take_mark_lines(clean)
        documented = _lead_documented(clean)
        polluted = persisted is not None and clean != persisted.strip()
        if documented and not polluted:
            return "marca_ok" if wrote else "marca_presente"
        value = clean if documented else f"{clean.rstrip()}\n{mark_text}".strip()
        try:
            prepare_other_information(driver, value, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError) as error:
            return f"marca_error:editar:{type(error).__name__}"
        try:
            save_edit_form(driver, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError) as error:
            return f"marca_error:guardar:{type(error).__name__}"
        wrote = True
    persisted = _read_other_information_value(driver)
    if persisted is not None:
        clean = _strip_edit_button_label(persisted, OTHER_INFORMATION_LABELS)
        if drop_take_mark:
            clean = _strip_take_mark_lines(clean)
        if _lead_documented(clean) and clean == persisted.strip():
            return "marca_ok"
        return "marca_no_confirmada"
    final = _read_other_information(driver)
    if final is not None and _lead_documented(final):
        return "marca_ok"
    return "campo_ausente" if final is None else "marca_no_confirmada"


# --- Reasignación por turno -------------------------------------------------


def _encargada_activa(
    equipo: list[dict] | None,
    moment: datetime | None = None,
    bandeja: str | set[str] | None = None,
) -> dict | None:
    """Primera persona cuya franja cubre la hora actual — y la ``bandeja``
    cuando se pide. Una franja sin ``bandejas`` no cubre nada; varias
    bandejas (str o set) significan "cualquiera de estas".
    """
    if not equipo:
        return None
    wanted = None
    if bandeja is not None:
        wanted = {bandeja} if isinstance(bandeja, str) else set(bandeja)
    now = moment or datetime.now().astimezone()
    minutes = now.hour * 60 + now.minute
    for member in equipo:
        for slot in member.get("franjas") or []:
            if wanted is not None and not (set(slot.get("bandejas") or []) & wanted):
                continue
            try:
                start = int(str(slot["start"])[:2]) * 60 + int(str(slot["start"])[3:5])
                end = int(str(slot["end"])[:2]) * 60 + int(str(slot["end"])[3:5])
            except (KeyError, ValueError, IndexError):
                continue
            if start <= minutes <= end:
                return member
    return None


def _encargada_termino_recien(
    equipo: list[dict] | None,
    moment: datetime | None = None,
    grace_seconds: float = 120.0,
    bandeja: str | set[str] | None = None,
) -> bool:
    """¿Alguna franja del equipo terminó hace menos de ``grace_seconds``
    cubriendo la bandeja? Mismo recorrido y filtro que
    ``_encargada_activa`` — una franja sin ``bandejas`` no cubre nada."""
    if not equipo:
        return False
    wanted = None
    if bandeja is not None:
        wanted = {bandeja} if isinstance(bandeja, str) else set(bandeja)
    now = moment or datetime.now().astimezone()
    minutes = now.hour * 60 + now.minute
    grace_minutes = grace_seconds / 60
    for member in equipo:
        for slot in member.get("franjas") or []:
            if wanted is not None and not (set(slot.get("bandejas") or []) & wanted):
                continue
            try:
                end = int(str(slot["end"])[:2]) * 60 + int(str(slot["end"])[3:5])
            except (KeyError, ValueError, IndexError):
                continue
            if end < minutes <= end + grace_minutes:
                return True
    return False


def _equipo_end_cerrada_hoy(
    equipo: list[dict] | None,
    moment: datetime | None = None,
    bandeja: str | set[str] | None = None,
) -> str | None:
    """Último ``end`` ("HH:MM") que ya cerró hoy entre las franjas del
    equipo que cubren la bandeja — el espejo de
    ``franja_end_cerrada_hoy`` para franjas de encargadas."""
    if not equipo:
        return None
    wanted = None
    if bandeja is not None:
        wanted = {bandeja} if isinstance(bandeja, str) else set(bandeja)
    now = moment or datetime.now().astimezone()
    minutes = now.hour * 60 + now.minute
    latest = -1
    for member in equipo:
        for slot in member.get("franjas") or []:
            if wanted is not None and not (set(slot.get("bandejas") or []) & wanted):
                continue
            try:
                end = int(str(slot["end"])[:2]) * 60 + int(str(slot["end"])[3:5])
            except (KeyError, ValueError, IndexError):
                continue
            if end <= minutes:
                latest = max(latest, end)
    if latest < 0:
        return None
    return f"{latest // 60:02d}:{latest % 60:02d}"


def _bandeja_code(bandeja) -> str | None:
    """``bandeja`` puede ser el dict completo o solo el código (tests)."""
    return bandeja.get("code") if isinstance(bandeja, dict) else bandeja


def _equipo_para_lead(
    state: dict,
    bandeja,
    details: dict | None,
    now: datetime | None = None,
) -> list[dict] | None:
    """Equipo a pasar a ``take_lead`` para el lead, o None si queda con el
    usuario logueado.

    A la hora de INGRESO del lead: si la franja propia cubría esa hora,
    el lead es propio; si la cubría alguien del equipo, va el equipo.
    Sin fecha usable —o si nadie cubría el ingreso—, la regla de
    siempre: franja propia vigente ahora.
    """
    code = _bandeja_code(bandeja)
    entry = creation_moment_local(details)
    if entry is not None:
        if state.get("schedule") and within_schedule(state["schedule"], moment=entry, bandeja=code):
            return None
        if _encargada_activa(state.get("equipo"), moment=entry, bandeja=code):
            return state.get("equipo")
    if state.get("schedule") and within_schedule(state["schedule"], moment=now, bandeja=code):
        return None
    return state.get("equipo")


def _encargada_para_lead(
    equipo: list[dict] | None,
    owner: str,
    bandeja: str | None = None,
    details: dict | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Encargada del lead si la franja activa NO es del usuario logueado.

    ``owner`` es el propietario post-pickup (siempre el usuario de la
    sesión): si coincide con el nombre de la encargada, la franja es del
    propio usuario y el flujo sigue normal. La ``bandeja`` restringe a la
    persona que cubre ESA bandeja en su franja activa. La franja se
    evalúa a la hora de INGRESO del lead a la cola (Fecha de creación,
    día-agnóstica como las franjas): el bot puede tardar minutos en
    tomarlo y caer en el turno siguiente; si el ingreso no da miembro
    —o no es usable—, cae a la hora actual como antes.
    """
    code = _bandeja_code(bandeja)
    entry = creation_moment_local(details)
    # Con ingreso no usable (None) no se evalúa: ``moment=None`` miraría el
    # reloj real en vez del ``now`` inyectado — el fallback correcto es la
    # hora actual de abajo.
    member = _encargada_activa(equipo, moment=entry, bandeja=code) if entry else None
    member = member or _encargada_activa(equipo, moment=now, bandeja=code)
    if not member:
        return None
    nombre = normalized_key(member.get("nombre") or "")
    actual = normalized_key(owner or "")
    if nombre and actual and (nombre in actual or actual in nombre):
        return None
    return member


def _dismiss_owner_dialog(driver) -> None:
    """Cancela el modal Cambiar propietario si quedó abierto tras un fallo."""
    try:
        execute_in_any_frame(driver, MODAL_CONFIRM_SCRIPT, ["cancelar", "cancel", "cerrar", "close"])
    except WebDriverException:
        pass


def _owner_dialog_error(driver) -> str | None:
    """Texto del error inline del modal "Cambiar propietario", si lo muestra.

    Tras el clic de confirmar, Salesforce puede rechazar el cambio con un
    banner rojo (típico: "<nombre> ya posee este registro") y dejar el
    diálogo abierto — el flujo debe cerrarlo para no tapar la ficha.
    """
    try:
        result = execute_in_any_frame(driver, OWNER_DIALOG_ERROR_SCRIPT)
    except WebDriverException:
        return None
    return result if isinstance(result, str) and result else None


def _wait_owner_search_input(driver, timeout_seconds: float):
    """Espera el input "Buscar …" del modal: el contenedor abre antes que
    el lookup interno, y aún con el input presente el combobox necesita un
    settle para registrar la búsqueda."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        search_input = execute_in_any_frame(driver, OWNER_SEARCH_INPUT_SCRIPT)
        if search_input is not None:
            time.sleep(OWNER_LOOKUP_SETTLE_SECONDS)
            return search_input
        time.sleep(POLL_SECONDS)
    return None


OWNER_LOOKUP_DUMP_SCRIPT = (
    _OWNER_DIALOG_HELPERS
    + r"""
const dialog = ownerDialog();
const input = ownerSearchInput(dialog);
const seen = [];
if (dialog) {
    for (const el of dialogDescendants(dialog)) {
        if (!isVisible(el)) continue;
        if (el.matches('[role="option"], lightning-base-combobox-item, [class*="slds-listbox__option"], li')
                || el.matches('tr, [role="row"], records-record-picker-row')) {
            const txt = normalize(el.textContent).slice(0, 60);
            if (txt && !seen.includes(txt)) seen.push(txt);
            if (seen.length >= 8) break;
        }
    }
}
return { inputValue: input ? input.value : null, options: seen };
"""
)


def _owner_lookup_snapshot(driver) -> dict:
    """Vuelca qué muestra el lookup del modal (texto tipeado + opciones
    visibles). Solo diagnóstico: se usa cuando la opción no apareció."""
    try:
        snapshot = execute_in_any_frame(driver, OWNER_LOOKUP_DUMP_SCRIPT)
    except WebDriverException:
        return {}
    return snapshot if isinstance(snapshot, dict) else {}


def _pick_owner_option(driver, search_input, wanted: str, timeout_seconds: float, diagnostics=None) -> bool:
    """Tipea ``wanted`` en el lookup y elige la opción. Si el primer tipeo
    cayó antes de que el combobox quedara listo (texto escrito pero sin
    resultados), reescribe una vez más — reintenta el tipeo, nunca el clic
    de confirmar. El click previo le da foco al combobox: sin foco, los
    send_keys pueden caer en la nada. Con ``diagnostics`` (dict) vuelca lo
    que el desplegable mostraba al agotar los intentos."""
    deadline = time.monotonic() + timeout_seconds
    for attempt in range(2):
        try:
            search_input.click()
        except WebDriverException:
            pass
        search_input.clear()
        search_input.send_keys(wanted)
        attempt_deadline = time.monotonic() + (deadline - time.monotonic()) / (2 - attempt)
        while time.monotonic() < attempt_deadline:
            if execute_in_any_frame(driver, PICK_QUEUE_RESULT_SCRIPT, wanted) == "clicked":
                return True
            time.sleep(POLL_SECONDS)
    if diagnostics is not None:
        if execute_in_any_frame(driver, OWNER_DIALOG_OPEN_SCRIPT) == "closed":
            # El modal se cerró antes del volcado: volcar el snapshot leería
            # un contenedor ajeno de la página ("notas y archivos adjuntos").
            diagnostics["dialog_cerrado"] = True
        else:
            diagnostics.update(_owner_lookup_snapshot(driver))
    return False


def _confirm_owner_dialog(driver, timeout_seconds: float) -> bool:
    """Espera el botón "Cambiar propietario" tras elegir el registro: al
    seleccionar una opción (o una fila de la vista expandida) el modal
    re-renderiza el footer y el botón tarda un instante en volver."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if execute_in_any_frame(driver, MODAL_CONFIRM_SCRIPT, list(CHANGE_OWNER_CONFIRM_LABELS)) == "clicked":
            return True
        time.sleep(POLL_SECONDS)
    return False


def _owner_matches(owner: str, nombre: str) -> bool:
    """True si el propietario releído corresponde a ``nombre``."""
    actual = normalized_key(owner or "")
    wanted = normalized_key(nombre)
    return bool(actual and wanted and (wanted in actual or actual in wanted))


def _reassign_attempt(driver, nombre: str, timeout_seconds: int) -> str:
    """Un intento completo de reasignación: modal → búsqueda → opción →
    confirmar → verificación por relectura del propietario."""
    if not open_change_owner_dialog(driver, timeout_seconds):
        return "reasignacion_error:modal"
    search_input = _wait_owner_search_input(driver, timeout_seconds)
    if search_input is None:
        _dismiss_owner_dialog(driver)
        return "reasignacion_error:busqueda"
    if not _pick_owner_option(driver, search_input, nombre, QUEUE_SEARCH_TIMEOUT_SECONDS):
        _dismiss_owner_dialog(driver)
        return "reasignacion_error:opcion"
    if not _confirm_owner_dialog(driver, QUEUE_SEARCH_TIMEOUT_SECONDS):
        _dismiss_owner_dialog(driver)
        return "reasignacion_error:confirmar"
    deadline = time.monotonic() + OWNER_VERIFY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _owner_dialog_error(driver):
            # Rechazo inline ("ya posee este registro" u otro): el diálogo
            # queda abierto tapando la ficha — se cierra y se verifica el
            # propietario (si ya era el destino, el cambio igual quedó).
            _dismiss_owner_dialog(driver)
            if _owner_matches(read_record_owner(driver), nombre):
                return "reasignado"
            return "reasignacion_error:rechazado"
        owner = read_record_owner(driver)
        if _owner_matches(owner, nombre):
            _dismiss_owner_dialog(driver)
            return "reasignado"
        time.sleep(POLL_SECONDS)
    _dismiss_owner_dialog(driver)
    return "reasignacion_error:verificacion"


def reassign_owner(driver, nombre: str, timeout_seconds: int) -> str:
    """Reasigna el lead a ``nombre`` vía el diálogo "Cambiar propietario".

    Flujo aprobado: (1) intento de reasignación; si no quedó ``reasignado``
    se relee el propietario tras un refresh — el modal pudo confirmar y la
    verificación fallar por timing del re-render—; si el nombre coincide se
    da por buena, y solo si el lead siguió sin cambiar de dueño se corre
    (2) un segundo intento completo. Reutiliza la maquinaria de devolución
    a cola (mismo modal): el scope por defecto ya es Usuarios, no hace
    falta conmutar a Colas. Devuelve ``reasignado`` solo si la relectura
    del propietario coincide; ante cualquier fallo el lead queda con el
    usuario del bot y el paso que falló queda en el outcome
    (``reasignacion_error:<paso>``). Si el propietario ya era el destino
    devuelve ``ya_asignado`` sin abrir el diálogo.
    """
    # Salida rápida: si el propietario ya es el destino (p. ej. el Pick Up
    # lo asignó al usuario de la sesión y la cola pedía reasignarlo a esa
    # misma persona) abrir el diálogo solo provoca el rechazo "ya posee
    # este registro" — que deja el modal abierto tapando la ficha.
    try:
        owner = read_record_owner(driver)
    except WebDriverException:
        owner = None
    if _owner_matches(owner, nombre):
        return "ya_asignado"
    outcome = _reassign_attempt(driver, nombre, timeout_seconds)
    if outcome == "reasignado":
        return outcome
    # Verificar a nombre de quién quedó antes de reintentar.
    owner = _reread_owner_after_refresh(driver, timeout_seconds)
    if _owner_matches(owner, nombre):
        return "reasignado"
    return _reassign_attempt(driver, nombre, timeout_seconds)


def verify_persona_option(driver, nombre: str, timeout_seconds: int, diagnostics=None) -> str:
    """Simula la reasignación a ``nombre`` y SIEMPRE cancela el modal.

    Recorre el mismo camino que ``_reassign_attempt`` —abrir el diálogo
    "Cambiar propietario", esperar el lookup y tipear el nombre— pero se
    detiene en la opción encontrada: NUNCA pulsa el botón de confirmar y
    cierra el modal con Cancelar en todas las salidas una vez abierto.
    Devuelve ``opcion_ok`` si el nombre aparece en el lookup, o
    ``reasignacion_error:modal|busqueda|opcion`` según el paso que falló.
    """
    if not open_change_owner_dialog(driver, timeout_seconds):
        return "reasignacion_error:modal"
    search_input = _wait_owner_search_input(driver, timeout_seconds)
    if search_input is None:
        _dismiss_owner_dialog(driver)
        return "reasignacion_error:busqueda"
    if not _pick_owner_option(driver, search_input, nombre, QUEUE_SEARCH_TIMEOUT_SECONDS, diagnostics):
        _dismiss_owner_dialog(driver)
        return "reasignacion_error:opcion"
    _dismiss_owner_dialog(driver)
    return "opcion_ok"


def send_whatsapp(driver) -> str:
    """Pulsa ``Send To Whatsapp`` y confirma el envío por el toast verde.

    Si el toast no aparece se prueba el fallback de la pestaña Relacionado
    (fila fresca en "Lead Whatsapp Details" → ``wa_ok_relacionado``) y si
    tampoco hay evidencia se reporta ``wa_no_confirmado``. NUNCA se
    reintenta el clic: un segundo clic podría mandar el mensaje dos veces.
    """
    try:
        if execute_in_any_frame(driver, SEND_WHATSAPP_CLICK_SCRIPT) != "clicked":
            return "wa_sin_boton"
        deadline = time.monotonic() + WA_TOAST_WAIT_SECONDS
        while time.monotonic() < deadline:
            if execute_in_any_frame(driver, WA_TOAST_PRESENT_SCRIPT) == "found":
                try:
                    execute_in_any_frame(driver, WA_TOAST_CLOSE_SCRIPT)
                except WebDriverException:
                    pass  # el toast igual caduca solo; el envío ya está
                return "wa_ok"
            time.sleep(POLL_SECONDS)
        # Fallback sin toast: una fila fresca en la lista "Lead Whatsapp
        # Details" de la pestaña Relacionado prueba que el envío salió
        # (el toast puede perderse: shadow DOM, contexto no observado).
        related = confirm_whatsapp_by_related(
            lambda body: execute_in_any_frame(
                driver, _SEND_WHATSAPP_HELPERS + WA_RELATED_HELPERS + body
            ),
            WA_RELATED_WAIT_SECONDS,
            poll_seconds=POLL_SECONDS,
        )
        if related.get("state") == "confirmado":
            return "wa_ok_relacionado"
        return "wa_no_confirmado"
    except WebDriverException as error:
        return f"wa_error:{type(error).__name__}"


# Solo targets con URL de Salesforce reciben el eval de fondo: el panel
# vive en tabs/subtabs de la consola y las pestañas personales del
# operario nunca se tocan (ni se activan ni se evalúan).
_SALESFORCE_TARGET_RE = re.compile(r"lightning|salesforce|force\.com", re.IGNORECASE)


def _save_panel_in_other_handles(driver) -> str | None:
    """Busca el panel en las demás pestañas del navegador y lo guarda.

    ``execute_in_any_frame`` solo ve la pestaña activa; en Service Console el
    panel puede renderizar en otro target (subtab de consola, ventana de
    utilidad). La búsqueda corre por sesión CDP plana — ``switch_to.window``
    disparaba ``Page.bringToFront`` y levantaba la ventana del navegador al
    frente en cada pestaña del usuario. Devuelve el outcome o ``None`` si
    no estaba en ningún target (o el canal plano no respondió).
    """
    debugger_address = getattr(driver, "bot_debugger_address", None)
    if not isinstance(debugger_address, str) or not debugger_address.strip():
        return None
    found = background_eval.eval_in_page_targets(
        debugger_address, PANEL_PRESENT_SCRIPT, url_re=_SALESFORCE_TARGET_RE
    )
    for target_id, value in found.items():
        if value != "found":
            continue
        clicked = background_eval.eval_in_page_targets(
            debugger_address,
            PANEL_SAVE_CLICK_SCRIPT,
            url_re=_SALESFORCE_TARGET_RE,
            target_ids={target_id},
        )
        outcome = clicked.get(target_id)
        return "panel_otra_tab_guardado" if outcome == "clicked" else "panel_otra_tab_sin_save"
    return None


# Resultados de los scripts del panel que significan "nada encontrado":
# ante ellos se prueba el escaneo profundo de iframes (cuerpo CTI anidado).
_PANEL_MISS = (None, "missing", "not_found", "no_panel", "sin_boton", "no_button")


def _exec_panel_script(driver, script, *args):
    """Plano primero, profundo después: el cuerpo del panel "Contact
    Client" (y su Save) puede vivir en un iframe anidado dentro del
    contenedor del utility bar — el barrido plano no lo ve."""
    result = execute_in_any_frame(driver, script, *args)
    if result in _PANEL_MISS:
        deep = execute_in_any_frame_deep(driver, script, *args)
        if deep not in _PANEL_MISS:
            return deep
    return result


def _panel_missing(outcome: str) -> bool:
    """El panel no quedó guardado ni visto: ausente o solo su shell."""
    return outcome.startswith("sin_panel") or outcome.endswith("sin_cuerpo")


def _save_contact_panel_initial(driver, timeout_seconds: int, wait_seconds: float | None = None) -> str:
    """Ventana inicial del panel "Contact Client": espera y pulsa su Save.

    ``panel_sin_cuerpo`` = solo el encabezado renderizó: el iframe del
    adaptador (donde vive el Save) nunca terminó de cargar — con shell
    visible se concede ``PANEL_BODY_EXTRA_SECONDS`` extra antes de darse.
    """
    outcome = "sin_panel"
    saw_shell = False
    try:
        deadline = time.monotonic() + (PANEL_WAIT_SECONDS if wait_seconds is None else wait_seconds)
        while True:
            state = _exec_panel_script(driver, PANEL_PRESENT_SCRIPT)
            if state == "found":
                outcome = "panel_sin_save"
                break
            if state == "shell":
                saw_shell = True
            limit = deadline + (PANEL_BODY_EXTRA_SECONDS if saw_shell else 0)
            if time.monotonic() >= limit:
                return "panel_sin_cuerpo" if saw_shell else "sin_panel"
            time.sleep(POLL_SECONDS)
        if outcome == "panel_sin_save":
            if _exec_panel_script(driver, PANEL_SAVE_CLICK_SCRIPT) == "clicked":
                outcome = "panel_guardado"
                time.sleep(SAVE_SETTLE_SECONDS)
                # El Save del panel recarga la ficha: sin este settle el
                # campo se lee/edita contra un DOM en plena reconstrucción.
                wait_for_lightning_ready(driver, timeout_seconds)
    except WebDriverException:
        outcome = "panel_error"
    return outcome


def _save_contact_panel_late(driver) -> str:
    """Chequeo tardío del panel + barrido por otros handles (subtabs de la
    consola): el barrido de frames solo cubre la pestaña activa."""
    outcome = "sin_panel"
    saw_shell = False
    try:
        deadline = time.monotonic() + LATE_PANEL_WAIT_SECONDS
        while time.monotonic() < deadline:
            state = _exec_panel_script(driver, PANEL_PRESENT_SCRIPT)
            if state == "found":
                outcome = "panel_tardio_sin_save"
                if _exec_panel_script(driver, PANEL_SAVE_CLICK_SCRIPT) == "clicked":
                    outcome = "panel_tardio_guardado"
                break
            if state == "shell":
                saw_shell = True
            time.sleep(POLL_SECONDS)
    except WebDriverException:
        pass
    if outcome == "sin_panel" and saw_shell:
        outcome = "panel_tardio_sin_cuerpo"
    if _panel_missing(outcome):
        cross = _save_panel_in_other_handles(driver)
        if cross:
            outcome = cross
    return outcome


def save_contact_panel_if_present(
    driver,
    timeout_seconds: int,
    wait_seconds: float | None = None,
    reload_when_missing: bool = True,
) -> str:
    """Espera el panel "Contact Client" post-Pick-Up y pulsa solo su Save.

    Cubre la ventana inicial, el chequeo tardío y los otros handles. No
    escribe nada en el registro — sirve para la toma del monitor y para la
    distribución por lote, que no documenta comentarios. Devuelve el
    outcome ``panel_*``/``sin_panel``/``panel_error``.

    ``wait_seconds`` acorta la ventana inicial y ``reload_when_missing``
    apaga la recarga de la ficha: la distribución por lote los usa para no
    frenar ~40 s por lead sin panel — sus pendientes se barren al final de
    la corrida con la espera completa.
    """
    outcome = _save_contact_panel_initial(driver, timeout_seconds, wait_seconds)
    if _panel_missing(outcome):
        outcome = _save_contact_panel_late(driver)
    if _panel_missing(outcome) and reload_when_missing:
        outcome, _reloaded = _save_contact_panel_after_reload(driver, timeout_seconds)
    return outcome


def _save_contact_panel_after_reload(driver, timeout_seconds: int) -> tuple[str, bool]:
    """Último recurso tras ``sin_panel``: espera ≤3 s y recarga la ficha.

    El panel "Contact Client" a veces no renderiza por un error transitorio
    de Salesforce; recargar la página del lead lo vuelve a montar (y limpia
    un formulario de edición colgado que podría estar tapándolo). Devuelve
    ``(outcome, reloaded)`` — ``panel_tras_reload`` cuando el Save sale
    solo después del reload; ``reloaded`` avisa que la página se recargó y
    hay que re-verificar lo escrito en ``Otra información``.
    """
    time.sleep(RELOAD_PANEL_WAIT_SECONDS)
    try:
        driver.refresh()
    except (WebDriverException, AttributeError):
        return "sin_panel", False
    try:
        wait_for_lightning_ready(driver, timeout_seconds)
    except WebDriverException:
        return "sin_panel", True
    outcome = _save_contact_panel_initial(driver, timeout_seconds)
    if outcome == "panel_guardado":
        return "panel_tras_reload", True
    return outcome, True


def finalize_pick_up(
    driver,
    timeout_seconds: int,
    diag_dir: Path | None = None,
    diag_label: str = "",
    whatsapp: bool = False,
    encargada: dict | None = None,
    details: dict | None = None,
    tz_offset: int = 0,
) -> tuple[str, str]:
    """Guarda el panel "Contact Client" que aparece tras el Pick Up.

    Solo pulsa su ``Save`` (la toma no queda firme en Salesforce hasta ese
    guardado). Tomar o reasignar no escribe comentarios ni modifica
    ``Otra información``. Solo el envío automático de WhatsApp, cuando
    está habilitado y no se reasigna, documenta su intento de contacto.

    Best-effort: la asignación ya quedó verificada por el cambio de
    propietario — un panel ausente o un guardado fallido no degradan el
    ``tomado``. Devuelve ``(outcome, diagnostico)``: ``<panel>/<marca>``
    (p. ej. ``panel_guardado/sin_comentario``; ``panel_tardio_*`` cuando el panel
    apareció pasada la ventana inicial; ``panel_otra_tab_*`` cuando estaba
    en otro handle) y, si nunca se detectó, los encabezados de diálogos
    visibles, la cadena DOM de los botones Save/SendEmail y el nombre del
    screenshot volcado en ``diag_dir`` para ajustar la detección.
    """
    outcome = _save_contact_panel_initial(driver, timeout_seconds)
    diagnostic = ""
    # La toma no es un contacto: no genera "Asignado" ni otro comentario.
    # Si se reasigna, el contacto lo hace el auxiliar destino y no se envía
    # WhatsApp desde la sesión del bot. Un envío real habilitado sí conserva
    # su documentación de contacto, independiente de la toma.
    if encargada:
        whatsapp = False
        mark_text = None
    else:
        mark_text = _whatsapp_attempt_line(tz_offset) if whatsapp else None
    if mark_text is not None:
        try:
            mark = _ensure_take_mark(driver, timeout_seconds, mark_text, drop_take_mark=whatsapp)
        except (TimeoutException, WebDriverException, ValueError) as error:
            mark = f"marca_error:{type(error).__name__}"
    # Chequeo tardío: el panel puede aparecer pasada la ventana inicial.
    if _panel_missing(outcome):
        outcome = _save_contact_panel_late(driver)
    # Último recurso: el panel puede no haber renderizado por un error
    # transitorio de Salesforce — recargar la ficha lo vuelve a intentar.
    # Sin ese Save el lead queda "Nuevo" aunque la toma haya salido.
    if _panel_missing(outcome):
        outcome, reloaded = _save_contact_panel_after_reload(driver, timeout_seconds)
        if reloaded and mark_text is not None:
            # El reload descarta una edición inline abierta: hay que
            # confirmar que la marca quedó persistida (idempotente).
            try:
                mark = _ensure_take_mark(driver, timeout_seconds, mark_text, drop_take_mark=whatsapp)
            except (TimeoutException, WebDriverException, ValueError) as error:
                mark = f"marca_error:{type(error).__name__}"
    if _panel_missing(outcome):
        try:
            findings = execute_in_any_frame(driver, PANEL_DIAGNOSTIC_SCRIPT)
            if isinstance(findings, list) and findings:
                diagnostic = "; ".join(str(item) for item in findings)
        except WebDriverException:
            pass
        if diag_dir is not None:
            # Screenshot de lo que el bot ve en el momento del fallo: la
            # forma decisiva de ubicar el panel si el DOM no lo delata.
            try:
                diag_dir.mkdir(parents=True, exist_ok=True)
                shot = diag_dir / f"sin_panel_{diag_label or 'lead'}_{int(time.time())}.png"
                driver.save_screenshot(str(shot))
                diagnostic = f"{diagnostic} | shot:{shot.name}" if diagnostic else f"shot:{shot.name}"
            except (OSError, WebDriverException):
                pass
    # Sin comentario propio (llamada/sin método o reasignación): el Save
    # del panel o un flow pueden inyectar "Asignado" — cuenta ante
    # Compliance como lead ya gestionado, así que se limpia tras el
    # guardado del panel.
    if mark_text is None:
        try:
            mark = _drop_injected_take_mark(driver, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError) as error:
            mark = f"limpieza_error:{type(error).__name__}"
    # El envío va último: documentado primero (aunque falle el envío queda
    # el intento registrado) y el clic jamás se reintenta si el toast no
    # confirma — un segundo clic podría duplicar el mensaje.
    if whatsapp:
        wa = send_whatsapp(driver)
        # El Save del panel "Contact Client" (estatuto de la llamada) o un
        # flow de Salesforce pueden escribir "Asignado" en Otra información
        # de forma asíncrona — pasada final para dejar solo la línea de
        # intento. Best-effort: el outcome real ya quedó registrado.
        try:
            _ensure_take_mark(driver, timeout_seconds, mark_text, drop_take_mark=True)
        except (TimeoutException, WebDriverException, ValueError):
            pass
        return f"{outcome}/{mark}/{wa}", diagnostic
    if encargada:
        # Reasignar va último: si el modal falla el lead queda con el
        # usuario del bot y el paso fallido queda explícito en el outcome.
        return f"{outcome}/{mark}/{reassign_owner(driver, encargada['nombre'], timeout_seconds)}", diagnostic
    return f"{outcome}/{mark}", diagnostic


# --- Lógica del ciclo ---------------------------------------------------------


def take_lead(
    driver,
    config: dict,
    bandeja: dict,
    lead_id: str,
    timeout_seconds: int,
    diag_dir: Path | None = None,
    details: dict | None = None,
    enviar_whatsapp: bool = False,
    equipo: list[dict] | None = None,
    bot_owner: str | None = None,
) -> tuple[str, str, str]:
    """Abre el registro, re-verifica el propietario y pulsa Pick Up.

    ``tomado`` exige observar el cambio de propietario; si la verificación no
    confirma, queda ``no_verificado`` y nunca se repite el clic a ciegas.
    Devuelve ``(status, propietario_observado, finalización, diagnóstico)`` —
    el nombre de la persona a la que quedó asignado y el resultado de
    ``finalize_pick_up`` (Save del panel sin comentario de toma, más los paneles
    visibles si no se detectó el esperado), para la verificación en la
    tabla del monitor.
    """
    open_record(driver, config, lead_id, timeout_seconds)
    owner = wait_record_owner(driver)
    if not owner:
        return STATUS_ERROR, "", "", ""
    if not owner_is_unassigned(owner, bandeja["unassigned_owner"]):
        return STATUS_TOMADO_POR_OTRO, owner, "", ""
    if press_pick_up(driver) != "clicked":
        return STATUS_ERROR, owner, "", ""
    if not wait_owner_changed(driver, bandeja["unassigned_owner"], OWNER_VERIFY_TIMEOUT_SECONDS):
        owner = _reread_owner_after_refresh(driver, timeout_seconds)
        if not owner or owner_is_unassigned(owner, bandeja["unassigned_owner"]):
            return STATUS_NO_VERIFICADO, owner, "", ""
        # El propietario cambió tras la ventana: si se conoce el usuario
        # de la sesión y no coincide, la carrera la ganó otra persona —
        # no tocar su lead.
        if bot_owner:
            got = normalized_key(owner)
            wanted = normalized_key(bot_owner)
            if got and wanted and not (wanted in got or got in wanted):
                return STATUS_TOMADO_POR_OTRO, owner, "", ""
    new_owner = read_record_owner(driver) or owner
    encargada = _encargada_para_lead(equipo, new_owner, bandeja=bandeja, details=details)
    diagnostic = f"encargada: {encargada['nombre']}" if encargada else ""
    finalize, diag = finalize_pick_up(
        driver,
        timeout_seconds,
        diag_dir=diag_dir,
        diag_label=lead_id[-6:],
        whatsapp=_wants_whatsapp_send(bandeja, details, enviar_whatsapp) and not encargada,
        encargada=encargada,
        details=details,
        tz_offset=bandeja.get("tz_offset") or 0,
    )
    diagnostic = f"{diagnostic} | {diag}".strip(" |") if diag else diagnostic
    # Si la reasignación salió, el propietario real ya es la encargada.
    if encargada and finalize.endswith("/reasignado"):
        new_owner = encargada["nombre"]
    return STATUS_TOMADO, new_owner, finalize, diagnostic


def open_change_owner_dialog(driver, timeout_seconds: int) -> bool:
    """Clic en la acción Cambiar propietario y espera a que el diálogo abra.

    El registro suele venir de un re-render (Save del panel Contact
    Client): el botón puede tardar un momento en aparecer, así que el
    intento de clic —acción directa y, si no está, menú de overflow— se
    repite hasta el deadline. Tras cada clic se espera el diálogo por un
    máximo de ``OWNER_DIALOG_OPEN_WAIT_SECONDS`` (o lo que quede del
    deadline); si no abrió se cancela el modal por si quedó a medio abrir
    y se permite un segundo clic (máximo 2 por llamada).
    """
    deadline = time.monotonic() + timeout_seconds
    clicks = 0
    while time.monotonic() < deadline and clicks < 2:
        outcome = execute_in_any_frame(driver, RECORD_ACTION_SCRIPT, list(CHANGE_OWNER_ACTION_LABELS))
        if outcome != "clicked":
            if execute_in_any_frame(driver, OPEN_OVERFLOW_MENU_SCRIPT, list(OVERFLOW_MENU_LABELS)) == "clicked":
                time.sleep(POLL_SECONDS)
                outcome = execute_in_any_frame(driver, RECORD_ACTION_SCRIPT, list(CHANGE_OWNER_ACTION_LABELS))
        if outcome != "clicked":
            time.sleep(POLL_SECONDS)
            continue
        clicks += 1
        open_deadline = min(deadline, time.monotonic() + OWNER_DIALOG_OPEN_WAIT_SECONDS)
        while time.monotonic() < open_deadline:
            if execute_in_any_frame(driver, OWNER_DIALOG_OPEN_SCRIPT) == "open":
                return True
            time.sleep(POLL_SECONDS)
        _dismiss_owner_dialog(driver)
    return False


def pick_queue_in_owner_dialog(driver, queue_label: str, timeout_seconds: int) -> bool:
    """Dentro del diálogo: conmutador Usuarios→Colas, búsqueda y selección."""
    if execute_in_any_frame(driver, OPEN_OWNER_SCOPE_SCRIPT) != "clicked":
        return False
    time.sleep(POLL_SECONDS)
    if execute_in_any_frame(driver, PICK_QUEUE_SCOPE_SCRIPT, list(OWNER_SCOPE_QUEUE_LABELS)) != "clicked":
        return False
    search_input = _wait_owner_search_input(driver, timeout_seconds)
    if search_input is None:
        return False
    return _pick_owner_option(driver, search_input, queue_label, timeout_seconds)


def return_lead_to_queue(driver, config: dict, lead_id: str, queue_label: str, timeout_seconds: int) -> str:
    """Devuelve el Lead a la cola ``queue_label`` vía el diálogo Cambiar
    propietario. ``devuelto`` exige releer la cola como propietario."""
    open_record(driver, config, lead_id, timeout_seconds)
    owner = wait_record_owner(driver)
    if not owner:
        return STATUS_ERROR
    if owner_is_unassigned(owner, queue_label):
        return "ya_en_cola"
    if not open_change_owner_dialog(driver, timeout_seconds):
        return STATUS_ERROR
    if not pick_queue_in_owner_dialog(driver, queue_label, QUEUE_SEARCH_TIMEOUT_SECONDS):
        return STATUS_ERROR
    if not _confirm_owner_dialog(driver, QUEUE_SEARCH_TIMEOUT_SECONDS):
        return STATUS_ERROR
    deadline = time.monotonic() + OWNER_VERIFY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        owner = read_record_owner(driver)
        if owner and owner_is_unassigned(owner, queue_label):
            return "devuelto"
        time.sleep(POLL_SECONDS)
    return STATUS_NO_VERIFICADO


def _panel_outcome_saved(outcome: str) -> bool:
    """Outcome de ``save_contact_panel_if_present`` que confirma el Save."""
    return outcome.endswith("guardado") or outcome == "panel_tras_reload"


def _panel_save_done(finalize: str) -> bool:
    """La finalización confirma el Save del panel (en la toma o diferido)."""
    outcome = str(finalize or "").split("/", 1)[0]
    return _panel_outcome_saved(outcome) or outcome == "panel_guardado_diferido"


def _panel_save_pending(finalize: str) -> bool:
    """Finalización de toma con el Save del panel sin confirmar: cubre
    ``sin_panel``, ``panel_sin_*``, ``panel_tardio_sin_*`` y ``panel_error``."""
    outcome = str(finalize or "").split("/", 1)[0]
    return outcome.startswith(("sin_panel", "panel_")) and not _panel_save_done(finalize)


def _result_age_seconds(at: str, now: datetime) -> float | None:
    try:
        return (now - datetime.fromisoformat(str(at or ""))).total_seconds()
    except ValueError:
        return None


def retry_pending_panel_saves(driver, config: dict, state: dict, timeout_seconds: int) -> None:
    """Reintenta el Save del panel que quedó pendiente en tomas previas.

    El adaptador CTI puede tardar minutos en montar el cuerpo del panel:
    la ventana de la toma no alcanza y el lead queda "Nuevo" aunque el
    propietario ya cambió (caso 9-dic: 5 tomas con el Save apretado a
    mano). Reabre la ficha y prueba una vez por lead por ciclo — sin
    recarga, que reinicia el montaje del adaptador. Acotado por
    ``PANEL_RETRY_MAX`` y ``PANEL_RETRY_WINDOW_SECONDS``: al expirar el
    pendiente se limpia y el resultado queda señalado para revisión
    manual. Corre antes del scan porque un lead "Nuevo" a medias puede
    ser retomado por otro cuanto más tiempo pase. En modo prueba
    (``solo_listar``) el ciclo lista sin tocar Salesforce: el reintento
    tampoco escribe ahí.
    """
    if state.get("solo_listar"):
        return
    now = datetime.now(timezone.utc)
    for entry in state.get("results", []):
        if entry.get("status") != STATUS_TOMADO or not entry.get("panel_pendiente"):
            continue
        reintentos = int(entry.get("panel_reintentos") or 0)
        age = _result_age_seconds(entry.get("at"), now)
        if reintentos >= PANEL_RETRY_MAX or (age is not None and age > PANEL_RETRY_WINDOW_SECONDS):
            entry.pop("panel_pendiente", None)
            continue
        entry["panel_reintentos"] = reintentos + 1
        try:
            open_record(driver, config, entry["lead_id"], timeout_seconds)
            outcome = save_contact_panel_if_present(driver, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError):
            continue
        if not _panel_outcome_saved(outcome):
            continue
        # Guardado diferido: el Save tardío pudo inyectar "Asignado" en
        # Otra información — misma limpieza que tras el guardado en la toma.
        try:
            _drop_injected_take_mark(driver, timeout_seconds)
        except (TimeoutException, WebDriverException, ValueError):
            pass
        entry["finalizacion"] = "panel_guardado_diferido"
        entry["panel_guardado_at"] = now.isoformat(timespec="seconds")
        entry.pop("panel_pendiente", None)


def run_bandeja_cycle(
    driver,
    config: dict,
    bandeja: dict,
    state: dict,
    timeout_seconds: int,
    diag_dir: Path | None = None,
) -> list[dict]:
    """Un ciclo sobre una bandeja: refresca, detecta y toma los leads visibles."""
    open_report(driver, bandeja, timeout_seconds)
    if report_session_lost(driver):
        return [{"type": "session_lost", "bandeja": bandeja["code"]}]
    diagnostics: list[dict] = []
    visible_rows, leads = read_bandeja_leads(
        driver,
        bandeja,
        timeout_seconds,
        config.get("record_object_api_name", "Lead"),
        config.get("lead_list_fields", {}),
        diagnostics,
    )
    events = []
    # Scan visible: sin esta línea un reporte leído con 0 coincidencias del
    # propietario "sin asignar" es indistinguible de un reporte vacío —
    # fue el caso de "abre la bandeja pero no toma ni lista nada".
    owners_seen = next((d.get("owners_seen") for d in diagnostics if d.get("owners_seen")), [])
    scan = next((d for d in reversed(diagnostics) if "horizontal_passes" in d), {})
    events.append(
        {
            "type": "bandeja_scan",
            "bandeja": bandeja["code"],
            "rows": visible_rows,
            "unassigned": len(leads),
            "unassigned_owner": bandeja["unassigned_owner"],
            "owners_seen": owners_seen,
            "horizontal_passes": scan.get("horizontal_passes", 1),
            "viewport_width": scan.get("viewport_width"),
            "owner_without_id": scan.get("owner_without_id", 0),
            "unstable_or_ambiguous_rows": scan.get("unstable_or_ambiguous_rows", 0),
        }
    )
    skipped_status = 0
    solo_listar = bool(state.get("solo_listar"))
    enviar_whatsapp = bool(state.get("enviar_whatsapp"))
    # La cobertura se decide por lead a su hora de INGRESO: una franja
    # propia vigente de AR no cubre leads MX ni los que entraron antes de
    # que abriera — y un lead que entró en-franja se toma aunque el ciclo
    # llegue después del cierre. Franja propia sin bandejas tildadas =
    # cubre todas, como siempre.
    for lead in leads:
        if not lead.lead_id or not should_process(state, lead.lead_id):
            continue
        if not status_is_expected(lead.details.get("estado_candidato", ""), bandeja["expected_status"]):
            # El filtro de estado acota la TOMA real; en modo prueba se listan
            # todos los QUALIF visibles para revisar la bandeja completa.
            if not solo_listar:
                skipped_status += 1
                continue
        assigned_to = ""
        finalize = ""
        diagnostic = ""
        motivo = ""
        if solo_listar:
            # Modo prueba: solo listar los QUALIF detectados; no abrir el
            # registro ni tocar Pick Up. El estado `detectado` es reprocesable.
            status = STATUS_DETECTADO
        elif (
            clasif := classify_lead(lead.details, bandeja, state.get("schedule"), state.get("equipo"))
        ) != CLASIF_TURNO_PERSONAL:
            # Nadie cubría la hora de ingreso del lead en esta bandeja: no
            # es del ciclo — va a la apertura si es no hábil o a revisión
            # si la fecha no se pudo leer. No hay fallback a la hora actual.
            status = STATUS_DETECTADO
            motivo = "revision" if clasif == CLASIF_REVISION else "sin_cobertura"
        else:
            try:
                status, assigned_to, finalize, diagnostic = take_lead(
                    driver,
                    config,
                    bandeja,
                    lead.lead_id,
                    timeout_seconds,
                    diag_dir=diag_dir,
                    details=lead.details,
                    enviar_whatsapp=enviar_whatsapp,
                    equipo=_equipo_para_lead(state, bandeja, lead.details),
                    bot_owner=state.get("bot_owner"),
                )
            except (TimeoutException, WebDriverException, ValueError) as error:
                # El tipo de excepción viaja en `finalizacion`/`finalize_diag`
                # para que el resultado diga QUÉ falló — antes quedaba un
                # 'error' mudo sin pista (caso 'error en la toma' sin detalle).
                status, assigned_to = STATUS_ERROR, ""
                finalize = f"error:{type(error).__name__}"
                diagnostic = str(error).removeprefix("Message:").strip()[:200]
        if status == STATUS_TOMADO and assigned_to and not str(finalize).endswith("/reasignado"):
            # El propietario tras un tomado directo es el usuario de la
            # sesión: distingue "lo tomó el bot" de "lo tomó otra persona"
            # en la relectura tras refresh.
            state["bot_owner"] = assigned_to
        extra = {}
        if motivo:
            extra["motivo"] = motivo
        if assigned_to:
            extra["asignado_a"] = assigned_to
        if finalize:
            extra["finalizacion"] = finalize
            if status == STATUS_TOMADO and _panel_save_pending(finalize):
                # Save sin confirmar en la ventana de la toma: un ciclo
                # posterior lo reintenta (ver retry_pending_panel_saves).
                extra["panel_pendiente"] = True
                extra["panel_reintentos"] = 0
        if diagnostic:
            extra["finalize_diag"] = diagnostic
        entry = record_result(
            state,
            lead.lead_id,
            bandeja["code"],
            status,
            lead.details,
            extra=extra or None,
        )
        events.append({"type": "lead_result", "bandeja": bandeja["code"], "status": status, "entry": entry})
    if skipped_status:
        events[0]["skipped_status"] = skipped_status
    return events


def run_cycle(
    driver,
    config: dict,
    state: dict,
    timeout_seconds: int,
    diag_dir: Path | None = None,
) -> list[dict]:
    """Itera las bandejas habilitadas; una caída no frena a las demás.

    Ante ``session_lost`` el ciclo termina de inmediato: la sesión es la misma
    para todas las bandejas, seguir solo repite el fallo.
    """
    events: list[dict] = []
    # Saves del panel pendientes de tomas anteriores, antes del scan.
    retry_pending_panel_saves(driver, config, state, timeout_seconds)
    for bandeja in (b for b in state.get("bandejas", []) if b.get("enabled")):
        try:
            bandeja_events = run_bandeja_cycle(driver, config, bandeja, state, timeout_seconds, diag_dir=diag_dir)
        except Exception as error:  # noqa: BLE001 — una bandeja caída no frena a las demás
            event = {
                "type": "bandeja_error",
                "bandeja": bandeja["code"],
                "error": type(error).__name__,
            }
            # ReportScanError lleva contexto del reintento agotado: intentos
            # y la excepción real que mató el scan (ej. stale persistente).
            attempts = getattr(error, "scan_attempts", None)
            if attempts:
                event["attempts"] = attempts
            cause_type = getattr(error, "cause_type", None)
            if cause_type:
                event["detalle"] = cause_type
            events.append(event)
            continue
        events.extend(bandeja_events)
        if any(event["type"] == PAUSE_SESSION_LOST for event in bandeja_events):
            break
    return events
