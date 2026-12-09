"""Historial persistente del monitor de bandeja (observabilidad).

Eventos append-only en JSONL por día dentro de ``ui_output/monitor_history/``:

- ``power``: encendido/apagado del monitor, ``solo_listar`` y arranques del
  servidor (un arranque tras caída también cierra el tramo anterior).
- ``cycle``: fin de cada ciclo con duración, si corría en franja real y los
  conteos por bandeja (filas vistas, sin asignar, tomados).
- ``lead``: cada resultado del ciclo (bandeja, estado, created_at y latencia
  creación→toma cuando ambas fechas existen). Sin PII.
- ``error``: ciclo fallido o bandeja caída, con clase del error y mensaje
  corto.

Reglas del contrato:

- Sin PII: solo ``lead_id``, bandeja, estados y tiempos.
- ``schema_version`` + ``origen`` {usuario, equipo, app_version} en cada
  evento: los archivos se suben tal cual a la futura BD compartida.
- Escritura best-effort: un fallo de I/O nunca interrumpe el ciclo.
- Sin purga (retención ilimitada); un archivo por día acota la lectura
  por rango de fechas ``desde``/``hasta`` (YYYY-MM-DD inclusivos).
"""

from __future__ import annotations

import json
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 1

TIPO_POWER = "power"
TIPO_CYCLE = "cycle"
TIPO_LEAD = "lead"
TIPO_ERROR = "error"

DAY_FORMAT = "%Y%m%d"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_origen(usuario: str = "", app_version: str = "") -> dict:
    """Identidad del equipo que generó el evento, para la consolidación
    multi-PC futura."""
    return {
        "usuario": str(usuario or ""),
        "equipo": socket.gethostname(),
        "app_version": str(app_version or ""),
    }


def append_event(history_dir: Path, tipo: str, *, origen: dict | None = None, **fields) -> dict | None:
    """Agrega un evento al JSONL del día. Devuelve el evento escrito o None
    si falló (best-effort: el historial nunca rompe el ciclo del monitor)."""
    try:
        at = str(fields.pop("at", "") or _utc_now())
        event = {
            "schema_version": SCHEMA_VERSION,
            "tipo": str(tipo),
            "at": at,
            "origen": dict(origen or {}),
        }
        event.update(fields)
        day = at[:10].replace("-", "")
        path = Path(history_dir) / f"monitor_{day}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event
    except Exception:  # noqa: BLE001 — best-effort por contrato
        return None


def registrar_alerta(
    history_dir: Path,
    codigo: str,
    estado: str,
    *,
    origen: dict | None = None,
    duracion_s: float | None = None,
) -> dict | None:
    """Evento `alerta` del historial: activación o resolución, sin datos
    personales del lead — solo código, estado y duración opcional."""
    fields = {"codigo": str(codigo), "estado": str(estado)}
    if duracion_s is not None:
        fields["duracion_s"] = float(duracion_s)
    return append_event(history_dir, "alerta", origen=origen, **fields)


def _day_key(name: str) -> str:
    return name[len("monitor_") : -len(".jsonl")]


def iter_events(history_dir: Path, desde: str = "", hasta: str = "") -> Iterator[dict]:
    """Eventos del rango [desde, hasta] en YYYY-MM-DD (inclusivos), en orden
    de archivo. Líneas rotas se omiten."""
    directory = Path(history_dir)
    if not directory.is_dir():
        return
    desde_key = desde.replace("-", "") if desde else ""
    hasta_key = hasta.replace("-", "") if hasta else "99999999"
    for path in sorted(directory.glob("monitor_*.jsonl")):
        day = _day_key(path.name)
        if day < desde_key or day > hasta_key:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict):
                yield event


def _parse_at(event: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(event.get("at") or ""))
    except ValueError:
        return None


def _power_spans(powers: list[dict], now: datetime) -> list[tuple[datetime, datetime]]:
    """Tramos ``estado == "on"`` como (inicio, fin). Un arranque nuevo
    también cierra el tramo anterior (el server cayó entre medio)."""
    spans: list[tuple[datetime, datetime]] = []
    on_since: datetime | None = None
    for p in powers:
        at = _parse_at(p)
        if at is None:
            continue
        if p.get("estado") == "on":
            if on_since is not None:
                spans.append((on_since, at))  # arranque nuevo cierra el tramo previo
            on_since = at
        else:
            if on_since is not None:
                spans.append((on_since, at))
                on_since = None
    if on_since is not None:
        spans.append((on_since, now))
    return [(a, b) for a, b in spans if b > a]


def _franja_uptime_seconds(cycles: list[dict], interval_seconds: float) -> float:
    """Tramos de ciclos reales consecutivos (gap ≤ 2×intervalo) con
    ``en_franja``: primera→última marca + un intervalo por tramo."""
    real_marks = sorted(
        at
        for at in (_parse_at(c) for c in cycles if c.get("en_franja"))
        if at is not None
    )
    total = 0.0
    stretch_start: datetime | None = None
    last: datetime | None = None
    for at in real_marks:
        if last is None or (at - last).total_seconds() > 2 * interval_seconds:
            if stretch_start is not None and last is not None:
                total += (last - stretch_start).total_seconds() + interval_seconds
            stretch_start = at
        last = at
    if stretch_start is not None and last is not None:
        total += (last - stretch_start).total_seconds() + interval_seconds
    return total


