from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field

from selenium.common.exceptions import (
    NoSuchFrameException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

OWNER_HEADER = "propietario del candidato"
OWNER_HEADER_ALIASES = (OWNER_HEADER, "propietario")
DATE_HEADER = "fecha de creacion"
UNASSIGNED_OWNER = "AR_LEAD_QUALIF"
DEFAULT_RECORD_OBJECT_API_NAME = "Lead"
SALESFORCE_ID_PATTERN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)(?![A-Za-z0-9])")
DATE_VALUE_PATTERN = re.compile(r"(?<!\d)(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})(?!\d)")
REPORT_CANDIDATE_SELECTOR = "table, [role='grid'], [role='treegrid'], lightning-datatable, lightning-base-datatable"
HEADER_SELECTOR = "thead th, [role='columnheader']"
# Los reportes virtualizados de Lightning renderizan los encabezados como th en
# la primera fila, sin thead ni rol ARIA: se prueba esa variante como respaldo.
HEADER_FALLBACK_SELECTOR = "tr:first-of-type th, tr:first-child th"
HEADER_ACTION_TEXT_PATTERN = re.compile(r"\s*(?:acciones de col\w*|column actions?).*$", re.IGNORECASE)
MIN_HEADER_PREFIX_LENGTH = 4
HTML_ROW_SELECTOR = "tbody tr"
ARIA_ROW_SELECTOR = "[role='row']"
ROW_CELL_SELECTOR = "th[scope='row'], td, [role='gridcell']"
LEAD_ID_ATTRIBUTE_NAMES = (
    "data-recordid",
    "data-record-id",
    "data-row-key-value",
    "data-key",
    "data-id",
)
ROW_POSITION_ATTRIBUTE_NAMES = ("aria-rowindex", "data-row-index", "data-row-number")
RECORD_ATTRIBUTE_SELECTOR = ", ".join(f"[{name}]" for name in LEAD_ID_ATTRIBUTE_NAMES)
DEEP_SELECTOR_SCRIPT = """
const start = arguments[0] || document;
const selector = arguments[1];
const scopes = new Set();
const elements = new Set();
const matches = [];

function collect(scope) {
    if (!scope || scopes.has(scope)) {
        return;
    }
    scopes.add(scope);
    for (const element of scope.querySelectorAll(selector)) {
        if (!elements.has(element)) {
            elements.add(element);
            matches.push(element);
        }
    }
    for (const host of scope.querySelectorAll("*")) {
        if (host.shadowRoot) {
            collect(host.shadowRoot);
        }
    }
}

collect(start);
if (start.shadowRoot) {
    collect(start.shadowRoot);
}
return matches;
"""
LEAF_ROWS_SCRIPT = """
const rows = arguments[0];
return rows.filter(candidate => !rows.some(
    other => other !== candidate && candidate.contains(other)
));
"""
HORIZONTAL_SCROLL_SCRIPT = """
let current = arguments[0];
const reset = arguments[1];
if (reset) {
    // El contenedor de columnas puede estar anidado entre wrappers: se
    // resetean TODOS los scrolleables de la cadena, no solo el primero.
    let any = false;
    while (current) {
        if (current.scrollWidth > current.clientWidth) {
            if (current.scrollLeft > 0) { any = true; }
            current.scrollLeft = 0;
        }
        const root = current.getRootNode ? current.getRootNode() : null;
        current = current.parentElement || (root && root.host) || null;
    }
    return {moved: any, at_end: false};
}
while (current) {
    if (current.scrollWidth > current.clientWidth) {
        const before = current.scrollLeft;
        current.scrollLeft = Math.min(current.scrollLeft + current.clientWidth, current.scrollWidth - current.clientWidth);
        const atEnd = current.scrollLeft >= current.scrollWidth - current.clientWidth;
        if (current.scrollLeft > before || atEnd) {
            return {moved: current.scrollLeft > before, at_end: atEnd};
        }
        // Contenedor agotado sin llegar al fin: seguir subiendo.
    }
    const root = current.getRootNode ? current.getRootNode() : null;
    current = current.parentElement || (root && root.host) || null;
}
return {moved: false, at_end: true};
"""
VERTICAL_SCROLL_SCRIPT = """
let current = arguments[0];
// La grilla de Lightning anida wrappers con rangos de scroll mínimos
// (data-grid-table-ctr ~17px, data-grid ~1px) antes del viewport real:
// scrollear el primer ancestro que "mueve" frena en un wrapper sin efecto.
// Se elige el ancestro con MAYOR rango — es el contenedor que recorta filas.
let best = null, bestRange = 0;
while (current) {
    const oy = getComputedStyle(current).overflowY;
    // 'visible'/'clip' tienen scrollHeight > clientHeight pero no son
    // contenedores de scroll: asignarles scrollTop no hace nada.
    if (oy !== 'visible' && oy !== 'clip') {
        const range = current.scrollHeight - current.clientHeight;
        if (range > bestRange) { bestRange = range; best = current; }
    }
    const root = current.getRootNode ? current.getRootNode() : null;
    current = current.parentElement || (root && root.host) || null;
}
if (best) {
    const before = best.scrollTop;
    best.scrollTop = Math.min(before + Math.max(best.clientHeight - 80, 100), bestRange);
    // Si el viewport real ya está en el fondo, es fin de lista — scrollear
    // la ventana movería la página pero no las filas del reporte.
    return {moved: best.scrollTop > before};
}
const before = window.scrollY;
window.scrollBy(0, Math.max(window.innerHeight - 80, 100));
return {moved: window.scrollY > before};
"""

