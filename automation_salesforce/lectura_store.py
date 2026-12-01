"""Cola y resultados de lectura de intentos de Leads, separados del cierre.

La cola activa vive en ``queues/cola_lectura_activa.json`` y se congela por
ejecución en ``queues/lectura_<run_id>.json``. Los resultados van a
``queues/cola_lectura_activa.resultado.json``.

Contrato de la cola::

    {
      "operation": "read_intentos",
      "generated_at": "...",
      "country": "argentina | colombia_mexico",
      "leads": [{"lead_id": "00Q..."}]
    }

Contrato de cada resultado::

    {"lead_id": "...", "status": "leido", "run_id": "...", "at": "...",
     "country": "...", "n_intentos": 3, "ultimo_intento": "3 INT ...",
     "field_value": "...", "elapsed_seconds": 1.2, "stage_seconds": {...}}

``field_value`` conserva el texto del campo como los snapshots de
documentación: texto de cliente solo en archivos locales, nunca en logs.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from comment_reader import INT_PATTERN, SALESFORCE_ID_PATTERN
from country_fields import normalize_country
from productivity_metrics import round_elapsed_seconds

LECTURA_QUEUE_OPERATION = "read_intentos"

# Estados de resultado del runner de lectura.
STATUS_LEIDO = "leido"
STATUS_SIN_CAMPO = "sin_campo"
STATUS_ERROR = "error"


def _validate_lectura_lead(lead: object, lead_index: int) -> dict[str, str]:
    if not isinstance(lead, dict):
        raise ValueError(f"Lead {lead_index} de la cola de lectura no es un objeto válido.")  # noqa: TRY004
    lead_id = str(lead.get("lead_id") or "").strip()
    if not SALESFORCE_ID_PATTERN.fullmatch(lead_id):
        raise ValueError(f"Lead {lead_index} tiene un Lead ID inválido.")
    return {"lead_id": lead_id}


def validate_lectura_queue(payload: object) -> list[dict[str, str]]:
    """Valida el objeto de la cola de lectura y devuelve los Leads.

    El cliente solo envía ``lead_id``; el campo a leer se resuelve en el
    runner según el país congelado en la cola.
    """
    if not isinstance(payload, dict) or payload.get("operation") != LECTURA_QUEUE_OPERATION:
        raise ValueError("La cola de lectura no declara operation='read_intentos'.")
    # El modo de país decide qué campo se lee: se valida junto con la cola.
    normalize_country(payload.get("country"))
    leads = payload.get("leads")
    if not isinstance(leads, list) or not leads:
        raise ValueError("La cola de lectura no contiene Leads.")
    seen: set[str] = set()
    validated = []
    for index, lead in enumerate(leads):
        item = _validate_lectura_lead(lead, index)
        if item["lead_id"] in seen:
            raise ValueError(f"Lead {index} duplicado en la cola de lectura.")
        seen.add(item["lead_id"])
        validated.append(item)
    return validated


def load_lectura_queue_file(queue_path: str, queue_directory: Path) -> dict[str, object]:
    """Lee y valida una cola de lectura dentro del directorio local queues."""
    allowed_directory = queue_directory.resolve()
    candidate_path = Path(queue_path).expanduser().resolve()
    if candidate_path.parent != allowed_directory:
        raise ValueError("La cola de lectura debe estar dentro del directorio local queues.")
    try:
        payload = json.loads(candidate_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"La cola de lectura no es un JSON válido: {error.msg}") from error
    return {
        "leads": validate_lectura_queue(payload),
        "run_id": str(payload.get("run_id") or "").strip(),
        "country": normalize_country(payload.get("country")),
    }


def results_path_for(queue_path: str) -> Path:
    """Mantiene los resultados junto a la cola, fuera del repositorio."""
    return Path(queue_path).expanduser().resolve().with_suffix(".resultado.json")


def count_attempts(field_text: str) -> int:
    """Cantidad de intentos documentados: el mayor ``N INT`` presente."""
    numbers = [int(match.group(1)) for match in INT_PATTERN.finditer(field_text or "")]
    return max(numbers, default=0)


def last_attempt_line(field_text: str) -> str:
    """Última línea ``N INT`` del campo, normalizada; vacía si no hay."""
    last = ""
    for line in (field_text or "").splitlines():
        if INT_PATTERN.match(line):
            last = line.strip()
    return last


def lectura_result_entry(
    lead_id: str,
    status: str,
    run_id: str,
    elapsed_seconds: float | None = None,
    stage_seconds: dict[str, float] | None = None,
    extra: dict | None = None,
) -> dict:
    """Entrada de resultado de lectura; el contenido va solo en ``extra``."""
    entry = {
        "lead_id": lead_id,
        "status": status,
        "run_id": run_id,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if extra:
        entry.update(extra)
    if elapsed_seconds is not None:
        entry["elapsed_seconds"] = round_elapsed_seconds(elapsed_seconds)
    if stage_seconds:
        entry["stage_seconds"] = {stage: round_elapsed_seconds(duration) for stage, duration in stage_seconds.items()}
    return entry


def record_result(results_path: Path, entry: dict) -> None:
    """Persiste el último estado de cada Lead; uno nuevo reemplaza al anterior."""
    results = {}
    if results_path.exists():
        try:
            for item in json.loads(results_path.read_text(encoding="utf-8")):
                results[item["lead_id"]] = item
        except (json.JSONDecodeError, KeyError, TypeError):
            results = {}
    results[entry["lead_id"]] = entry
    results_path.write_text(
        json.dumps(list(results.values()), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