def _percentile(nums: list[float], pct: float) -> float | None:
    if not nums:
        return None
    a = sorted(nums)
    idx = min(len(a) - 1, max(0, int(round((pct / 100) * (len(a) - 1)))))
    return round(a[idx], 1)


def aggregate(
    history_dir: Path,
    desde: str = "",
    hasta: str = "",
    interval_seconds: float = 120,
) -> dict:
    """Agregados del rango para ``/api/monitor/historial``. Todo se calcula
    acá para no mandar miles de ciclos crudos al navegador."""
    powers: list[dict] = []
    cycles: list[dict] = []
    leads: list[dict] = []
    errors: list[dict] = []
    for event in iter_events(history_dir, desde, hasta):
        tipo = event.get("tipo")
        if tipo == TIPO_POWER:
            powers.append(event)
        elif tipo == TIPO_CYCLE:
            cycles.append(event)
        elif tipo == TIPO_LEAD:
            leads.append(event)
        elif tipo == TIPO_ERROR:
            errors.append(event)

    now = datetime.now(timezone.utc)

    cycles_ok = [c for c in cycles if c.get("ok")]
    cycles_err = [c for c in cycles if not c.get("ok")]
    por_estado: dict[str, int] = {}
    latencias: list[float] = []
    heatmap: dict[str, dict[str, int]] = {}
    por_bandeja: dict[str, int] = {}
    tomados = 0
    for lead in leads:
        status = str(lead.get("status") or "?")
        por_estado[status] = por_estado.get(status, 0) + 1
        bandeja = str(lead.get("bandeja") or "?")
        por_bandeja[bandeja] = por_bandeja.get(bandeja, 0) + 1
        if status == "tomado":
            tomados += 1
        if isinstance(lead.get("latencia_s"), (int, float)):
            latencias.append(float(lead["latencia_s"]))
        created = _parse_at({"at": lead.get("created_at")}) if lead.get("created_at") else None
        base = created or _parse_at(lead)
        if base is not None:
            key = f"{base.weekday()}:{base.hour:02d}"
            cell = heatmap.setdefault(key, {"entrantes": 0, "tomados": 0})
            cell["entrantes"] += 1
            if status == "tomado":
                cell["tomados"] += 1

    errores_por_tipo: dict[str, int] = {}
    ultimos: list[dict] = []
    for e in errors:
        tipo_error = str(e.get("clase") or e.get("error") or "?")
        errores_por_tipo[tipo_error] = errores_por_tipo.get(tipo_error, 0) + 1
        ultimos.append(
            {
                "at": e.get("at"),
                "clase": tipo_error,
                "bandeja": e.get("bandeja") or "",
                "mensaje": str(e.get("mensaje") or "")[:200],
            }
        )
    ultimos = ultimos[-20:]

    spans = _power_spans(sorted(powers, key=lambda p: str(p.get("at") or "")), now)
    uptime_s = sum((fin - ini).total_seconds() for ini, fin in spans)
    franja_s = _franja_uptime_seconds(cycles_ok, interval_seconds)

    # Desglose por día para el timeline de disponibilidad.
    dias: dict[str, dict] = {}

    def _day(day: str) -> dict:
        return dias.setdefault(
            day, {"uptime_s": 0.0, "ciclos_ok": 0, "ciclos_error": 0, "tomados": 0, "errores": 0}
        )

    for ini, fin in spans:
        cursor = ini
        while cursor < fin:
            day_end = cursor.replace(hour=23, minute=59, second=59, microsecond=999999)
            chunk_end = min(day_end, fin)
            _day(cursor.date().isoformat())["uptime_s"] += max(
                0.0, (chunk_end - cursor).total_seconds()
            )
            cursor = chunk_end.replace(microsecond=0) + timedelta(seconds=1)
    for c in cycles:
        at = _parse_at(c)
        if at is None:
            continue
        bucket = _day(at.date().isoformat())
        if c.get("ok"):
            bucket["ciclos_ok"] += 1
        else:
            bucket["ciclos_error"] += 1
    for lead in leads:
        at = _parse_at(lead)
        if at is not None and lead.get("status") == "tomado":
            _day(at.date().isoformat())["tomados"] += 1
    for e in errors:
        at = _parse_at(e)
        if at is not None:
            _day(at.date().isoformat())["errores"] += 1
    for day in dias.values():
        day["uptime_s"] = round(day["uptime_s"], 1)

    return {
        "desde": desde,
        "hasta": hasta,
        "generado_at": now.isoformat(timespec="seconds"),
        "eventos": {"power": len(powers), "cycle": len(cycles), "lead": len(leads), "error": len(errors)},
        "uptime_seconds": round(uptime_s, 1),
        "uptime_franja_seconds": round(franja_s, 1),
        "ciclos": {"ok": len(cycles_ok), "error": len(cycles_err)},
        "leads": {
            "total": len(leads),
            "tomados": tomados,
            "por_estado": por_estado,
            "por_bandeja": por_bandeja,
        },
        "latencia_s": {"mediana": _percentile(latencias, 50), "p90": _percentile(latencias, 90), "n": len(latencias)},
        "heatmap": heatmap,
        "errores": {"por_tipo": errores_por_tipo, "ultimos": ultimos},
        "dias": dias,
    }