# Helper de búsqueda profunda (documento + shadow DOM) compartido por los
# scripts de captura materializada.
_DEEP_SELECT_FN = """
function deepSelect(start, selector) {
    const scopes = new Set();
    const seen = new Set();
    const matches = [];
    function collect(scope) {
        if (!scope || scopes.has(scope)) {
            return;
        }
        scopes.add(scope);
        for (const element of scope.querySelectorAll(selector)) {
            if (!seen.has(element)) {
                seen.add(element);
                matches.push(element);
            }
        }
        for (const host of scope.querySelectorAll('*')) {
            if (host.shadowRoot) {
                collect(host.shadowRoot);
            }
        }
    }
    collect(start);
    if (start && start.shadowRoot) {
        collect(start.shadowRoot);
    }
    return matches;
}
function isVisibleNode(element) {
    let node = element;
    while (node && node.nodeType === 1) {
        const style = getComputedStyle(node);
        if (style.display === 'none' || style.visibility !== 'visible') {
            return false;
        }
        const root = node.getRootNode ? node.getRootNode() : null;
        node = node.parentElement || (root && root.host) || null;
    }
    return element.getClientRects().length > 0;
}
"""

# Captura materializada: con Edge/EdgeDriver 158 los WebElement devueltos por
# JS mueren entre llamadas, así que encabezados y filas se extraen como texto
# dentro de la MISMA evaluación — ningún handle cruza hacia Python.
CAPTURE_ROWS_SCRIPT = (
    _DEEP_SELECT_FN
    + """
const table = arguments[0];
const opts = arguments[1];

let rows = deepSelect(table, opts.htmlRowSelector);
if (!rows.length) {
    const aria = deepSelect(table, opts.ariaRowSelector);
    rows = aria.filter(candidate => !aria.some(
        other => other !== candidate && candidate.contains(other)
    ));
}

let headers = deepSelect(table, opts.headerSelector);
if (!headers.length) {
    headers = deepSelect(table, opts.headerFallbackSelector);
}

return {
    headers: headers.map(header => header.textContent || ''),
    rows: rows.map(row => {
        const attrs = {};
        for (const name of opts.keyAttrs) {
            const value = row.getAttribute(name);
            if (value) {
                attrs[name] = value;
            }
        }
        const recordEls = [row].concat(deepSelect(row, opts.recordSelector)).map(element => {
            const elementAttrs = {};
            for (const name of opts.idAttrs) {
                const value = element.getAttribute(name);
                if (value) {
                    elementAttrs[name] = value;
                }
            }
            return {attrs: elementAttrs, href: element.getAttribute('href') || ''};
        });
        return {
            cells: deepSelect(row, opts.cellSelector).map(
                cell => (cell.textContent || '').trim()
            ),
            text: (row.textContent || '').trim(),
            visible: isVisibleNode(row),
            attrs: attrs,
            recordEls: recordEls,
            links: deepSelect(row, 'a[href]').map(link => link.getAttribute('href') || ''),
        };
    }),
};
"""
)

# Encabezados a nivel documento: Lightning a veces renderiza los encabezados
# fuera de la grilla (misma captura materializada, raíz = documento).
DOCUMENT_HEADERS_SCRIPT = (
    _DEEP_SELECT_FN
    + """
const selector = arguments[0];
const fallback = arguments[1];
let headers = deepSelect(document, selector);
if (!headers.length) {
    headers = deepSelect(document, fallback);
}
return headers.map(header => header.textContent || '');
"""
)


@dataclass(frozen=True)
class VisibleLead:
    lead_id: str
    created_at: str
    grid_position: int = 0
    status: str = "SIN_GESTION"
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RowFragment:
    """Parte renderizada de una fila, sin usar datos personales como identidad."""

    row_key: str
    sequence_position: int
    owner_found: bool
    lead_id: str = ""
    created_at: str = ""
    status: str = "SIN_GESTION"
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FragmentMergeResult:
    leads: list[VisibleLead]
    owner_without_id: int
    unstable_or_ambiguous_rows: int


def _materialize_fragment_group(fragments: list[RowFragment]) -> VisibleLead | None:
    if not any(fragment.owner_found for fragment in fragments):
        return None
    lead_ids = {fragment.lead_id for fragment in fragments if fragment.lead_id}
    if len(lead_ids) != 1:
        return None
    details: dict[str, str] = {}
    for fragment in fragments:
        details.update({key: value for key, value in fragment.details.items() if value})
    first = fragments[0]
    return VisibleLead(
        lead_id=lead_ids.pop(),
        created_at=next((fragment.created_at for fragment in fragments if fragment.created_at), ""),
        grid_position=min(
            (fragment.sequence_position for fragment in fragments if fragment.sequence_position > 0),
            default=first.sequence_position,
        ),
        status=next((fragment.status for fragment in fragments if fragment.status), first.status),
        details=details,
    )


def merge_row_fragments(passes: list[list[RowFragment]]) -> FragmentMergeResult:
    """Une solo fragmentos con clave y secuencia estables; ante duda falla cerrado."""

    grouped: dict[str, list[RowFragment]] = {}
    ambiguous_keys: set[str] = set()
    direct_leads: list[VisibleLead] = []
    keyless_owner_without_id = 0
    unstable_rows = 0
    reference_sequence: tuple[str, ...] | None = None

    for fragments in passes:
        keys = [fragment.row_key for fragment in fragments if fragment.row_key]
        duplicate_counts = {key: count for key, count in Counter(keys).items() if count > 1}
        ambiguous_keys.update(duplicate_counts)
        unstable_rows += sum(duplicate_counts.values())

        if fragments and len(keys) == len(fragments) and not duplicate_counts:
            sequence = tuple(keys)
            if reference_sequence is None:
                reference_sequence = sequence
            elif sequence != reference_sequence:
                ambiguous_keys.update(reference_sequence)
                ambiguous_keys.update(sequence)
                unstable_rows = max(unstable_rows, len(reference_sequence), len(sequence))

        for fragment in fragments:
            if fragment.owner_found and fragment.lead_id:
                direct_lead = _materialize_fragment_group([fragment])
                if direct_lead is not None:
                    direct_leads.append(direct_lead)
            if fragment.row_key:
                grouped.setdefault(fragment.row_key, []).append(fragment)
            elif not (fragment.owner_found and fragment.lead_id):
                unstable_rows += 1
                if fragment.owner_found:
                    keyless_owner_without_id += 1

    merged_leads = list(direct_leads)
    owner_without_id_keys: set[str] = set()
    for row_key, fragments in grouped.items():
        if row_key in ambiguous_keys:
            if any(fragment.owner_found for fragment in fragments):
                owner_without_id_keys.add(row_key)
            continue
        lead_ids = {fragment.lead_id for fragment in fragments if fragment.lead_id}
        if len(lead_ids) > 1:
            unstable_rows += 1
            if any(fragment.owner_found for fragment in fragments):
                owner_without_id_keys.add(row_key)
            continue
        merged = _materialize_fragment_group(fragments)
        if merged is None:
            if any(fragment.owner_found for fragment in fragments):
                owner_without_id_keys.add(row_key)
            continue
        merged_leads.append(merged)

    return FragmentMergeResult(
        leads=merge_visible_leads(merged_leads),
        owner_without_id=keyless_owner_without_id + len(owner_without_id_keys),
        unstable_or_ambiguous_rows=unstable_rows,
    )


def deduplicate_visible_leads(leads: list[VisibleLead]) -> list[VisibleLead]:
    """Elimina representaciones DOM repetidas sin descartar filas sin ID."""
    seen_lead_ids = set()
    unique_leads = []
    for lead in leads:
        if lead.lead_id and lead.lead_id in seen_lead_ids:
            continue
        unique_leads.append(lead)
        if lead.lead_id:
            seen_lead_ids.add(lead.lead_id)
    return unique_leads


def merge_visible_leads(leads: list[VisibleLead]) -> list[VisibleLead]:
    merged: dict[str, VisibleLead] = {}
    for lead in leads:
        previous = merged.get(lead.lead_id)
        if previous is None:
            merged[lead.lead_id] = lead
            continue
        details = {**previous.details, **{key: value for key, value in lead.details.items() if value}}
        merged[lead.lead_id] = VisibleLead(
            lead.lead_id, previous.created_at or lead.created_at, previous.grid_position, previous.status, details
        )
    return list(merged.values())


def scroll_table_right(driver, table_element, reset: bool = False) -> bool:
    result = driver.execute_script(HORIZONTAL_SCROLL_SCRIPT, table_element, reset)
    return bool(result.get("moved"))


def scroll_table_down(driver, table_element) -> bool:
    result = driver.execute_script(VERTICAL_SCROLL_SCRIPT, table_element)
    return bool(result.get("moved"))


class ReportScanError(RuntimeError):
    """El scan de la bandeja agotó sus reintentos por elementos/frames muertos.

    ``scan_attempts`` y ``cause_type`` viajan hacia ``bandeja_error`` para
    distinguir un stale persistente de un fallo de la página.
    """

    def __init__(self, cause: BaseException, attempts: int):
        super().__init__(f"scan falló tras {attempts} intentos: {type(cause).__name__}")
        self.cause = cause
        self.scan_attempts = attempts
        self.cause_type = type(cause).__name__


# Fallos de serialización de Edge 158: elementos o frames que mueren entre
# llamadas. La página sigue sana — amerita reintento, no error inmediato.
STALE_SCAN_EXCEPTIONS = (StaleElementReferenceException, NoSuchFrameException)
SCAN_RETRY_ATTEMPTS = 3
SCAN_RETRY_DELAY_SECONDS = 0.8


def _run_scan_with_retries(scan, attempts: int = SCAN_RETRY_ATTEMPTS):
    """Reintenta el scan ante elementos/frames muertos; agota → ReportScanError."""
    for attempt in range(1, attempts + 1):
        try:
            return scan()
        except ReportEmptyError:
            raise
        except STALE_SCAN_EXCEPTIONS as error:
            if attempt == attempts:
                raise ReportScanError(error, attempts) from error
            time.sleep(SCAN_RETRY_DELAY_SECONDS)


def read_full_report(
    driver,
    timeout_seconds: int,
    record_object_api_name: str,
    field_aliases: dict[str, list[str]],
    diagnostics: list[dict[str, object]],
    max_vertical_passes: int = 80,
    max_horizontal_passes: int = 20,
    unassigned_owner: str = UNASSIGNED_OWNER,
) -> tuple[int, list[VisibleLead]]:
    """Recorre la bandeja con reintento acotado ante re-render de Lightning."""

    def scan():
        return _read_full_report_scan(
            driver,
            timeout_seconds,
            record_object_api_name,
            field_aliases,
            diagnostics,
            max_vertical_passes,
            max_horizontal_passes,
            unassigned_owner,
        )

    try:
        return _run_scan_with_retries(scan)
    except ReportScanError as error:
        if diagnostics is not None:
            diagnostics.append({"scan_attempts": error.scan_attempts, "scan_error": error.cause_type})
        raise


def _read_full_report_scan(
    driver,
    timeout_seconds: int,
    record_object_api_name: str,
    field_aliases: dict[str, list[str]],
    diagnostics: list[dict[str, object]],
    max_vertical_passes: int,
    max_horizontal_passes: int,
    unassigned_owner: str,
) -> tuple[int, list[VisibleLead]]:
    """Recorre la bandeja de arriba hacia abajo y de izquierda a derecha, sin abrir Leads.

    Con ``max_vertical_passes=1`` funciona como lectura rápida: solo las filas ya
    cargadas, recorriendo las columnas horizontalmente.
    """
    collected: list[VisibleLead] = []
    total_rows_seen = 0
    stale_passes = 0
    try:
        for _ in range(max_vertical_passes):
            table = find_report_table(driver, timeout_seconds)
            scroll_table_right(driver, table, reset=True)
            known_ids = {lead.lead_id for lead in collected}
            horizontal_fragments: list[list[RowFragment]] = []
            for _ in range(max_horizontal_passes):
                table = find_report_table(driver, timeout_seconds)
                visible_rows, fragments = capture_visible_row_fragments(
                    driver,
                    table,
                    record_object_api_name,
                    field_aliases,
                    diagnostics,
                    unassigned_owner,
                )
                total_rows_seen = max(total_rows_seen, visible_rows)
                horizontal_fragments.append(fragments)
                table = find_report_table(driver, timeout_seconds)
                if not scroll_table_right(driver, table, reset=False):
                    break
            merge_result = merge_row_fragments(horizontal_fragments)
            collected.extend(merge_result.leads)
            diagnostics.append(
                {
                    "owner_without_id": merge_result.owner_without_id,
                    "unstable_or_ambiguous_rows": merge_result.unstable_or_ambiguous_rows,
                }
            )
            new_ids = {lead.lead_id for lead in collected} - known_ids
            table = find_report_table(driver, timeout_seconds)
            moved = scroll_table_down(driver, table)
            # El scroll del visor puede "mover" indefinidamente en el fondo
            # (wrappers anidados que se re-renderizan y recuperan rango):
            # dos pasadas sin leads nuevos bastan para dar por leído todo.
            stale_passes = 0 if new_ids else stale_passes + 1
            if (not moved and not new_ids) or stale_passes >= 2:
                break
            if moved:
                # Lightning re-renderiza las filas de forma asíncrona tras el
                # scroll: sin la espera la próxima captura lee el DOM viejo y
                # el corte por "sin novedad" dispara en falso a mitad de lista.
                time.sleep(VERTICAL_SETTLE_SECONDS)
    except ReportEmptyError:
        pass
    return total_rows_seen, merge_visible_leads(collected)


# Espera breve tras cada pasada horizontal: Lightning re-renderiza las
# columnas de forma asíncrona y sin ella la siguiente captura lee el DOM viejo.
HORIZONTAL_SETTLE_SECONDS = 0.4
# Ídem tras cada scroll vertical del barrido completo: la virtualización de
# filas tarda más que la de columnas (verificado en vivo: ~1 s por pasada).
VERTICAL_SETTLE_SECONDS = 1.0


def _viewport_width(driver) -> int | None:
    try:
        width = driver.execute_script("return window.innerWidth")
    except (WebDriverException, AttributeError):
        return None
    return width if isinstance(width, (int, float)) else None


def read_report_horizontal(
    driver,
    timeout_seconds: int,
    record_object_api_name: str = DEFAULT_RECORD_OBJECT_API_NAME,
    field_aliases: dict[str, list[str]] | None = None,
    diagnostics: list[dict[str, object]] | None = None,
    unassigned_owner: str = UNASSIGNED_OWNER,
    max_horizontal_passes: int = 20,
) -> tuple[int, list[VisibleLead]]:
    """Barrido horizontal con reintento acotado ante re-render de Lightning."""

    def scan():
        return _read_report_horizontal_scan(
            driver,
            timeout_seconds,
            record_object_api_name,
            field_aliases,
            diagnostics,
            unassigned_owner,
            max_horizontal_passes,
        )

    try:
        return _run_scan_with_retries(scan)
    except ReportScanError as error:
        if diagnostics is not None:
            diagnostics.append({"scan_attempts": error.scan_attempts, "scan_error": error.cause_type})
        raise


def _read_report_horizontal_scan(
    driver,
    timeout_seconds: int,
    record_object_api_name: str,
    field_aliases: dict[str, list[str]] | None,
    diagnostics: list[dict[str, object]] | None,
    unassigned_owner: str,
    max_horizontal_passes: int,
) -> tuple[int, list[VisibleLead]]:
    """Barrido horizontal acotado del reporte, sin scroll vertical.

    Recorre las columnas de izquierda a derecha uniendo los fragmentos de
    cada fila por su identidad estructural: propietario, detalles e
    identidad del Lead no tienen que coexistir en un mismo viewport (el
    caso de la bandeja AR ancha donde ``Lead ID`` quedaba virtualizado).
    La grilla vuelve al extremo izquierdo al terminar.
    """
    try:
        table = find_report_table(driver, timeout_seconds)
    except ReportEmptyError:
        return 0, []
    viewport_width = _viewport_width(driver)
    scroll_table_right(driver, table, reset=True)
    horizontal_fragments: list[list[RowFragment]] = []
    total_rows_seen = 0
    for _ in range(max_horizontal_passes):
        table = find_report_table(driver, timeout_seconds)
        visible_rows, fragments = capture_visible_row_fragments(
            driver,
            table,
            record_object_api_name,
            field_aliases,
            diagnostics,
            unassigned_owner,
        )
        total_rows_seen = max(total_rows_seen, visible_rows)
        horizontal_fragments.append(fragments)
        if not scroll_table_right(driver, table, reset=False):
            break
        time.sleep(HORIZONTAL_SETTLE_SECONDS)
    try:
        table = find_report_table(driver, timeout_seconds)
        scroll_table_right(driver, table, reset=True)
    except (WebDriverException, TimeoutException, ReportEmptyError):
        pass
    merge_result = merge_row_fragments(horizontal_fragments)
    if diagnostics is not None:
        diagnostics.append(
            {
                "horizontal_passes": len(horizontal_fragments),
                "viewport_width": viewport_width,
                "owner_without_id": merge_result.owner_without_id,
                "unstable_or_ambiguous_rows": merge_result.unstable_or_ambiguous_rows,
            }
        )
    return total_rows_seen, merge_result.leads


def normalize_label(value: str) -> str:
    return " ".join(str(value or "").lower().translate(str.maketrans("áéíóúüñ", "aeiouun")).split())


def find_header_index(headers: list[str], expected_header: str) -> int | None:
    normalized = [normalize_label(header) for header in headers]
    expected = normalize_label(expected_header)
    try:
        return normalized.index(expected)
    except ValueError:
        pass
    # Los encabezados de Lightning empiezan con el nombre de la columna y pueden
    # continuar ("Fecha de creación por el cliente"): se acepta el prefijo.
    if len(expected) >= MIN_HEADER_PREFIX_LENGTH:
        return next((index for index, header in enumerate(normalized) if header.startswith(expected)), None)
    return None


def find_owner_header_index(headers: list[str]) -> int | None:
    for header in OWNER_HEADER_ALIASES:
        index = find_header_index(headers, header)
        if index is not None:
            return index
    return None


def resolve_field_indexes(headers: list[str], field_aliases: dict[str, list[str]]) -> dict[str, int | None]:
    return {
        field_name: next(
            (index for alias in aliases if (index := find_header_index(headers, alias)) is not None),
            None,
        )
        for field_name, aliases in field_aliases.items()
    }


def extract_row_details(values: list[str], field_indexes: dict[str, int | None]) -> dict[str, str]:
    return {
        field_name: values[index].strip() if index is not None and index < len(values) else ""
        for field_name, index in field_indexes.items()
    }


def unmapped_columns(headers: list[str], values: list[str], field_indexes: dict[str, int | None]) -> dict[str, str]:
    """Conserva toda columna leída de la bandeja aunque no tenga alias configurado."""
    mapped = {index for index in field_indexes.values() if index is not None}
    columns = {}
    for index, value in enumerate(values):
        if index in mapped or not str(value or "").strip():
            continue
        label = headers[index] if index < len(headers) and headers[index] else f"Columna {index + 1}"
        columns[f"col:{label}"] = str(value).strip()
    return columns


def is_unassigned_owner(value: str, unassigned_owner: str = UNASSIGNED_OWNER) -> bool:
    compact = re.sub(r"\s+", "", str(unassigned_owner or "")).casefold()
    return re.sub(r"\s+", "", str(value or "")).casefold() == compact


def is_visible_element(element) -> bool:
    visibility_check = getattr(element, "is_displayed", None)
    if visibility_check is None:
        return True
    try:
        return bool(visibility_check())
    except WebDriverException:
        return False


def row_has_unassigned_owner(values: list[str], row_text: str, unassigned_owner: str = UNASSIGNED_OWNER) -> bool:
    if any(is_unassigned_owner(value, unassigned_owner) for value in values):
        return True
    return any(is_unassigned_owner(line, unassigned_owner) for line in str(row_text or "").splitlines())


def find_elements(driver, root, selector: str):
    """Busca elementos sin mutar el DOM, incluyendo Shadow DOM abierto cuando existe."""
    if hasattr(driver, "execute_script"):
        script_root = None if root is driver else root
        return driver.execute_script(DEEP_SELECTOR_SCRIPT, script_root, selector)
    return root.find_elements(By.CSS_SELECTOR, selector)


def find_report_rows(driver, table_element):
    """Prioriza filas HTML y elimina contenedores ARIA que duplican registros."""
    html_rows = find_elements(driver, table_element, HTML_ROW_SELECTOR)
    if html_rows:
        return html_rows

    aria_rows = find_elements(driver, table_element, ARIA_ROW_SELECTOR)
    if hasattr(driver, "execute_script") and aria_rows:
        try:
            return driver.execute_script(LEAF_ROWS_SCRIPT, aria_rows)
        except WebDriverException:
            pass
    return aria_rows


def record_route_pattern(record_object_api_name: str) -> re.Pattern:
    object_name = re.escape(record_object_api_name or DEFAULT_RECORD_OBJECT_API_NAME)
    return re.compile(
        rf"/{object_name}/([A-Za-z0-9]{{15}}(?:[A-Za-z0-9]{{3}})?)(?:/view|[/?#]|$)",
        re.IGNORECASE,
    )


ANY_RECORD_ROUTE_PATTERN = re.compile(
    r"/(?:lightning/r/)?(?P<object>[A-Za-z0-9_]+)/"
    r"(?P<record_id>[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)(?:/view|[/?#]|$)",
    re.IGNORECASE,
)


def record_attribute_elements(row_element, driver=None) -> list:
    search_driver = driver or row_element
    descendants = find_elements(search_driver, row_element, RECORD_ATTRIBUTE_SELECTOR)
    elements = [row_element]
    elements.extend(element for element in descendants if element is not row_element)
    return elements


def element_routes_to_other_object(element, record_object_api_name: str) -> bool:
    match = ANY_RECORD_ROUTE_PATTERN.search(element.get_attribute("href") or "")
    if not match:
        return False
    expected = record_object_api_name or DEFAULT_RECORD_OBJECT_API_NAME
    return match.group("object").casefold() != expected.casefold()


def extract_row_key(row_element, driver=None) -> str:
    """Resuelve solo identidad estructural; nunca usa nombre, correo ni texto de celdas."""

    for attribute_name in (*LEAD_ID_ATTRIBUTE_NAMES, *ROW_POSITION_ATTRIBUTE_NAMES):
        value = str(row_element.get_attribute(attribute_name) or "").strip()
        if value:
            return f"{attribute_name}:{value}"
    for element in record_attribute_elements(row_element, driver)[1:]:
        for attribute_name in LEAD_ID_ATTRIBUTE_NAMES:
            value = str(element.get_attribute(attribute_name) or "").strip()
            if value:
                return f"{attribute_name}:{value}"
    return ""


def extract_lead_id(
    row_element,
    driver=None,
    record_object_api_name: str = DEFAULT_RECORD_OBJECT_API_NAME,
) -> str:
    search_driver = driver or row_element
    route_pattern = record_route_pattern(record_object_api_name)

    for link in find_elements(search_driver, row_element, "a[href]"):
        match = route_pattern.search(link.get_attribute("href") or "")
        if match:
            return match.group(1)

    for element in record_attribute_elements(row_element, driver):
        if element_routes_to_other_object(element, record_object_api_name):
            continue
        for attribute_name in LEAD_ID_ATTRIBUTE_NAMES:
            match = SALESFORCE_ID_PATTERN.search(element.get_attribute(attribute_name) or "")
            if match:
                return match.group(1)
    return ""


def lead_id_from_values(values: list[str], lead_id_index: int | None) -> str:
    candidates = [values[lead_id_index]] if lead_id_index is not None and lead_id_index < len(values) else values
    for value in candidates:
        compact = re.sub(r"\s+", "", str(value or ""))
        if re.fullmatch(r"[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?", compact):
            return compact
    return ""


def row_diagnostics(row_element, owner_found: bool, lead_id_found: bool) -> dict[str, object]:
    """Metadatos por fila para diagnóstico local; nunca incluye valores de celdas."""
    return {
        "cell_count": len(row_values(row_element)),
        "text_length": len(str(row_element.text or "")),
        "owner_found": owner_found,
        "lead_id_found": lead_id_found,
    }


def row_values(row_element, driver=None) -> list[str]:
    search_driver = driver or row_element
    cells = find_elements(search_driver, row_element, ROW_CELL_SELECTOR)
    return [cell.text.strip() for cell in cells]


def clean_header_text(text: str) -> str:
    """Quita el rótulo del menú de columna ("Acciones de columna") que Lightning
    concatena al texto visible del encabezado."""
    return HEADER_ACTION_TEXT_PATTERN.sub("", str(text or "")).strip()


def header_labels(table_element, driver=None) -> list[str]:
    search_driver = driver or table_element
    headers = find_elements(search_driver, table_element, HEADER_SELECTOR)
    if not headers:
        headers = find_elements(search_driver, table_element, HEADER_FALLBACK_SELECTOR)
    labels = []
    for header in headers:
        label = clean_header_text(header.text)
        if label:
            labels.append(label)
    return labels


def report_header_labels(table_element, driver) -> list[str]:
    """Usa los encabezados de la grilla o, si Lightning los separa, los del reporte visible."""
    labels = header_labels(table_element, driver)
    if labels:
        return labels
    return header_labels(driver, driver)


def column_offset(headers: list[str], values: list[str], unassigned_owner: str = UNASSIGNED_OWNER) -> int:
    """Alinea celdas con encabezados usando la columna de propietario como referencia."""
    owner_header = find_owner_header_index(headers)
    owner_cell = next(
        (index for index, value in enumerate(values) if is_unassigned_owner(value, unassigned_owner)),
        None,
    )
    if owner_header is None or owner_cell is None:
        return max(len(values) - len(headers), 0) if headers else 0
    return owner_cell - owner_header


def aligned_values(values: list[str], offset: int, header_count: int) -> list[str]:
    aligned = values[offset:] if offset > 0 else [""] * (-offset) + values
    return aligned[:header_count] if header_count else aligned


def extract_created_at(values: list[str], date_index: int | None) -> str:
    if date_index is not None and len(values) > date_index:
        return values[date_index]
    for value in values:
        match = DATE_VALUE_PATTERN.search(value)
        if match:
            return match.group(0)
    return ""


def report_structure_summary(driver) -> list[dict[str, object]]:
    """Devuelve metadatos estructurales sin leer valores de filas ni encabezados."""
    summary = []
    for table in find_elements(driver, driver, REPORT_CANDIDATE_SELECTOR):
        headers = header_labels(table, driver)
        rows = find_report_rows(driver, table)
        cell_counts = [len(find_elements(driver, row, ROW_CELL_SELECTOR)) for row in rows]
        summary.append(
            {
                "tag": table.tag_name,
                "role": table.get_attribute("role") or "",
                "header_count": len(headers),
                "owner_header_found": find_owner_header_index(headers) is not None,
                "row_count": len(rows),
                "rows_with_cells": sum(count > 0 for count in cell_counts),
                "max_cell_count": max(cell_counts, default=0),
            }
        )
    return summary


def report_accessibility_summary(driver) -> dict[str, object]:
    """Inspecciona contextos DOM sin extraer textos, celdas ni identificadores."""
    main_structure = report_structure_summary(driver)
    frames = driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
    frame_summaries = []

    if not hasattr(driver, "switch_to"):
        return {
            "main_structure": main_structure,
            "frame_count": len(frames),
            "frames": frame_summaries,
        }

    for index in range(len(frames)):
        try:
            driver.switch_to.default_content()
            current_frames = driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
            driver.switch_to.frame(current_frames[index])
            frame_summaries.append(
                {
                    "index": index,
                    "accessible": True,
                    "structure": report_structure_summary(driver),
                }
            )
        except WebDriverException:
            frame_summaries.append({"index": index, "accessible": False, "structure": []})
        finally:
            driver.switch_to.default_content()

    return {
        "main_structure": main_structure,
        "frame_count": len(frames),
        "frames": frame_summaries,
    }


def max_row_cell_count(driver, rows: list, sample: int = 30) -> int:
    """Celdas de la fila más densa: distingue la grilla de datos de la de índice
    '#' que Lightning renderiza en paralelo con la misma cantidad de filas."""
    return max(
        (len(find_elements(driver, row, ROW_CELL_SELECTOR)) for row in rows[:sample]),
        default=0,
    )


def select_report_table(driver, require_owner_header: bool):
    ranked_candidates = []
    for table in find_elements(driver, driver, REPORT_CANDIDATE_SELECTOR):
        try:
            headers = header_labels(table, driver)
            owner_header_found = find_owner_header_index(headers) is not None
            if require_owner_header and not owner_header_found:
                continue
            rows = find_report_rows(driver, table)
            if not owner_header_found and not rows:
                continue
            ranked_candidates.append((max_row_cell_count(driver, rows), len(rows), table))
        except WebDriverException:
            # Un candidato que muere al leerlo (re-render de Lightning en Edge
            # 158) no frena a los demás: se descarta y se sigue.
            continue
    if not ranked_candidates:
        return None
    return max(ranked_candidates, key=lambda candidate: (candidate[0], candidate[1]))[2]


class ReportEmptyError(RuntimeError):
    """El reporte terminó de cargar y declaró "sin resultados" (0 registros)."""


# Textos que Lightning muestra cuando el reporte cargó con 0 registros: la
# grilla nunca se renderiza (el contenido vive dentro del iframe del visor de
# reportes), así que esperarla hasta el timeout solo quema el tiempo de ciclo
# y reporta un error opaco.
EMPTY_REPORT_MARKERS = (
    "sin resultados",
    "no se devolvio ningun registro",
    "no results found",
    "no records returned",
)

EMPTY_REPORT_TEXT_SCRIPT = "return document.body ? document.body.innerText : ''"


def _context_reports_empty(driver) -> bool:
    """El documento actual (página o iframe) muestra el estado "sin resultados"."""
    try:
        text = driver.execute_script(EMPTY_REPORT_TEXT_SCRIPT)
    except (WebDriverException, AttributeError):
        return False
    normalized = normalize_label(text)
    return any(marker in normalized for marker in EMPTY_REPORT_MARKERS)


def _raise_if_report_empty(driver, frame_count: int) -> None:
    """Detecta el reporte vacío en la página y en sus iframes (mismo origen)."""
    try:
        driver.switch_to.default_content()
    except (WebDriverException, AttributeError):
        return
    if _context_reports_empty(driver):
        raise ReportEmptyError()
    for index in range(frame_count):
        try:
            driver.switch_to.default_content()
            frames = driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
            driver.switch_to.frame(frames[index])
        except (WebDriverException, AttributeError, IndexError):
            continue
        if _context_reports_empty(driver):
            raise ReportEmptyError()


def find_report_table(driver, timeout_seconds: int):
    def table_with_owner_header(current_driver):
        current_driver.switch_to.default_content()
        table = select_report_table(current_driver, require_owner_header=True)
        if table is not None:
            return table

        frames = current_driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
        for index in range(len(frames)):
            try:
                current_driver.switch_to.default_content()
                current_frames = current_driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
                current_driver.switch_to.frame(current_frames[index])
                table = select_report_table(current_driver, require_owner_header=True)
            except WebDriverException:
                # Frame que muere al cambiar de contexto: no frena a los demás.
                continue
            if table is not None:
                return table

        for index in range(len(frames)):
            try:
                current_driver.switch_to.default_content()
                current_frames = current_driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
                current_driver.switch_to.frame(current_frames[index])
                table = select_report_table(current_driver, require_owner_header=False)
            except WebDriverException:
                continue
            if table is not None:
                return table

        current_driver.switch_to.default_content()
        table = select_report_table(current_driver, require_owner_header=False)
        if table is not None:
            return table
        # Sin grilla: si el reporte ya declaró "sin resultados" no hay nada
        # que esperar — la tabla vacía no se renderiza nunca.
        _raise_if_report_empty(current_driver, len(frames))
        current_driver.switch_to.default_content()
        return False

    return WebDriverWait(driver, timeout_seconds).until(table_with_owner_header)


def _capture_rows_payload(driver, table) -> dict | None:
    """Captura materializada de la grilla en una sola evaluación.

    Devuelve ``None`` cuando el driver no corre JavaScript (fakes de test o
    backends sin ``execute_script``): el llamador usa entonces el camino de
    elementos. Una excepción de serialización (stale en Edge 158) propaga —
    la decide el reintento del scan, no un fallback silencioso.
    """
    if not hasattr(driver, "execute_script"):
        return None
    payload = driver.execute_script(
        CAPTURE_ROWS_SCRIPT,
        table,
        {
            "htmlRowSelector": HTML_ROW_SELECTOR,
            "ariaRowSelector": ARIA_ROW_SELECTOR,
            "cellSelector": ROW_CELL_SELECTOR,
            "headerSelector": HEADER_SELECTOR,
            "headerFallbackSelector": HEADER_FALLBACK_SELECTOR,
            "keyAttrs": [*LEAD_ID_ATTRIBUTE_NAMES, *ROW_POSITION_ATTRIBUTE_NAMES],
            "idAttrs": list(LEAD_ID_ATTRIBUTE_NAMES),
            "recordSelector": RECORD_ATTRIBUTE_SELECTOR,
        },
    )
    if not isinstance(payload, dict) or "rows" not in payload:
        return None
    return payload


def _document_header_labels(driver) -> list[str]:
    """Encabezados del reporte a nivel documento (grilla separada de Lightning)."""
    try:
        texts = driver.execute_script(DOCUMENT_HEADERS_SCRIPT, HEADER_SELECTOR, HEADER_FALLBACK_SELECTOR)
    except (WebDriverException, AttributeError):
        return []
    return [label for label in (clean_header_text(text) for text in texts or []) if label]


def _payload_header_labels(driver, payload: dict) -> list[str]:
    headers = [label for label in (clean_header_text(text) for text in payload.get("headers") or []) if label]
    return headers or _document_header_labels(driver)


def _payload_row_key(row: dict) -> str:
    """Identidad estructural de una fila materializada (atributos, nunca texto)."""
    attrs = row.get("attrs") or {}
    for name in (*LEAD_ID_ATTRIBUTE_NAMES, *ROW_POSITION_ATTRIBUTE_NAMES):
        value = str(attrs.get(name) or "").strip()
        if value:
            return f"{name}:{value}"
    for element in (row.get("recordEls") or [])[1:]:
        element_attrs = element.get("attrs") or {}
        for name in LEAD_ID_ATTRIBUTE_NAMES:
            value = str(element_attrs.get(name) or "").strip()
            if value:
                return f"{name}:{value}"
    return ""


def _payload_lead_id(row: dict, record_object_api_name: str) -> str:
    """lead_id desde enlaces/atributos materializados de la fila."""
    route_pattern = record_route_pattern(record_object_api_name)
    for href in row.get("links") or []:
        match = route_pattern.search(href or "")
        if match:
            return match.group(1)

    expected = record_object_api_name or DEFAULT_RECORD_OBJECT_API_NAME
    for element in row.get("recordEls") or []:
        href_match = ANY_RECORD_ROUTE_PATTERN.search(element.get("href") or "")
        if href_match and href_match.group("object").casefold() != expected.casefold():
            continue
        element_attrs = element.get("attrs") or {}
        for name in LEAD_ID_ATTRIBUTE_NAMES:
            match = SALESFORCE_ID_PATTERN.search(element_attrs.get(name) or "")
            if match:
                return match.group(1)
    return ""


def _element_row_view(row, driver, record_object_api_name: str) -> dict:
    """Vista uniforme de una fila WebElement (camino de elementos)."""
    values = row_values(row, driver)
    return {
        "values": values,
        "text": str(row.text or ""),
        "key": extract_row_key(row, driver),
        "lead_id": extract_lead_id(row, driver, record_object_api_name),
        "cell_count": len(values),
        "text_length": len(str(row.text or "")),
    }


def _payload_row_view(row: dict, record_object_api_name: str) -> dict:
    """Vista uniforme de una fila materializada en una sola evaluación JS."""
    return {
        "values": list(row.get("cells") or []),
        "text": str(row.get("text") or ""),
        "key": _payload_row_key(row),
        "lead_id": _payload_lead_id(row, record_object_api_name),
        "cell_count": len(row.get("cells") or []),
        "text_length": len(str(row.get("text") or "")),
    }


def _fragments_from_views(
    headers: list[str],
    views: list[dict],
    field_aliases: dict[str, list[str]] | None,
    diagnostics: list[dict[str, object]] | None,
    unassigned_owner: str,
) -> tuple[int, list[RowFragment]]:
    """Core compartido: arma fragmentos desde vistas de fila (elementos o payload)."""
    date_index = find_header_index(headers, DATE_HEADER)
    field_indexes = resolve_field_indexes(headers, field_aliases or {})
    lead_id_index = field_indexes.get("lead_id")
    if diagnostics is not None:
        summary = {
            "headers": headers,
            "resolved_fields": [name for name, index in field_indexes.items() if index is not None],
        }
        diagnostics.append(summary)
    else:
        summary = None

    owner_index = find_owner_header_index(headers)
    owner_values: dict[str, int] = {}
    fragments: list[RowFragment] = []
    for grid_position, view in enumerate(views, start=1):
        raw_values = view["values"]
        owner_found = row_has_unassigned_owner(raw_values, view["text"], unassigned_owner)
        values = (
            aligned_values(raw_values, column_offset(headers, raw_values, unassigned_owner), len(headers))
            if headers
            else raw_values
        )
        if owner_index is not None and owner_index < len(values):
            owner_text = values[owner_index].strip()
            if owner_text:
                owner_values[owner_text] = owner_values.get(owner_text, 0) + 1

        lead_id = view["lead_id"]
        if not lead_id:
            lead_id = lead_id_from_values(values, lead_id_index) or lead_id_from_values(raw_values, None)
        created_at = extract_created_at(values, date_index)
        details = extract_row_details(values, field_indexes) if field_aliases else {}
        if details:
            if lead_id:
                details["lead_id"] = lead_id
            if not details.get("fecha_creacion"):
                details["fecha_creacion"] = created_at
            if owner_found and not details.get("propietario_candidato"):
                details["propietario_candidato"] = unassigned_owner
            details.update(unmapped_columns(headers, values, field_indexes))
        fragments.append(
            RowFragment(
                row_key=view["key"],
                sequence_position=grid_position,
                owner_found=owner_found,
                lead_id=lead_id,
                created_at=created_at,
                details=details,
            )
        )
        if diagnostics is not None:
            diagnostics.append(
                {
                    "cell_count": view["cell_count"],
                    "text_length": view["text_length"],
                    "owner_found": owner_found,
                    "lead_id_found": bool(lead_id),
                }
            )

    if summary is not None:
        summary["owners_seen"] = sorted(owner_values, key=owner_values.get, reverse=True)[:8]
    return len(views), fragments


def capture_visible_row_fragments(
    driver,
    table,
    record_object_api_name: str,
    field_aliases: dict[str, list[str]] | None,
    diagnostics: list[dict[str, object]] | None,
    unassigned_owner: str,
) -> tuple[int, list[RowFragment]]:
    payload = _capture_rows_payload(driver, table)
    if payload is not None:
        headers = _payload_header_labels(driver, payload)
        data_rows = [
            row
            for row in payload["rows"]
            if row.get("visible", True) and (row.get("cells") or str(row.get("text") or "").strip())
        ]
        views = [_payload_row_view(row, record_object_api_name) for row in data_rows]
    else:
        headers = report_header_labels(table, driver)
        row_elements = find_report_rows(driver, table)
        data_rows = [
            row
            for row in row_elements
            if is_visible_element(row) and (row_values(row, driver) or str(row.text or "").strip())
        ]
        views = [_element_row_view(row, driver, record_object_api_name) for row in data_rows]
    return _fragments_from_views(headers, views, field_aliases, diagnostics, unassigned_owner)


def read_visible_unassigned_leads(
    driver,
    timeout_seconds: int,
    record_object_api_name: str = DEFAULT_RECORD_OBJECT_API_NAME,
    field_aliases: dict[str, list[str]] | None = None,
    diagnostics: list[dict[str, object]] | None = None,
    unassigned_owner: str = UNASSIGNED_OWNER,
) -> tuple[int, list[VisibleLead]]:
    def scan():
        try:
            table = find_report_table(driver, timeout_seconds)
        except ReportEmptyError:
            return 0, []
        visible_rows, fragments = capture_visible_row_fragments(
            driver,
            table,
            record_object_api_name,
            field_aliases,
            diagnostics,
            unassigned_owner,
        )
        return visible_rows, merge_row_fragments([fragments]).leads

    return _run_scan_with_retries(scan)
