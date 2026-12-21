"""Servidor local mínimo para que la UI dispare el bot sin usar la terminal.

Escucha solo en ``127.0.0.1`` y exige un token aleatorio por sesión que la UI
lee de ``ui_output/bot_session.json`` con el permiso de carpeta que ya tiene.
Solo permite lanzar el runner de la cola activa: no ejecuta comandos
arbitrarios. Todo queda en la máquina local.
"""

from __future__ import annotations

import base64
import json
import os
import queue as queue_module
import re
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from selenium.common.exceptions import WebDriverException

from agent_browser import command_available as agent_browser_available
from browser_factory import (
    BrowserAttachError,
    evaluar_calentamiento,
    close_stuck_debugger_targets,
    create_driver,
    debugger_http_ready,
    debugger_is_listening,
    debugger_tab_targets,
    detect_browser,
    is_driver_wedge,
    launch_persistent_browser,
    open_missing_tabs,
    release_driver,
    wait_for_debugger,
    wait_for_restored_tabs,
)
from closure_store import validate_close_queue
from country_fields import normalize_country
from lectura_store import validate_lectura_queue
import apertura_store
from apertura import CLASIF_NO_HABIL, classify_lead, creation_moment_local, parse_apertura_range
import monitor_history
from apertura_store import (
    ESTADO_ERROR,
    ESTADO_REVISION,
    ESTADO_TOMADO_CONFIRMADO,
    ESTADO_TOMADO_POR_OTRO,
)
from distribucion_loader import mezclar_apertura, parse_archivo, validate_distribucion_queue
from laboratory_contracts import (
    is_progress_stale,
    lead_timeout_seconds,
    progress_path_for,
    validate_laboratory_queue,
)
from laboratory_store import LaboratoryStore, store_path_for
from lead_monitor import (
    _encargada_activa,
    _encargada_termino_recien,
    _equipo_end_cerrada_hoy,
    open_report,
    read_bandeja_leads,
    report_session_lost,
    run_cycle,
    take_lead,
)
from local_audit import mask_lead_id
from browser_lease import acquire_forever, acquire_wait, open_lease
from monitor_store import (
    ALERTA_CALENTAMIENTO_FALLIDO,
    ALERTA_MENSAJES,
    ALERTA_REINICIO_FALLIDO,
    ALERTA_SESION_VENCIDA,
    ALERTA_SIN_VIGILANCIA,
    MAX_RESULTS,
    PAUSE_CALENTANDO,
    PAUSE_ESPERA_TURNO,
    PAUSE_FUERA_DE_HORARIO,
    PAUSE_RUN_ACTIVO,
    PAUSE_SESSION_LOST,
    PAUSE_SIN_BANDEJAS,
    STATUS_ERROR,
    STATUS_NO_VERIFICADO,
    STATUS_TOMADO,
    STATUS_TOMADO_POR_OTRO,
    STATE_FILE_NAME,
    check_solape_propio_equipo,
    clear_results,
    consume_drenaje,
    drenajes_pendientes,
    franja_end_cerrada_hoy,
    load_state,
    mark_drenaje_pendiente,
    save_state,
    activar_alerta,
    alertas_activas,
    resolver_alerta,
    sin_vigilancia,
    schedule_recently_ended,
    touch_cycle,
    validate_bandejas,
    validate_equipo,
    validate_schedule,
    within_schedule,
)
from queue_loader import load_queue_file
from reparto_equitativo import (
    EQUIPO_REPARTO_FILE_NAME,
    build_export_xlsx,
    load_equipo_reparto,
    repartir,
    save_equipo_reparto,
    validate_equipo_reparto,
)

try:
    import msvcrt
except ImportError:  # fuera de Windows no hay lock de instancia
    msvcrt = None

ROOT = Path(__file__).parent


def load_config() -> dict:
    with (ROOT / "config.json").open(encoding="utf-8") as file:
        return json.load(file)


def local_path(value: str) -> Path:
    return Path(os.path.expandvars(value)).expanduser()


SERVER_PORT = 8765
ACTIVE_QUEUE = "cola_activa.json"
ACTIVE_CLOSE_QUEUE = "cola_cierre_activa.json"
ACTIVE_DISTRIBUCION_QUEUE = "cola_distribucion_activa.json"
ACTIVE_LABORATORY_QUEUE = "cola_laboratorio_activa.json"
ACTIVE_LECTURA_QUEUE = "cola_lectura_activa.json"
PARSE_MAX_BYTES = 30 * 1024 * 1024  # body base64 de la BD de leads (~22 MB de archivo)
SESSION_FILE = "bot_session.json"
UI_PAGE = ROOT.parent / "documentador_predictivo.html"
TOKEN_PLACEHOLDER = "__BOT_SERVER_TOKEN__"

# Archivos JSON que la UI lee/escribe a través del servidor. Solo estos nombres,
# siempre dentro de las carpetas operativas: nada de rutas arbitrarias.
API_FILES = {
    "/api/queue": ROOT / "queues" / "cola_activa.json",
    "/api/results": ROOT / "queues" / "cola_activa.resultado.json",
    "/api/metrics": ROOT / "queues" / "cola_activa.metricas.json",
    "/api/snapshots": ROOT / "ui_output" / "cola_activa.snapshots.json",
    "/api/close-queue": ROOT / "queues" / "cola_cierre_activa.json",
    "/api/close-results": ROOT / "queues" / "cola_cierre_activa.resultado.json",
    "/api/close-metrics": ROOT / "queues" / "cola_cierre_activa.metricas.json",
    "/api/distribucion-queue": ROOT / "queues" / "cola_distribucion_activa.json",
    "/api/distribucion-results": ROOT / "queues" / "cola_distribucion_activa.resultado.json",
    "/api/distribucion-metrics": ROOT / "queues" / "cola_distribucion_activa.metricas.json",
    "/api/laboratorio-queue": ROOT / "queues" / "cola_laboratorio_activa.json",
    "/api/laboratorio-results": ROOT / "queues" / "cola_laboratorio_activa.resultado.json",
    "/api/laboratorio-metrics": ROOT / "queues" / "cola_laboratorio_activa.metricas.json",
    "/api/lectura-queue": ROOT / "queues" / "cola_lectura_activa.json",
    "/api/lectura-results": ROOT / "queues" / "cola_lectura_activa.resultado.json",
    "/api/lectura-metrics": ROOT / "queues" / "cola_lectura_activa.metricas.json",
}

# Fuentes del historial consolidado (/api/historial): resultado activo de cada
# cola + archivos congelados por corrida. Documentar/cierre/lectura acumulan
# en el activo (array JSON); distribución y laboratorio limpian el activo en
# cada corrida, así que sus corridas anteriores viven en los congelados.
HISTORY_QUEUES = {
    "documentar": ("cola_activa.resultado.json", None),
    "cierre": ("cola_cierre_activa.resultado.json", None),
    "distribucion": ("cola_distribucion_activa.resultado.json", "distribucion_*.resultado.json"),
    "laboratorio": ("cola_laboratorio_activa.resultado.json", "laboratorio_*.resultado.jsonl"),
    "lectura": ("cola_lectura_activa.resultado.json", None),
}

_HISTORY_COMMON_KEYS = {"lead_id", "run_id", "status", "at", "elapsed_seconds"}

# Si el resultado activo falta o está vacío (la corrida ni arrancó o el
# archivo todavía no existe), la UI sirve el congelado por run más reciente
# en vez de una lista vacía. Con la operación viva se devuelve lo activo
# tal cual (vacío = "en progreso" real, no hay que revivir lo anterior).
RESULTS_FALLBACK_GLOBS = {
    "/api/distribucion-results": ("distribucion", "distribucion_*.resultado.json"),
    "/api/laboratorio-results": ("laboratorio", "laboratorio_*.resultado.jsonl"),
}


def _latest_frozen_results(directory: Path, cola: str, pattern: str) -> list:
    """Entradas del congelado por run más reciente para ``cola``."""
    try:
        candidates = [p for p in directory.glob(pattern) if p.is_file()]
    except OSError:
        return []
    if not candidates:
        return []
    newest = max(candidates, key=lambda p: p.stat().st_mtime)
    return _history_source_entries(cola, newest)


def _history_source_entries(cola: str, path: Path) -> list:
    """Entradas crudas de una fuente: array JSON o JSONL tolerante a líneas
    rotas. Archivo faltante o JSON inválido → fuente vacía."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    if cola == "laboratorio":
        entries = []
        for line in text.splitlines():
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return entries
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def history_entries(cfg: dict) -> list[dict]:
    """Historial normalizado de todas las colas, más reciente primero."""
    queue_directory = ROOT / cfg.get("queue_directory", "queues")
    entries = []
    for cola, (filename, frozen_glob) in HISTORY_QUEUES.items():
        raw = []
        frozen_runs: set[str] = set()
        if frozen_glob:
            for path in sorted(queue_directory.glob(frozen_glob)):
                for item in _history_source_entries(cola, path):
                    raw.append(item)
                    run = str(item.get("run_id") or "") if isinstance(item, dict) else ""
                    if run:
                        frozen_runs.add(run)
        for item in _history_source_entries(cola, queue_directory / filename):
            if isinstance(item, dict) and str(item.get("run_id") or "") in frozen_runs:
                continue  # la copia congelada ya cubre esta corrida
            raw.append(item)
        for item in raw:
            if not isinstance(item, dict):
                continue
            entries.append(
                {
                    "cola": cola,
                    "run_id": str(item.get("run_id") or "sin_run"),
                    "at": str(item.get("at") or item.get("timestamp") or ""),
                    "lead_id": str(item.get("lead_id") or ""),
                    "status": str(item.get("status") or ""),
                    "elapsed_seconds": item.get("elapsed_seconds"),
                    "extra": {k: v for k, v in item.items() if k not in _HISTORY_COMMON_KEYS},
                }
            )
    entries.sort(key=lambda e: e.get("at") or "", reverse=True)
    return entries


WRITABLE_API = {
    "/api/queue",
    "/api/close-queue",
    "/api/distribucion-queue",
    "/api/laboratorio-queue",
    "/api/lectura-queue",
}

# Operaciones en curso por tipo: cada runner trabaja en su propia pestaña del
# navegador dedicado (browser_factory abre una por sesión) y la sesión de
# Salesforce es compartida, así que documentación/cierre/distribución/
# laboratorio pueden correr en paralelo entre sí y con los ciclos del
# monitor. La misma operación pedida dos veces se encola en
# ``pending_operations`` y arranca apenas se libera su slot.
running_operations: dict[str, subprocess.Popen] = {}
# Tareas en cola: corridas (/run*) y operaciones instantáneas bloqueadas por
# un ciclo/corrida (limpiar listas). Cada entrada: {"route", "operation",
# "enqueued_at"}. Se despacha cuando su condición se libera.
pending_operations: list[dict] = []
# Serializa el congelado de la cola, el arranque del runner y la cola de
# ejecución: un PUT o una segunda ejecución no pueden mezclarse con la tanda.
run_lock = threading.RLock()

ROUTE_OPERATION = {
    "/run": "documentacion",
    "/run-close": "cierre",
    "/run-distribucion": "distribucion",
    "/run-laboratorio": "laboratorio",
    "/run-lectura": "lectura",
}

# Operaciones instantáneas encolables cuando están bloqueadas por una
# corrida/ciclo activo. La clave identifica la tarea para deduplicar.
PENDING_KINDS = (
    "monitor_clear_results",
    "distribucion_clear_results",
    "monitor_check",
    "restart_browser",
)


def live_operations() -> dict[str, subprocess.Popen]:
    """Operaciones con proceso vivo. Segura de llamar con o sin ``run_lock``."""
    with run_lock:
        return {op: proc for op, proc in running_operations.items() if proc.poll() is None}


# --- Monitor de Bandeja + canal de eventos ------------------------------------
# Si cambia, actualizar el texto fijo "~2 minutos" de documentador_predictivo.html
# (tarjeta de estado y texto explicativo del Monitor). Ver MEMORY.md.
MONITOR_INTERVAL_SECONDS = 120
# Serializa lecturas/escrituras de monitor_state.json entre el hilo del monitor
# y los endpoints de la UI.
monitor_lock = threading.Lock()
cycle_lock = threading.Lock()  # un solo ciclo del monitor a la vez (auto o manual)
monitor_cycle_active = False  # True mientras un ciclo ocupa el navegador
monitor_window_handle = None  # ventana dedicada del monitor (no pisa las del usuario)
monitor_driver = None  # sesión WebDriver del monitor, viva entre ciclos
# La RAM de Edge crece con las horas: reinicio programado del navegador
# dedicado cuando está ocioso (las pestañas se restauran solas).
AUTO_BROWSER_RESTART_SECONDS = 4 * 3600
browser_started_monotonic = time.monotonic()
# Auto-recuperación del navegador trabado: tantos ciclos seguidos sin
# conectar disparan el reinicio automático. El cooldown evita un bucle si
# el wedge sobrevive al reinicio recién hecho (manual, programado o auto).
AUTO_RESTART_AFTER_FAILURES = 2
AUTO_RESTART_COOLDOWN_SECONDS = 300
# Marca del último ciclo correcto del monitor: un ciclo sano reciente hace
# innecesaria la sonda de adjunte al lanzar un bot (I03/I04, D8).
last_ok_cycle_monotonic = 0.0
# True tras un reinicio que no abrió el puerto; se limpia en el próximo
# reinicio exitoso. Se expone en /api/monitor (N14).
browser_restart_failed = False
# Tras un fallo de conexión el próximo ciclo se adelanta a 30 s: así el
# presupuesto fallo → reintento → reinicio → calentamiento cabe en <5 min.
RETRY_AFTER_BROWSER_FAILURE_SECONDS = 30
# Turnos por lead (design.md D8): un solo proceso manda el navegador a la
# vez, serializado por el testigo SQLite. Apagado conserva el comportamiento
# anterior (pausa run_activo, bots en paralelo).
TURNOS_ACTIVOS = True
# Tope de espera del testigo por monitor/apertura: si un bot lo retiene más
# que esto, el ciclo se registra como espera_turno y se reintenta luego.
ESPERA_TURNO_SEGUNDOS = 120
# Tope de la sonda ``current_url`` sobre la sesión viva del monitor: el
# WebDriver wedgeado la cuelga hasta el timeout de lectura (120 s).
SESSION_PROBE_TIMEOUT_SECONDS = 10
consecutive_browser_failures = 0
monitor_stop = threading.Event()
# Suscriptores SSE: cada uno es una queue.Queue; broadcast_event los alimenta.
event_subscribers: list[queue_module.Queue] = []
event_subscribers_lock = threading.Lock()
SSE_HEARTBEAT_SECONDS = 25
RUN_STATUS_POLL_SECONDS = 2


def monitor_state_path(config: dict) -> Path:
    return ROOT / config.get("ui_output_directory", "ui_output") / STATE_FILE_NAME


def ui_prefs_path(config: dict) -> Path:
    return ROOT / config.get("ui_output_directory", "ui_output") / "ui_prefs.json"


def equipo_reparto_path(config: dict) -> Path:
    return ROOT / config.get("ui_output_directory", "ui_output") / EQUIPO_REPARTO_FILE_NAME


PREF_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
# Tope razonable para el archivo entero: solo guarda vistas de columnas y
# toggles, no datos.
UI_PREFS_MAX_BYTES = 64 * 1024


def read_ui_prefs(config: dict) -> dict:
    try:
        data = json.loads(ui_prefs_path(config).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_ui_prefs(config: dict, prefs: dict) -> None:
    path = ui_prefs_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    os.replace(temp_path, path)


def acquire_instance_lock(ui_output_directory: Path):
    """Un solo ``ui_server`` por instalación.

    En Windows ``SO_REUSEADDR`` (activo en ``ThreadingHTTPServer``) permite
    que DOS procesos se bindeen al mismo puerto sin error: cada uno
    tendría su token y las peticiones caerían en cualquiera. El lockfile
    hace que la segunda instancia salga antes de bindear. Devuelve el
    handle abierto (mantenerlo referenciado conserva el lock) o None si
    ya hay otra instancia.
    """
    if msvcrt is None:
        return True  # plataforma sin lock: no bloquear el arranque
    ui_output_directory.mkdir(parents=True, exist_ok=True)
    handle = open(ui_output_directory / ".ui_server.lock", "a+b")
    handle.seek(0)  # el lock cubre el byte 0; en append el cursor queda al final
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def load_or_create_token(ui_output_directory: Path) -> str:
    """Token estable entre reinicios: una página abierta no queda vieja.

    Regenerarlo en cada arranque convertía cualquier reinicio (deploy,
    relanzado del guardián) en un 403 silencioso para la UI abierta. El
    token ya vive en ``bot_session.json`` con los permisos de la carpeta,
    así que persistirlo no expone nada nuevo.
    """
    session_path = ui_output_directory / SESSION_FILE
    try:
        saved = json.loads(session_path.read_text(encoding="utf-8"))
        token = str(saved.get("token") or "")
        if token:
            return token
    except (OSError, json.JSONDecodeError):
        pass
    return secrets.token_hex(16)


def _force_clean_exit() -> None:
    """exit(0): convención con el guardián para 'reinicio intencional'.

    ``/api/reload`` lo usa para recargar código sin contarse como caída.
    """
    monitor_stop.set()
    os._exit(0)


def monitor_read_state(config: dict) -> dict:
    with monitor_lock:
        return load_state(monitor_state_path(config))


def monitor_write_state(config: dict, state: dict) -> None:
    with monitor_lock:
        save_state(monitor_state_path(config), state)


def broadcast_event(payload: dict) -> None:
    """Empuja un evento a todas las UI suscritas por SSE."""
    with event_subscribers_lock:
        subscribers = list(event_subscribers)
    for subscriber in subscribers:
        try:
            subscriber.put_nowait(payload)
        except Exception:  # noqa: BLE001 — un suscriptor roto no frena al resto
            pass


def windows_toast(title: str, message: str) -> None:
    """Toast nativo de Windows vía PowerShell; fire-and-forget, sin dependencias.

    ToastText04: título + hasta 3 líneas de cuerpo — una por lead.
    Título y líneas viajan por stdin para evitar problemas de quoting.
    """
    script = (
        "[Console]::InputEncoding=[System.Text.Encoding]::UTF8;"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
        " ContentType = WindowsRuntime] | Out-Null;"
        "$t=[Windows.UI.Notifications.ToastTemplateType]::ToastText04;"
        "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($t);"
        # Urgente: atraviesa 'No molestar' de Windows (banner + centro).
        "$x.DocumentElement.SetAttribute('scenario','urgent');"
        "$n=$x.GetElementsByTagName('text');"
        "0..3 | ForEach-Object {"
        " $n.Item($_).AppendChild($x.CreateTextNode([Console]::In.ReadLine())) | Out-Null };"
        "$app='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x));"
    )
    try:
        lines = message.split("\n")[:3]
        lines += [""] * (3 - len(lines))
        subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",  # los emoji del toast no entran en cp1252
        ).communicate(input=f"{title}\n" + "\n".join(lines) + "\n", timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        # El toast es best-effort, pero un fallo silencioso deja a la persona
        # sin avisos y sin diagnóstico (caso "no llegan los avisos de Windows").
        print(f"[monitor] no se pudo mostrar el aviso de Windows: {exc}", flush=True)


def _toast_contacto(details: dict) -> str:
    """Método de contacto elegido por el lead, para el toast."""
    pref = str((details or {}).get("preferencia_contacto") or "").strip().lower()
    if "whatsapp" in pref:
        return "💬 WhatsApp"
    if any(key in pref for key in ("llamad", "llamar", "phone", "tel")):
        return "📞 Llamada"
    return ""


BANDEJA_FLAGS = {"AR": "🇦🇷", "CO": "🇨🇴", "MX": "🇲🇽"}


def _bandeja_tag(code) -> str:
    """'🇦🇷 AR' — el indicador de país del toast (no admite color de texto)."""
    if not code:
        return ""
    flag = BANDEJA_FLAGS.get(str(code).upper(), "")
    return f"{flag} {code}".strip()


def _lead_toast_lines(events: list, pre_results: dict) -> list:
    """Una línea por lead relevante del ciclo.

    ✅ tomado — a quién quedó asignado (el toast no admite color de texto;
    el emoji es el indicador verde/rojo y la bandera marca el país);
    ❌/⚠️ errores de la toma; 🔔 detectado nuevo. Toda línea lleva la
    bandeja con su bandera. Los resultados sin cambio respecto del ciclo
    anterior no vuelven a sonar.
    """
    lines = []
    for event in events:
        if event.get("type") != "lead_result":
            continue
        entry = event.get("entry") or {}
        status = event.get("status")
        lead_id = entry.get("lead_id")
        details = entry.get("details") or {}
        nombre = " ".join(
            part
            for part in (
                str(details.get("nombre") or "").strip(),
                str(details.get("apellido") or "").strip(),
            )
            if part
        ) or mask_lead_id(lead_id)
        contacto = _toast_contacto(details)
        extra = f" · {contacto}" if contacto else ""
        tag = _bandeja_tag(event.get("bandeja"))
        where = f"{tag} " if tag else ""
        changed = lead_id and (pre_results.get(lead_id) or {}).get("status") != status
        if status == STATUS_TOMADO:
            asignado = str(entry.get("asignado_a") or "").strip() or "tu usuario"
            lines.append(f"✅ {where}{nombre} → {asignado}{extra}")
        elif not lead_id or not changed:
            continue
        elif status == STATUS_ERROR:
            lines.append(f"❌ {where}{nombre} — error{extra}")
        elif status == STATUS_NO_VERIFICADO:
            lines.append(f"⚠️ {where}{nombre} — no verificado{extra}")
        elif status == STATUS_TOMADO_POR_OTRO:
            lines.append(f"👤 {where}{nombre} — lo tomó otra persona{extra}")
        else:
            # Detectado nuevo: una línea por lead con nombre y bandeja.
            lines.append(f"🔔 {where}{nombre} — nuevo{extra}")
    return lines


def monitor_tick(config: dict, force: bool = False) -> list[dict]:
    """Un ciclo del monitor bajo el lock: nunca corren dos ciclos a la vez."""
    with cycle_lock:
        _maybe_restart_browser(config)
        return _monitor_cycle(config, force)


def _maybe_restart_browser(config: dict) -> None:
    """Reinicio periódico del navegador dedicado: la RAM de Edge crece con
    las horas de sesión; el reinicio la libera y las pestañas se restauran.
    Solo ocurre ocioso — monitor_tick ya tiene el lock de ciclo y se salta
    si hay una cola de documentación/cierre corriendo."""
    global browser_started_monotonic
    if live_operations():
        return
    if time.monotonic() - browser_started_monotonic < AUTO_BROWSER_RESTART_SECONDS:
        return
    print("[monitor] reinicio programado del navegador (RAM)", flush=True)
    restart_browser(config)


def _note_browser_failure(failed: bool, config: dict) -> None:
    """Cuenta ciclos seguidos sin conectar al navegador y, al llegar al
    umbral, reinicia el navegador dedicado automáticamente.

    Tres resultados (D2): conectó → 0; no conectó (``BrowserAttachError`` o
    wedge de transporte) → +1; indeterminado (error antes de intentar
    conectar) → la función no se llama y el contador no cambia.

    Corre dentro del lock de ciclo: el reinicio no pisa otro ciclo ni una
    cola activa (``PAUSE_RUN_ACTIVO`` ni siquiera intenta el attach, así
    que el contador se reinicia y no dispara). El cooldown comparte
    ``browser_started_monotonic`` con los reinicios manual y programado:
    si el navegador se acaba de reiniciar y sigue trabado, no se insiste
    en bucle — queda el pausado visible hasta el próximo intento.
    """
    global consecutive_browser_failures
    consecutive_browser_failures = consecutive_browser_failures + 1 if failed else 0
    if not failed or consecutive_browser_failures < AUTO_RESTART_AFTER_FAILURES:
        return
    if time.monotonic() - browser_started_monotonic < AUTO_RESTART_COOLDOWN_SECONDS:
        return
    print(
        f"[monitor] {consecutive_browser_failures} ciclos sin conectar al navegador: reinicio automático",
        flush=True,
    )
    consecutive_browser_failures = 0
    try:
        restart_browser(config)
    except Exception as error:  # noqa: BLE001 — el próximo ciclo lo vuelve a intentar
        print(f"[monitor] reinicio automático falló: {error}", flush=True)


def start_manual_check(config: dict) -> bool:
    """Dispara una revisión manual inmediata. False si ya hay un ciclo corriendo."""
    if not cycle_lock.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            _monitor_cycle(config, force=True)
        finally:
            cycle_lock.release()

    threading.Thread(target=run, daemon=True).start()
    return True


# --- Recogida de apertura (QUALIF fuera de horario) ---------------------------
# La vista previa se registra en memoria: una confirmación solo acepta IDs
# elegibles de un preview vigente del mismo arranque — tras un reinicio hay
# que previsualizar de nuevo (estado consistente, nunca ciego).
class AperturaOcupada(RuntimeError):
    """El navegador del bot está ocupado por un ciclo u otra recogida."""


class AperturaLecturaFallida(RuntimeError):
    """El reporte no se pudo leer completo — nunca se muestra como vacío."""


apertura_previews: dict[str, dict] = {}
apertura_previews_lock = threading.Lock()
# Detención cooperativa de la recogida QUALIF: corre en un hilo del
# servidor (sin proceso que matar), así que el stop levanta el flag y el
# loop corta entre leads.
apertura_stop = threading.Event()
apertura_activa = False
APERTURA_PREVIEW_TTL_SECONDS = 600

_APERTURA_ESTADO = {
    STATUS_TOMADO: ESTADO_TOMADO_CONFIRMADO,
    STATUS_TOMADO_POR_OTRO: ESTADO_TOMADO_POR_OTRO,
    STATUS_NO_VERIFICADO: ESTADO_REVISION,
}


def _apertura_store_dir(config: dict) -> Path:
    return ROOT / config.get("ui_output_directory", "ui_output") / "apertura"


def _apertura_bandeja(state: dict, code: str) -> dict:
    """Bandeja pedida, habilitada y con reporte — si no, la recogida no corre."""
    for bandeja in state.get("bandejas") or []:
        if bandeja.get("code") == code:
            if not bandeja.get("enabled") or not bandeja.get("url"):
                raise ValueError(f"La bandeja {code} no está habilitada o no tiene reporte.")
            return bandeja
    raise ValueError(f"Bandeja desconocida: {code or '(sin código)'}.")


def _attach_monitor_driver(config: dict, state: dict):
    """Sesión WebDriver sobre la ventana dedicada del monitor — el mismo
    attach que usa el ciclo, compartido por preview y confirmación."""
    browser, executable = detect_browser(config["browser"])
    debugger_address = config.get("debugger_address", "127.0.0.1:9222")
    driver = _monitor_driver(config, browser, executable, debugger_address)
    adopt_urls = [state["monitor_url"]] if state.get("monitor_url") else []
    adopt_urls += [b["url"] for b in state.get("bandejas") or [] if b.get("enabled") and b.get("url")]
    ensure_monitor_window(driver, adopt_urls=adopt_urls, debugger_address=debugger_address)
    return driver


def apertura_preview(config: dict, bandeja_code: object, desde_raw: object, hasta_raw: object) -> dict:
    """Lectura clasificada de una bandeja para la apertura — solo lectura:
    abre el reporte, clasifica cada QUALIF y devuelve elegibles y excluidos
    con motivo. Nada de Pick Up, propietario ni cambios de estado."""
    cfg = config or load_config()
    state = monitor_read_state(cfg)
    bandeja = _apertura_bandeja(state, str(bandeja_code or "").strip())
    desde, hasta = parse_apertura_range(desde_raw, hasta_raw)
    if not cycle_lock.acquire(blocking=False):
        raise AperturaOcupada("hay un ciclo u operación del monitor en curso; reintenta al finalizar")
    # Con turnos el preview toma el testigo como "apertura" (una sola lectura
    # del reporte; al liberar el monitor o los bots retoman su turno).
    testigo = open_lease(cfg) if TURNOS_ACTIVOS else None
    cortar_latido = None
    try:
        # acquire_wait puede lanzar (lease ocupada): el lock de ciclo se
        # libera igual en el finally — sin él el preview mata al monitor.
        cortar_latido = acquire_wait(testigo, "apertura", "apertura", ESPERA_TURNO_SEGUNDOS)
        if testigo is not None and cortar_latido is None:
            raise AperturaOcupada("el navegador está ocupado por otro proceso; reintenta al finalizar")
        timeout_seconds = int(cfg.get("timeouts", {}).get("page_load_seconds", 30))
        for intento in range(2):
            try:
                driver = _attach_monitor_driver(cfg, state)
                open_report(driver, bandeja, timeout_seconds)
                if report_session_lost(driver):
                    raise AperturaLecturaFallida("la sesión de Salesforce se perdió durante la lectura")
                diagnostics: list[dict] = []
                visible_rows, leads = read_bandeja_leads(
                    driver,
                    bandeja,
                    timeout_seconds,
                    cfg.get("record_object_api_name", "Lead"),
                    cfg.get("lead_list_fields", {}),
                    diagnostics,
                    full=True,
                )
                break
            except AperturaLecturaFallida:
                raise
            except Exception as error:  # noqa: BLE001 — una lectura rota nunca es "0 pendientes"
                if intento == 0:
                    # Sesión WebDriver trabada (probe responde pero un comando
                    # cuelga): se descarta sin bloquear el lock de ciclo y el
                    # reintento crea una nueva — la misma autocuración del
                    # ciclo del monitor.
                    _drop_monitor_driver_async()
                    continue
                raise AperturaLecturaFallida(f"no se pudo leer el reporte: {error}") from error
    finally:
        if cortar_latido is not None:
            cortar_latido()
            if testigo is not None:
                testigo.release("apertura")
        if testigo is not None:
            testigo.close()
        cycle_lock.release()
    candidatos, excluidos = [], []
    for lead in leads:
        clasif = classify_lead(lead.details, bandeja, state.get("schedule"), state.get("equipo"), desde, hasta)
        row = {
            "lead_id": lead.lead_id,
            "nombre": (lead.details or {}).get("nombre") or "",
            "fecha_creacion": (lead.details or {}).get("fecha_creacion") or "",
            "clasificacion": clasif,
        }
        if clasif == CLASIF_NO_HABIL:
            candidatos.append(row)
        else:
            excluidos.append(row)
    preview_id = secrets.token_hex(6)
    with apertura_previews_lock:
        apertura_previews[preview_id] = {
            "bandeja": bandeja["code"],
            "desde": str(desde_raw),
            "hasta": str(hasta_raw),
            "elegibles": {row["lead_id"] for row in candidatos},
            "creado": time.monotonic(),
            "consumido": False,
        }
    return {
        "preview_id": preview_id,
        "bandeja": bandeja["code"],
        "tz_offset": bandeja.get("tz_offset") or 0,
        "desde": desde.isoformat(timespec="minutes"),
        "hasta": hasta.isoformat(timespec="minutes"),
        "rows": visible_rows,
        "candidatos": candidatos,
        "excluidos": excluidos,
    }


def apertura_confirm(config: dict, preview_id: object, lead_ids: object) -> dict:
    """Toma los IDs elegibles confirmados de un preview, bajo el lock de
    ciclo — cada toma re-verifica el propietario (``take_lead``) y queda a
    nombre del usuario de la sesión, sin reasignación ni WhatsApp. El
    resultado por lead se persiste de inmediato en el lote."""
    cfg = config or load_config()
    with apertura_previews_lock:
        preview = apertura_previews.get(str(preview_id or ""))
    if not preview or preview["consumido"]:
        raise ValueError("La vista previa no existe, venció o ya fue confirmada.")
    if time.monotonic() - preview["creado"] > APERTURA_PREVIEW_TTL_SECONDS:
        raise ValueError("La vista previa venció; generá una nueva.")
    pedidos = [str(x).strip() for x in (lead_ids or []) if str(x).strip()]
    validos = [x for x in pedidos if x in preview["elegibles"]]
    rechazados = [x for x in pedidos if x not in preview["elegibles"]]
    if not validos:
        raise ValueError("Ninguno de los Lead ID pedidos es elegible en esa vista previa.")
    state = monitor_read_state(cfg)
    bandeja = _apertura_bandeja(state, preview["bandeja"])
    if not cycle_lock.acquire(blocking=False):
        raise AperturaOcupada("hay un ciclo u operación del monitor en curso; reintenta al finalizar")
    global monitor_cycle_active, apertura_activa
    apertura_stop.clear()
    apertura_activa = True
    try:
        monitor_cycle_active = True  # PAUSE_RUN_ACTIVO bloquea los runners
        store_dir = _apertura_store_dir(cfg)
        lote = apertura_store.create_lote(
            store_dir,
            bandeja=preview["bandeja"],
            desde=preview["desde"],
            hasta=preview["hasta"],
            lead_ids=validos,
            preview_id=str(preview_id),
        )
        timeout_seconds = int(cfg.get("timeouts", {}).get("page_load_seconds", 30))
        resultados = []
        testigo = None
        try:
            driver = _attach_monitor_driver(cfg, state)
            # Con turnos, la recogida cede el navegador entre leads (clase
            # apertura, misma prioridad que un bot pero detrás del monitor).
            testigo = open_lease(cfg) if TURNOS_ACTIVOS else None
            for lead_id in validos:
                if apertura_stop.is_set():
                    # Stop del botón global: los leads restantes quedan
                    # pendientes en el lote para una recogida posterior.
                    break
                cortar_latido = acquire_wait(testigo, "apertura", "apertura", ESPERA_TURNO_SEGUNDOS)
                if testigo is not None and cortar_latido is None:
                    resultados.append({"lead_id": lead_id, "estado": ESTADO_ERROR, "propietario": ""})
                    apertura_store.update_lead(
                        store_dir, lote["lote_id"], lead_id, ESTADO_ERROR, propietario=""
                    )
                    continue
                try:
                    status, owner, _finalize, _diag = take_lead(
                        driver,
                        cfg,
                        bandeja,
                        lead_id,
                        timeout_seconds,
                        enviar_whatsapp=False,
                        equipo=None,
                        bot_owner=state.get("bot_owner"),
                    )
                except Exception as error:  # noqa: BLE001 — el lote sigue con el próximo lead
                    status, owner = STATUS_ERROR, ""
                    _diag = f"{type(error).__name__}: {error}"
                finally:
                    if cortar_latido is not None:
                        cortar_latido()
                    if testigo is not None:
                        testigo.release("apertura")
                estado = _APERTURA_ESTADO.get(status, ESTADO_ERROR)
                apertura_store.update_lead(store_dir, lote["lote_id"], lead_id, estado, propietario=owner)
                resultados.append({"lead_id": lead_id, "estado": estado, "propietario": owner})
        finally:
            if testigo is not None:
                testigo.close()
    finally:
        # La pausa global y el lock se liberan siempre: un fallo de adjunte
        # o de disco no puede dejar los runners frenados para siempre.
        monitor_cycle_active = False
        apertura_activa = False
        cycle_lock.release()
    with apertura_previews_lock:
        preview["consumido"] = True
    return {
        "lote_id": lote["lote_id"],
        "bandeja": bandeja["code"],
        "resultados": resultados,
        "rechazados": rechazados,
    }


def _adopt_restored_monitor_window(driver, debugger_address: str | None, adopt_urls: list[str]) -> str | None:
    """Ubica la ventana del monitor que la restauración de sesión recuperó.

    Tras reiniciar el navegador, el handle guardado ya no existe pero la
    ventana del monitor reaparece en ``/json/list`` con la última URL que
    visitó (un reporte, o un Lead si el ciclo terminó en un Pick Up). El
    ``id`` del target CDP coincide con el window handle de WebDriver (a
    veces con prefijo ``CDwindow-``). ``adopt_urls`` se recorre en orden de
    preferencia y solo se adoptan URLs exactas — nunca una pestaña de
    Salesforce que el usuario haya abierto a mano con otra página.
    """
    if not debugger_address or not adopt_urls:
        return None
    url_to_target = {target["url"]: target["id"] for target in debugger_tab_targets(debugger_address)}
    work_tab = getattr(driver, "bot_work_tab_handle", None)
    for url in adopt_urls:
        target_id = url_to_target.get(url)
        if not target_id:
            continue
        for handle in driver.window_handles:
            if handle != work_tab and handle.removeprefix("CDwindow-") == target_id:
                return handle
    return None


def _close_tab_without_focus(driver, handle: str, debugger_address: str | None) -> bool:
    """Cierra una pestaña por CDP (``Target.closeTarget``) sin activarla.

    La vía clásica ``switch_to.window`` + ``close`` dispara
    ``Page.bringToFront`` y le roba el foco de Windows al usuario cada
    ciclo — el problema reportado en notebooks de una sola pantalla.
    """
    if not debugger_address:
        return False
    target_id = handle.removeprefix("CDwindow-")
    try:
        for target in debugger_tab_targets(debugger_address):
            if target.get("id") == target_id:
                driver.execute_cdp_cmd("Target.closeTarget", {"targetId": target_id})
                return True
    except (WebDriverException, AttributeError, KeyError, TypeError):
        pass
    return False


def _monitor_window_width(driver) -> int | None:
    """Ancho adaptativo best-effort de la ventana dedicada.

    Hasta 1600 px cuando el escritorio alcanza (con margen, sin cubrir la
    pantalla entera): más columnas visibles = menos pasadas del barrido
    horizontal en reportes anchos. ``None`` = usar el fallback de siempre.
    """
    try:
        avail = driver.execute_script("return screen.availWidth")
    except Exception:  # noqa: BLE001 — sondeo best-effort: nunca rompe la ventana
        return None
    if not isinstance(avail, (int, float)):
        return None
    width = min(1600, int(avail) - 140)
    return width if width > 1150 else None


def ensure_monitor_window(
    driver,
    adopt_urls: list[str] | None = None,
    debugger_address: str | None = None,
) -> str:
    """Devuelve la ventana dedicada del monitor, activa solo si hace falta.

    El ciclo navega con ``driver.get`` sobre la ventana seleccionada: con una
    ventana propia el usuario puede seguir usando las demás pestañas del
    navegador del bot mientras el monitor trabaja. La ventana se crea una
    sola vez y se reutiliza entre ciclos; si el navegador se reinició, se
    adopta la ventana restaurada por la sesión en vez de abrir una duplicada.
    La pestaña en blanco que abre ``create_driver`` al adjuntarse se cierra
    para no acumularlas.

    Foco de Windows: cada ``switch_to.window`` dispara ``Page.bringToFront``
    y saca la ventana al frente — en notebooks de una pantalla era cansador.
    Por eso el switch solo se hace cuando el handle activo NO es el del
    monitor, y las pestañas auxiliares se cierran por CDP sin activarlas.
    """
    global monitor_window_handle
    work_tab = getattr(driver, "bot_work_tab_handle", None)
    if not (monitor_window_handle and monitor_window_handle in driver.window_handles):
        adopted = _adopt_restored_monitor_window(driver, debugger_address, adopt_urls or [])
        monitor_window_handle = adopted
    if monitor_window_handle and monitor_window_handle in driver.window_handles:
        # La pestaña activa del ciclo anterior (p.ej. la del lead tras un
        # Pick Up) puede haberse cerrado: leer el handle activo muere con
        # NoSuchWindowException aunque la ventana del monitor siga viva.
        try:
            on_monitor = driver.current_window_handle == monitor_window_handle
        except WebDriverException:
            on_monitor = False
        if not on_monitor:
            driver.switch_to.window(monitor_window_handle)
    else:
        try:
            driver.switch_to.new_window("window")
        except WebDriverException:
            driver.switch_to.new_window("tab")
        monitor_window_handle = driver.current_window_handle
        # La ventana tiene que quedar visible (minimizada la grilla virtual
        # de Salesforce no renderiza), pero no maximizada tapando el trabajo.
        try:
            driver.set_window_rect(x=60, y=60, width=_monitor_window_width(driver) or 1150, height=760)
        except WebDriverException:
            pass
    if work_tab and work_tab != monitor_window_handle and work_tab in driver.window_handles:
        if not _close_tab_without_focus(driver, work_tab, debugger_address):
            try:
                driver.switch_to.window(work_tab)
                driver.close()
            except WebDriverException:
                pass
        # Tras cerrar pestañas el handle activo puede quedar huérfano; solo
        # se vuelve al monitor si el switch es realmente necesario.
        try:
            on_monitor = driver.current_window_handle == monitor_window_handle
        except WebDriverException:
            on_monitor = False
        if not on_monitor:
            driver.switch_to.window(monitor_window_handle)
    return monitor_window_handle


def _merge_cycle_state(config: dict, state: dict, pre_results: dict) -> dict:
    """Estado a persistir al cerrar un ciclo.

    El ciclo lee el estado al arrancar y corre decenas de segundos: escribir
    ese dict completo pisaría cambios hechos por el usuario mientras tanto
    (toggle, modo prueba, bandejas, franjas, "Limpiar lista"). Se relee el
    disco y solo se aplican los campos que el ciclo produjo: ciclo/pausa,
    ``monitor_url`` y las entradas de resultados nuevas o actualizadas.
    """
    fresh = monitor_read_state(config)
    fresh["last_cycle_at"] = state.get("last_cycle_at")
    fresh["paused_reason"] = state.get("paused_reason")
    fresh["drenajes_pendientes"] = state.get("drenajes_pendientes") or {}
    if state.get("monitor_url"):
        fresh["monitor_url"] = state["monitor_url"]
    if state.get("bot_owner"):
        fresh["bot_owner"] = state["bot_owner"]
    disk_results = {r.get("lead_id"): r for r in fresh.get("results", []) if r.get("lead_id")}
    order = [r.get("lead_id") for r in fresh.get("results", []) if r.get("lead_id")]
    for result in state.get("results", []):
        lead_id = result.get("lead_id")
        # Sin cambio respecto del inicio del ciclo: si el usuario la limpió,
        # no se resucita. Nuevas o actualizadas sí se registran.
        if lead_id and result != pre_results.get(lead_id) and disk_results.get(lead_id) != result:
            if lead_id not in disk_results:
                order.append(lead_id)
            disk_results[lead_id] = result
    fresh["results"] = [disk_results[lead_id] for lead_id in order][-MAX_RESULTS:]
    return fresh


def _monitor_driver(config: dict, browser: str, executable: Path, debugger_address: str):
    """Sesión WebDriver reutilizada entre ciclos del monitor.

    Cada attach cuesta una ``NEW_SESSION`` y levanta un chromedriver; ~60
    por hora contribuían a trabar el puerto de depuración. Una sesión viva
    se sondea con ``current_url`` y solo se recrea cuando dejó de
    responder.
    """
    global monitor_driver
    if monitor_driver is not None:
        # Sonda barata con tope: una sesión wedgeada puede responder
        # ``current_url`` al toque o colgarlo 120 s — se sondea en un daemon
        # y si no contesta en 10 s se descarta igual.
        viva: list[bool] = []

        def _sondear() -> None:
            try:
                _ = monitor_driver.current_url
                viva.append(True)
            except Exception:
                viva.append(False)

        sonda = threading.Thread(target=_sondear, daemon=True)
        sonda.start()
        sonda.join(SESSION_PROBE_TIMEOUT_SECONDS)
        if viva == [True]:
            return monitor_driver
        _drop_monitor_driver_async()
    monitor_driver = create_driver(browser, executable, local_path(config["profile_directory"]), debugger_address)
    return monitor_driver


def _drop_monitor_driver() -> None:
    """Descarta la sesión persistente (navegador reiniciado o sesión muerta)."""
    global monitor_driver
    driver, monitor_driver = monitor_driver, None
    if driver is not None:
        release_driver(driver, close_tab=False)


def _drop_monitor_driver_async() -> None:
    """Descarta la sesión wedgeada sin bloquear el ciclo.

    ``quit()`` sobre una sesión colgada tarda el timeout de lectura entero;
    el descarte del global es inmediato (el próximo ciclo recrea) y el
    cierre del cadáver corre en un daemon.
    """
    global monitor_driver
    driver, monitor_driver = monitor_driver, None
    if driver is not None:
        threading.Thread(target=release_driver, args=(driver,), kwargs={"close_tab": False}, daemon=True).start()


def _turno_propio_activo(state: dict, bandejas: set | None = None) -> bool:
    """La franja del monitor (del usuario logueado) cubre ahora. Vacía NO
    cuenta: los leads solo se toman dentro de franjas configuradas.
    ``bandejas`` exige además que la franja cubra alguna de esas bandejas
    — una franja sin bandejas tildadas vale para todas."""
    schedule = state.get("schedule")
    if not schedule:
        return False
    return within_schedule(schedule, bandeja=bandejas)


def _bandeja_codes_disponibles(state: dict) -> set:
    """Bandejas utilizables por una franja: habilitadas Y con link de
    reporte. La validación de bandejas ya exige link para habilitar, pero
    el chequeo de URL blinda estados viejos o escritos a mano."""
    return {b.get("code") for b in state.get("bandejas") or [] if b.get("enabled") and b.get("url")}


def _franjas_con_bandeja_no_disponible(state: dict, franjas: list) -> set:
    """Códigos de bandeja que las franjas pretenden cubrir pero que no
    están disponibles: una franja solo puede cargarse sobre bandejas
    habilitadas con link."""
    return {code for slot in franjas for code in slot.get("bandejas") or []} - _bandeja_codes_disponibles(state)


def _turno_recien_terminado(state: dict, bandejas: set | None = None) -> bool:
    """Alguna franja que cubre las bandejas terminó hace menos de un
    intervalo de monitor: la ventana de gracia post-cierre para
    re-verificar rezagados ingresados en-franja."""
    grace = MONITOR_INTERVAL_SECONDS
    if state.get("schedule") and schedule_recently_ended(state["schedule"], grace_seconds=grace, bandeja=bandejas):
        return True
    return _encargada_termino_recien(state.get("equipo"), grace_seconds=grace, bandeja=bandejas)


def _franja_end_cerrada_hoy(state: dict, code: str, moment: datetime | None = None) -> str | None:
    """Último cierre de franja de hoy que cubre la bandeja — propio o de
    equipo (mismas fuentes que ``_any_turno_activo``)."""
    ends = [
        franja_end_cerrada_hoy(state.get("schedule") or [], moment=moment, bandeja={code}),
        _equipo_end_cerrada_hoy(state.get("equipo"), moment=moment, bandeja={code}),
    ]
    ends = [end for end in ends if end]
    return max(ends) if ends else None


def _franja_activa_para(state: dict, code: str) -> bool:
    """Hay una franja vigente ahora que cubre esta bandeja — propia o de
    una encargada del equipo."""
    if within_schedule(state.get("schedule") or [], bandeja={code}):
        return True
    return _encargada_activa(state.get("equipo"), bandeja={code}) is not None


def _actualizar_drenajes(state: dict, *, turno_activo: bool, enabled_codes: set) -> set:
    """Mantiene ``drenajes_pendientes`` y devuelve las bandejas que deben
    un scan post-cierre. Sin franja activa, cada bandeja cuya franja ya
    cerró hoy sin drenaje cumplido queda marcada; con franja activa, la
    marca pendiente de la bandeja cubierta se limpia (los ciclos normales
    ya la re-verifican)."""
    hoy = datetime.now().astimezone().date().isoformat()
    marks = state.setdefault("drenajes_pendientes", {})
    if turno_activo:
        for code in list(marks):
            entry = marks[code]
            if not entry.get("hecho") and code in enabled_codes and _franja_activa_para(state, code):
                marks.pop(code)
    else:
        for code in enabled_codes:
            end = _franja_end_cerrada_hoy(state, code)
            if not end:
                continue
            entry = marks.get(code)
            if entry and entry.get("fecha") == hoy and entry.get("franja_end") == end:
                continue
            mark_drenaje_pendiente(state, code, end, fecha=hoy)
    return {c for c in drenajes_pendientes(state) if c in enabled_codes}


def _registrar_drenajes_escaneados(state: dict, events: list[dict], enabled_codes: set) -> None:
    """Cada ``bandeja_scan`` completado satisface el drenaje de su bandeja
    — sea ciclo normal, de gracia o de drenaje. También registra hecho
    una franja que cerró hoy aunque nunca se haya marcado: un scan
    post-cierre ya cumplió la re-verificación."""
    hoy = datetime.now().astimezone().date().isoformat()
    for event in events:
        if event.get("type") != "bandeja_scan":
            continue
        code = event.get("bandeja")
        if not code or code not in enabled_codes:
            continue
        end = _franja_end_cerrada_hoy(state, code)
        if end:
            marks = state.setdefault("drenajes_pendientes", {})
            marks[code] = {"franja_end": end, "fecha": hoy, "hecho": True}
        else:
            consume_drenaje(state, code)


def _any_turno_activo(state: dict) -> bool:
    """Alguna franja permite tomar leads: la del monitor (a nombre del
    usuario logueado), la de una persona del equipo cuya franja cubra
    alguna bandeja habilitada, o una que recién cerró dentro de la
    ventana de gracia. Una franja sin cobertura sobre las bandejas
    encendidas —propia o de equipo— no habilita la toma en ellas.
    """
    enabled_codes = _bandeja_codes_disponibles(state)
    if _turno_propio_activo(state, enabled_codes or None):
        return True
    if not enabled_codes:
        # Sin bandejas encendidas el pause sin_bandejas decide después.
        if _encargada_activa(state.get("equipo")) is not None:
            return True
    elif _encargada_activa(state.get("equipo"), bandeja=enabled_codes) is not None:
        return True
    # Gracia post-cierre: solo la toma por lead (REQ-817) decide qué se
    # puede tomar — acá solo se mantiene vivo el ciclo una lectura más.
    return _turno_recien_terminado(state, enabled_codes or None)


def _monitor_history_dir(config: dict) -> Path:
    # Los tests la redirigen con DOCUMENTADOR_HISTORY_DIR para no escribir
    # eventos sintéticos en el historial real de la PC (ver prueba I01).
    override = os.environ.get("DOCUMENTADOR_HISTORY_DIR")
    if override:
        return Path(override)
    return ROOT / config.get("ui_output_directory", "ui_output") / "monitor_history"


def _history_origen(config: dict, state: dict) -> dict:
    return monitor_history.make_origen(state.get("bot_owner") or "", app_version())


def _record_power(config: dict, state: dict, motivo: str) -> None:
    """Evento ``power``: encendido/apagado, solo_listar y arranques."""
    monitor_history.append_event(
        _monitor_history_dir(config),
        "power",
        origen=_history_origen(config, state),
        estado="on" if state.get("enabled") else "off",
        motivo=motivo,
        solo_listar=bool(state.get("solo_listar")),
    )


def _evaluar_alertas(config: dict, state: dict) -> None:
    """Vigía de alertas de causa conocida: evalúa las reglas sobre el estado
    actual y deja una sola activa por código. El aviso de Windows solo suena
    al activarse; cada transición queda en el historial como evento
    ``alerta`` y la UI se entera por el broadcast de ``monitor_state``."""
    ahora = time.time()
    hdir = _monitor_history_dir(config)
    origen = _history_origen(config, state)
    cambios = False

    def activar(codigo: str) -> None:
        nonlocal cambios
        if activar_alerta(state, codigo, ALERTA_MENSAJES[codigo], ahora):
            cambios = True
            monitor_history.registrar_alerta(hdir, codigo, "activa", origen=origen)
            if state.get("notificar", True):
                windows_toast("Monitor de Bandeja", ALERTA_MENSAJES[codigo])

    def resolver(codigo: str) -> None:
        nonlocal cambios
        resuelta = resolver_alerta(state, codigo, ahora)
        if resuelta is not None:
            cambios = True
            monitor_history.registrar_alerta(
                hdir, codigo, "resuelta", origen=origen, duracion_s=resuelta["duracion_s"]
            )

    encendido = bool(state.get("enabled"))
    en_franja = bool(_any_turno_activo(state))
    sin_ciclo = time.monotonic() - last_ok_cycle_monotonic
    if sin_vigilancia(sin_ciclo, en_franja=en_franja, encendido=encendido):
        activar(ALERTA_SIN_VIGILANCIA)
    else:
        resolver(ALERTA_SIN_VIGILANCIA)

    if encendido and state.get("paused_reason") == PAUSE_SESSION_LOST:
        activar(ALERTA_SESION_VENCIDA)
    else:
        resolver(ALERTA_SESION_VENCIDA)

    if browser_restart_failed:
        activar(ALERTA_REINICIO_FALLIDO)
    else:
        resolver(ALERTA_REINICIO_FALLIDO)

    warming = estado_calentamiento(config)
    if warming == "calentamiento_fallido":
        activar(ALERTA_CALENTAMIENTO_FALLIDO)
    elif warming == "listo":
        resolver(ALERTA_CALENTAMIENTO_FALLIDO)

    if cambios:
        monitor_write_state(config, state)
        broadcast_event(
            {"type": "monitor_state", "alertas": alertas_activas(state)}
        )


def _record_cycle_history(
    config: dict,
    state: dict,
    events: list[dict],
    dur_s: float | None,
    *,
    en_franja: bool,
    pausa: str | None = None,
    cycle_error: str | None = None,
    mensaje: str = "",
    drenaje: bool = False,
) -> None:
    """Vuelca el ciclo al historial: evento ``cycle`` con conteos por
    bandeja, un ``lead`` por resultado y ``error`` por bandeja caída o
    ciclo fallido. Best-effort: cada append ya traga sus errores de I/O."""
    hdir = _monitor_history_dir(config)
    origen = _history_origen(config, state)
    scans = {e.get("bandeja") or "?": e for e in events if e.get("type") == "bandeja_scan"}
    tomados: dict[str, int] = {}
    for e in events:
        if e.get("type") == "lead_result" and e.get("status") == STATUS_TOMADO:
            bandeja = e.get("bandeja") or "?"
            tomados[bandeja] = tomados.get(bandeja, 0) + 1
    bandejas = [
        {
            "bandeja": code,
            "rows": scan.get("rows"),
            "sin_asignar": scan.get("unassigned"),
            "tomados": tomados.get(code, 0),
        }
        for code, scan in scans.items()
    ]
    monitor_history.append_event(
        hdir,
        "cycle",
        origen=origen,
        dur_s=dur_s,
        ok=cycle_error is None,
        en_franja=en_franja,
        pausa=pausa or "",
        bandejas=bandejas,
        error=cycle_error or "",
        drenaje=drenaje,
    )
    now = datetime.now()
    for e in events:
        if e.get("type") == "lead_result":
            entry = e.get("entry") or {}
            created = creation_moment_local(entry.get("details"))
            latencia = (now - created).total_seconds() if created else None
            monitor_history.append_event(
                hdir,
                "lead",
                origen=origen,
                at=entry.get("at") or "",
                lead_id=entry.get("lead_id") or "",
                bandeja=e.get("bandeja") or "",
                status=e.get("status") or "",
                created_at=created.isoformat(timespec="seconds") if created else "",
                latencia_s=round(latencia, 1) if latencia is not None else None,
                asignado_a=entry.get("asignado_a") or "",
            )
        elif e.get("type") == "bandeja_error":
            monitor_history.append_event(
                hdir,
                "error",
                origen=origen,
                clase=str(e.get("error") or ""),
                bandeja=e.get("bandeja") or "",
                mensaje=str(e.get("detalle") or e.get("error") or "")[:200],
            )
    if cycle_error:
        monitor_history.append_event(
            hdir,
            "error",
            origen=origen,
            clase=cycle_error,
            bandeja="",
            mensaje=mensaje[:200],
        )


def _monitor_cycle(config: dict, force: bool = False) -> list[dict]:
    """Cuerpo del ciclo. ``force`` ignora el toggle (revisión manual) pero
    las franjas se respetan siempre: sin turno vigente el ciclo corre en
    modo prueba — lista ``detectado`` sin tocar el lead."""
    state = monitor_read_state(config)
    pre_results = {r.get("lead_id"): r for r in state.get("results", []) if r.get("lead_id")}
    if not force and not state["enabled"]:
        return []
    turno_activo = _any_turno_activo(state)
    enabled_codes = _bandeja_codes_disponibles(state)
    # Drenaje post-cierre por obligación, no por tiempo: una franja que
    # cerró sin scan posterior deja marca persistida y el próximo tick la
    # corre aunque la ventana de gracia haya expirado (ciclo trabado) u
    # horas después (server apagado al cierre).
    pendientes = _actualizar_drenajes(state, turno_activo=turno_activo, enabled_codes=enabled_codes)
    drenaje_cycle = bool(pendientes) and not turno_activo
    pause_reason = None
    if live_operations() and not TURNOS_ACTIVOS:
        pause_reason = PAUSE_RUN_ACTIVO
    elif not force and not turno_activo and not pendientes:
        pause_reason = PAUSE_FUERA_DE_HORARIO
    elif not any(b["enabled"] for b in state["bandejas"]):
        pause_reason = PAUSE_SIN_BANDEJAS
    elif estado_calentamiento(config) == "calentando":
        # El navegador recién reiniciado aún restaura pestañas: adjuntar
        # ahora es lo que wedgea el puerto. El ciclo se pausa igual que
        # fuera_de_horario y solo se retoma cuando el estado pase a listo.
        pause_reason = PAUSE_CALENTANDO
    if pause_reason:
        touch_cycle(state, pause_reason)
        monitor_write_state(config, state)
        _record_cycle_history(config, state, [], None, en_franja=False, pausa=pause_reason)
        # Sin broadcast la UI queda con la tarjeta de un estado viejo: la
        # pausa no emite cycle_start/end, es el único aviso que recibe la vista.
        broadcast_event({"type": "monitor_state", "paused_reason": pause_reason})
        return []
    if state.get("paused_reason"):
        # La pausa persistida es del ciclo anterior: el ciclo que arranca
        # tarda (arranque en frío + reporte) y mientras corre la tarjeta
        # seguiría diciendo p. ej. "fuera de horario" aunque ya esté en
        # franja — el motivo se limpia al empezar, no al terminar.
        state["paused_reason"] = None
        monitor_write_state(config, state)
        broadcast_event({"type": "monitor_state", "paused_reason": None})
    # Con turnos activos el ciclo no se pausa por un bot: espera el testigo
    # del navegador (prioridad monitor) y corre apenas el bot libera su lead.
    testigo = None
    cortar_latido = None
    if TURNOS_ACTIVOS:
        testigo = open_lease(config)
        cortar_latido = acquire_wait(testigo, "monitor", "monitor", ESPERA_TURNO_SEGUNDOS)
        if cortar_latido is None:
            touch_cycle(state, PAUSE_ESPERA_TURNO)
            monitor_write_state(config, state)
            _record_cycle_history(config, state, [], None, en_franja=False, pausa=PAUSE_ESPERA_TURNO)
            broadcast_event({"type": "monitor_state", "paused_reason": PAUSE_ESPERA_TURNO})
            return []
    if force and not turno_activo:
        # Revisión manual sin turno vigente: nunca toca leads — corre en
        # modo prueba y los lista como `detectado` (reprocesables cuando
        # una franja quede activa). No se persiste el flag.
        state["solo_listar"] = True
    timeout_seconds = int(config.get("timeouts", {}).get("page_load_seconds", 30))
    driver = None
    cycle_dur: float | None = None
    cycle_error_msg = ""
    reinicio_pendiente = False
    global monitor_cycle_active
    try:
        monitor_cycle_active = True
        broadcast_event({"type": "monitor", "status": "cycle_start"})
        browser, executable = detect_browser(config["browser"])
        debugger_address = config.get("debugger_address", "127.0.0.1:9222")
        driver = _monitor_driver(config, browser, executable, debugger_address)
        # monitor_url primero: tras un Pick Up la ventana queda en el Lead,
        # no en el reporte — es la pista más precisa para adoptarla.
        adopt_urls = [state["monitor_url"]] if state.get("monitor_url") else []
        adopt_urls += [b["url"] for b in state["bandejas"] if b.get("enabled") and b.get("url")]
        ensure_monitor_window(driver, adopt_urls=adopt_urls, debugger_address=debugger_address)
        # diag_dir: screenshots de "sin_panel" van a ui_output para revisión.
        diag_dir = ROOT / config.get("ui_output_directory", "ui_output")
        cycle_start = time.monotonic()
        events = run_cycle(driver, config, state, timeout_seconds, diag_dir=diag_dir)
        cycle_dur = round(time.monotonic() - cycle_start, 2)
        _registrar_drenajes_escaneados(state, events, enabled_codes)
        # La URL final (reporte o Lead tras un Pick Up) identifica la ventana
        # si el navegador se reinicia y la restauración la recupera. Si la
        # pestaña quedó cerrada el sondeo muere: no amerita error de ciclo.
        try:
            final_url = driver.current_url
        except Exception:  # noqa: BLE001 — sondeo best-effort: pestaña cerrada o sesión sin driver
            final_url = ""
        if final_url:
            state["monitor_url"] = final_url
        touch_cycle(state)
        _note_browser_failure(False, config)
        global last_ok_cycle_monotonic
        last_ok_cycle_monotonic = time.monotonic()
    except Exception as error:  # noqa: BLE001 — un ciclo fallido espera al siguiente
        reason = (
            "navegador_trabado"
            if isinstance(error, BrowserAttachError) or is_driver_wedge(error)
            else f"error:{type(error).__name__}"
        )
        if reason == "navegador_trabado":
            _drop_monitor_driver_async()
        touch_cycle(state, reason)
        print(f"[monitor] ciclo falló ({reason}): {error}", flush=True)
        events = [{"type": "cycle_error", "error": type(error).__name__, "reason": reason}]
        cycle_error_msg = str(error)[:200]
        if reason == "navegador_trabado":
            # El conteo que puede disparar el auto-reinicio espera a que el
            # turno "monitor" se libere: restart_browser hace
            # acquire_forever("reinicio") y aquí el titular sería este
            # mismo hilo — espera de un turno que nunca llega (deadlock
            # observado: holder 'monitor' + waiter 'reinicio' eternos).
            reinicio_pendiente = True
        elif driver is not None:
            # La sesión se formó: el error es posterior a conectar
            # (Salesforce, regla de negocio) y sí evidencia navegador sano.
            _note_browser_failure(False, config)
        # Fallo antes de intentar conectar (detect_browser, etc.):
        # indeterminado — la cuenta de fallos no cambia.
    finally:
        monitor_cycle_active = False
        broadcast_event({"type": "monitor", "status": "cycle_end"})
        # Sin release_driver: la sesión del monitor sobrevive entre ciclos.
        # Si falló en este ciclo, el próximo la sondea y la recrea.
        if cortar_latido is not None:
            cortar_latido()
        if testigo is not None:
            testigo.release("monitor")
            testigo.close()  # sin close el archivo queda tomado en Windows
    if reinicio_pendiente:
        _note_browser_failure(True, config)
    _record_cycle_history(
        config,
        state,
        events,
        cycle_dur,
        en_franja=bool(turno_activo and not state.get("solo_listar")),
        cycle_error=(events[0]["error"] if events and events[0].get("type") == "cycle_error" else None),
        mensaje=cycle_error_msg,
        drenaje=drenaje_cycle,
    )
    if any(e.get("type") == PAUSE_SESSION_LOST for e in events):
        touch_cycle(state, PAUSE_SESSION_LOST)
    monitor_write_state(config, _merge_cycle_state(config, state, pre_results))
    # Empuja el resultado del ciclo (pausa limpiada o motivo nuevo) para que
    # la tarjeta de estado se actualice sin esperar un reload de la página.
    broadcast_event(
        {
            "type": "monitor_state",
            "paused_reason": state.get("paused_reason"),
            "last_cycle_at": state.get("last_cycle_at"),
        }
    )
    # Toast nativo: una línea por lead — ✅ a quién quedó asignado,
    # ❌/⚠️ si hubo error, 🔔 detectados nuevos — con el método de
    # contacto elegido cuando el lead lo declara. Sin cambio no re-suena.
    lines = _lead_toast_lines(events, pre_results)
    if lines and state.get("notificar", True):
        shown = lines if len(lines) <= 3 else lines[:2] + [f"… y {len(lines) - 2} lead(s) más"]
        windows_toast("Monitor de Bandeja", "\n".join(shown))
    for event in events:
        if event.get("type") == "lead_result":
            entry = event.get("entry") or {}
            print(
                f"[monitor] {event.get('bandeja')} lead {mask_lead_id(entry.get('lead_id'))}"
                f" -> {event.get('status')}"
                + (f" (finalización: {entry['finalizacion']})" if entry.get("finalizacion") else ""),
                flush=True,
            )
        elif event.get("type") == "bandeja_error":
            # Hoy solo iba por SSE: sin log la bandeja caída era invisible.
            print(
                f"[monitor] {event.get('bandeja')} bandeja_error: {event.get('error')}",
                flush=True,
            )
        elif event.get("type") == "bandeja_scan":
            # Resumen de la lectura: si "sin asignar" queda en 0 con filas
            # visibles, los propietarios vistos delatan un nombre de cola
            # mal configurado (o que la bandeja no tiene QUALIF ahora).
            owners = ", ".join(event.get("owners_seen") or [])
            skipped = event.get("skipped_status")
            without_id = event.get("owner_without_id")
            print(
                f"[monitor] {event.get('bandeja')} bandeja: {event.get('rows')} filas, "
                f"{event.get('unassigned')} sin asignar ({event.get('unassigned_owner')})"
                + (f" | {without_id} QUALIF sin ID (columnas del reporte)" if without_id else "")
                + (f" | propietarios vistos: {owners}" if not event.get("unassigned") and owners else "")
                + (f" | {skipped} omitidos por estado" if skipped else ""),
                flush=True,
            )
        broadcast_event({"type": "monitor", **event})
    return events


def monitor_loop(config: dict, stop: threading.Event) -> None:
    """Un tick por intervalo hasta que el servidor se detenga.

    Cada tick va en try/except: una excepción imprevista (estado corrupto,
    reinicio fallido) queda en el log y el hilo sobrevive para el próximo
    tick — antes una sola excepción mataba el monitor entero. Tras un fallo
    de conexión el reintento se adelanta a ``RETRY_AFTER_BROWSER_FAILURE_SECONDS``.
    """
    interval = float(config.get("monitor_interval_seconds") or MONITOR_INTERVAL_SECONDS)
    # Gracia de arranque: sin un ciclo correcto previo la alarma
    # sin_vigilancia solo puede dispararse pasados 5 min de monitoreo real.
    global last_ok_cycle_monotonic
    if not last_ok_cycle_monotonic:
        last_ok_cycle_monotonic = time.monotonic()
    while True:
        espera = RETRY_AFTER_BROWSER_FAILURE_SECONDS if consecutive_browser_failures else interval
        if stop.wait(espera):
            return
        try:
            monitor_tick(config)
        except Exception as error:  # noqa: BLE001 — el tick fallido queda en log y espera el próximo
            print(f"[monitor] tick falló: {error}", flush=True)
        try:
            _evaluar_alertas(config, monitor_read_state(config))
        except Exception as error:  # noqa: BLE001 — la vigía nunca tumba al monitor
            print(f"[monitor] vigía de alertas falló: {error}", flush=True)


def enqueue_operation(route: str) -> int:
    """Agrega la tarea a la cola de ejecución y devuelve su posición (1-based).

    Debe llamarse bajo ``run_lock``. Devuelve la posición existente si la misma
    tarea ya estaba encolada (deduplicación).
    """
    operation = ROUTE_OPERATION.get(route, route)
    for position, item in enumerate(pending_operations, start=1):
        if item["route"] == route:
            return position
    pending_operations.append(
        {
            "route": route,
            "operation": operation,
            "enqueued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )
    broadcast_event(
        {"type": "operation", "status": "encolado", "operation": operation, "position": len(pending_operations)}
    )
    return len(pending_operations)


def stop_operation(operation: str, config: dict) -> tuple[int, dict]:
    """Detiene una operación viva o encolada: kill del árbol del runner,
    limpieza de sus encoladas y release del turno del testigo.

    Kill directo, no flag cooperativo: un runner wedgeado nunca llega al
    chequeo entre leads — el kill funciona siempre. Los resultados por
    lead ya persistidos sobreviven; el lead en vuelo queda pendiente para
    la próxima corrida. La "apertura" corre en un hilo del servidor (no
    hay proceso que matar): se levanta un flag que el loop chequea entre
    leads.
    """
    detuvo = False
    if operation == "apertura":
        if apertura_activa:
            apertura_stop.set()
            detuvo = True
    with run_lock:
        proc = running_operations.pop(operation, None)
        encoladas = [item for item in pending_operations if item.get("operation") == operation]
        if encoladas:
            pending_operations[:] = [
                item for item in pending_operations if item.get("operation") != operation
            ]
            detuvo = True
    if proc is not None and proc.poll() is None:
        detuvo = True
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        # El titular "<op>-<pid>" del runner muerto queda libre al
        # instante, sin esperar el TTL del testigo. Si el release falla el
        # TTL termina liberando igual: nunca se rompe el flujo por esto.
        try:
            testigo = open_lease(config)
            testigo.release(f"{operation}-{proc.pid}")
            testigo.close()
        except Exception:  # noqa: BLE001 — liberación best-effort
            pass
    if not detuvo:
        return 409, {"error": "no hay operación en curso"}
    broadcast_event({"type": "operation", "status": "detenido", "operation": operation})
    return 200, {"status": "detenido", "operation": operation}


def _drain_pending_locked() -> None:
    """Despacha las tareas encoladas cuya condición se liberó.

    Debe llamarse bajo ``run_lock``. Las corridas repiten las sondas del
    navegador al despachar: si el puerto está muerto la tarea queda encolada
    para el próximo tick (el usuario la ve en la UI).
    """
    global monitor_cycle_active
    cfg = load_config()
    remaining = []
    for item in pending_operations:
        route = item["route"]
        operation = item["operation"]
        if route == "monitor_clear_results":
            if monitor_cycle_active or not cycle_lock.acquire(blocking=False):
                remaining.append(item)
                continue
            try:
                cfg = load_config()
                state = monitor_read_state(cfg)
                removed = clear_results(state)
                monitor_write_state(cfg, state)
                broadcast_event({"type": "monitor", "status": "results_cleared"})
                broadcast_event({"type": "operation", "status": "iniciado", "operation": operation, "removed": removed})
            except Exception as error:  # noqa: BLE001 — el error se reporta y se sigue
                broadcast_event(
                    {"type": "operation", "status": "error", "operation": operation, "motivo": str(error)[:200]}
                )
            finally:
                cycle_lock.release()
            continue
        if route == "distribucion_clear_results":
            if "distribucion" in live_operations():
                remaining.append(item)
                continue
            try:
                API_FILES["/api/distribucion-results"].unlink(missing_ok=True)
                broadcast_event({"type": "operation", "status": "iniciado", "operation": operation})
            except OSError as error:
                broadcast_event(
                    {"type": "operation", "status": "error", "operation": operation, "motivo": str(error)[:200]}
                )
            continue
        if route == "monitor_check":
            # Con turnos la revisión no espera a que termine el bot: el
            # testigo la deja entrar apenas el bot libere el lead en curso.
            if monitor_cycle_active or (live_operations() and not TURNOS_ACTIVOS):
                remaining.append(item)
                continue
            if start_manual_check(cfg):
                broadcast_event({"type": "operation", "status": "iniciado", "operation": operation})
            else:
                remaining.append(item)  # lock ocupado: reintenta el próximo tick
            continue
        if route == "restart_browser":
            # Con turnos el reinicio mismo toma el testigo en exclusivo:
            # despacharlo ya no pisa al bot porque espera el fin del lead.
            if monitor_cycle_active or (live_operations() and not TURNOS_ACTIVOS):
                remaining.append(item)
                continue
            broadcast_event({"type": "operation", "status": "iniciado", "operation": operation})
            threading.Thread(target=restart_browser, args=(cfg,), daemon=True).start()
            continue
        # Corrida encolada: su slot de operación debe estar libre y el
        # navegador respondiendo. Sin navegador sano la tarea queda encolada
        # (un solo aviso; al recuperarse despacha sola en el próximo tick).
        # Con turnos hay un solo bot a la vez (MAX_BOTS_ACTIVOS=1).
        live = live_operations()
        if operation in live or (TURNOS_ACTIVOS and live):
            remaining.append(item)
            continue
        # Navegador en calentamiento tras un reinicio: arrancar un bot contra
        # él es justo lo que wedgea el puerto (incidente del 5/12). La tarea
        # sigue encolada y despacha sola cuando el estado pase a 'listo'.
        if estado_calentamiento(cfg) == "calentando":
            remaining.append(item)
            continue
        debugger_address = cfg.get("debugger_address", "127.0.0.1:9222")
        if not (debugger_is_listening(debugger_address) and debugger_http_ready(debugger_address)):
            if not item.get("aviso"):
                item["aviso"] = True
                broadcast_event(
                    {
                        "type": "operation",
                        "status": "error",
                        "operation": operation,
                        "motivo": "el navegador del bot no responde; la tarea sigue encolada",
                    }
                )
            remaining.append(item)
            continue
        if not start_operation_run(route, cfg):
            # Cola inválida o congelado fallido: queda encolada para el
            # próximo tick — el error ya se emitió como evento.
            remaining.append(item)
    pending_operations[:] = remaining


def start_operation_run(route: str, cfg: dict) -> bool:
    """Arranca el runner de ``route`` encolada.

    Debe llamarse bajo ``run_lock`` con el navegador ya sondeado. Emite un
    evento de error si no puede arrancar (sin respuesta HTTP porque el
    despacho es asíncrono).
    """
    operation = ROUTE_OPERATION[route]
    queue_directory = ROOT / cfg["queue_directory"]
    queue_directory.mkdir(parents=True, exist_ok=True)
    run_id = "run_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + secrets.token_hex(3)
    _code, error = _start_run(route, cfg, queue_directory, run_id)
    if error:
        broadcast_event({"type": "operation", "status": "error", "operation": operation, "motivo": error})
        return False
    broadcast_event({"type": "operation", "status": "iniciado", "operation": operation, "run_id": run_id})
    return True


def _ensure_browser_ready(cfg: dict, route: str) -> str | None:
    """Sonda el navegador dedicado y lo reinicia una vez si el puerto trabó.

    Devuelve el mensaje de error o ``None`` cuando el navegador está listo.
    La rama agent-browser del laboratorio no usa WebDriver: con que el
    endpoint CDP responda alcanza (la CLI se adjunta sola).
    """
    debugger_address = cfg.get("debugger_address", "127.0.0.1:9222")
    if not debugger_is_listening(debugger_address):
        return (
            "El navegador dedicado del bot no está abierto. "
            "Abrilo con INICIAR.bat o el botón 'Reiniciar navegador del bot' y volvé a intentar."
        )
    selenium_probe = debugger_session_attachable
    if route == "/run-laboratorio":
        try:
            lab_payload = json.loads(
                (ROOT / cfg.get("queue_directory", "queues") / ACTIVE_LABORATORY_QUEUE).read_text(encoding="utf-8")
            )
            if validate_laboratory_queue(lab_payload).get("engine", "") == "agent_browser":
                selenium_probe = lambda cfg_, addr_: True  # noqa: E731
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    # Un ciclo correcto del monitor en los últimos 180 s ya probó que el
    # navegador acepta sesiones: la sonda de adjunte (que cuesta un
    # NEW_SESSION y un chromedriver) se puede omitir.
    ciclo_reciente = time.monotonic() - last_ok_cycle_monotonic < 180
    if debugger_http_ready(debugger_address) and (ciclo_reciente or selenium_probe(cfg, debugger_address)):
        return None
    # Nunca reiniciar con operaciones vivas: tumbaría el navegador que el
    # bot en curso está usando. La corrida se encola y se informa el motivo.
    if live_operations():
        return (
            "El navegador del bot no responde pero hay una operación en curso; "
            "no se reinicia mientras corre. Reintentá cuando termine."
        )
    restart_browser(cfg)
    if debugger_http_ready(debugger_address) and selenium_probe(cfg, debugger_address):
        return None
    return (
        "El puerto de depuración del navegador dedicado quedó trabado y el "
        "reinicio automático no lo recuperó. Cerrá la ventana del bot y abrila con INICIAR.bat."
    )


def _start_run(route: str, cfg: dict, queue_directory: Path, run_id: str) -> tuple[int, str | None]:
    """Congela la cola de ``route`` y lanza su runner en ``running_operations``.

    Devuelve ``(status, error)``: error ``None`` cuando el proceso arrancó.
    Lo usa el POST /run* directo y el despachador de la cola de ejecución.
    """
    operation = ROUTE_OPERATION[route]
    if route == "/run-close":
        active_path = queue_directory / ACTIVE_CLOSE_QUEUE
        try:
            validate_close_queue(json.loads(active_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return 400, f"Cola de cierre inválida: {error}"
        try:
            frozen_path = freeze_active_close_queue(queue_directory, run_id)
        except OSError:
            return 500, "no se pudo congelar la cola de cierre"
        command = [
            sys.executable,
            str(ROOT / "run_close_queue.py"),
            "--auto",
            "--run-id",
            run_id,
            "--results",
            str(queue_directory / "cola_cierre_activa.resultado.json"),
            str(frozen_path),
        ]
    elif route == "/run-distribucion":
        active_path = queue_directory / ACTIVE_DISTRIBUCION_QUEUE
        try:
            validate_distribucion_queue(json.loads(active_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return 400, f"Cola de distribución inválida: {error}"
        try:
            frozen_path = freeze_active_distribucion_queue(queue_directory, run_id)
        except OSError:
            return 500, "no se pudo congelar la cola de distribución"
        # Los previos se congelan por run para el historial. El borrado del
        # activo lo hace el runner recién cuando el navegador conectó: si la
        # corrida ni arranca (adjunte wedgeado, cola inválida) la última
        # lista queda visible en la UI (caso real 14-dic: runner muerto en
        # create_driver y la UI sin resultados pese a haberlos).
        freeze_resultados_por_run(
            queue_directory / "cola_distribucion_activa.resultado.json", queue_directory, "distribucion"
        )
        command = [
            sys.executable,
            str(ROOT / "run_distribucion_queue.py"),
            "--auto",
            "--run-id",
            run_id,
            "--results",
            str(queue_directory / "cola_distribucion_activa.resultado.json"),
            str(frozen_path),
        ]
    elif route == "/run-laboratorio":
        active_path = queue_directory / ACTIVE_LABORATORY_QUEUE
        try:
            validate_laboratory_queue(json.loads(active_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return 400, f"Cola del laboratorio inválida: {error}"
        try:
            frozen_path = freeze_queue(
                active_path,
                queue_directory / f"laboratorio_{run_id}.json",
                run_id,
            )
        except OSError:
            return 500, "no se pudo congelar la cola del laboratorio"
        # Resultados limpios por corrida: el runner appendea JSONL y la UI no
        # debe mezclar ejecuciones (reanudar reusa la misma cola). Los previos
        # se congelan por run para el historial (el runner también lo hace al
        # terminar; esto cubre corridas que no llegaron al final). El borrado
        # del activo lo hace el runner ya dentro, con la corrida en marcha.
        results_path = queue_directory / "cola_laboratorio_activa.resultado.json"
        freeze_resultados_por_run(results_path, queue_directory, "laboratorio", jsonl=True)
        command = [
            sys.executable,
            str(ROOT / "run_laboratory_queue.py"),
            "--auto",
            "--run-id",
            run_id,
            "--results",
            str(results_path),
            "--metrics",
            str(queue_directory / "cola_laboratorio_activa.metricas.json"),
            str(frozen_path),
        ]
    elif route == "/run-lectura":
        active_path = queue_directory / ACTIVE_LECTURA_QUEUE
        try:
            validate_lectura_queue(json.loads(active_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError) as error:
            return 400, f"Cola de lectura inválida: {error}"
        try:
            frozen_path = freeze_active_lectura_queue(queue_directory, run_id)
        except OSError:
            return 500, "no se pudo congelar la cola de lectura"
        command = [
            sys.executable,
            str(ROOT / "run_read_intentos_queue.py"),
            "--auto",
            "--run-id",
            run_id,
            "--results",
            str(queue_directory / "cola_lectura_activa.resultado.json"),
            "--metrics",
            str(queue_directory / "cola_lectura_activa.metricas.json"),
            str(frozen_path),
        ]
    else:
        try:
            frozen_path = freeze_active_queue(queue_directory, run_id)
        except OSError:
            return 500, "no se pudo congelar la cola activa"
        try:
            load_queue_file(str(frozen_path), queue_directory)
        except (OSError, ValueError):
            return 400, "Cola de documentación vacía o inválida. Revisá los intentos pendientes."
        command = [
            sys.executable,
            str(ROOT / "run_document_queue.py"),
            "--auto",
            "--run-id",
            run_id,
            "--results",
            str(queue_directory / "cola_activa.resultado.json"),
            "--snapshots",
            str(ROOT / cfg.get("ui_output_directory", "ui_output") / "cola_activa.snapshots.json"),
            "--metrics",
            str(queue_directory / "cola_activa.metricas.json"),
            str(frozen_path),
        ]
    # Si la corrida anterior del mismo tipo terminó entre ticks del watcher,
    # se emite su run_finished acá: sin esto el evento se pierde al pisar la
    # entrada y la UI no muestra el resumen de esa corrida.
    stale = running_operations.pop(operation, None)
    if stale is not None and stale.poll() is not None:
        broadcast_event({"type": "run_finished", "operation": operation, "exit_code": stale.returncode})
    running_operations[operation] = subprocess.Popen(command, cwd=str(ROOT))
    return 200, None


def run_status_watcher(stop: threading.Event) -> None:
    """Emite un evento por cada corrida que termina y drena la cola de tareas.

    Reemplaza el polling de la UI: el estado del bot llega por SSE en el momento
    del cambio en vez de releerse cada pocos segundos. Con operaciones en
    paralelo cada una reporta su propio ``run_finished``.
    """
    while not stop.wait(RUN_STATUS_POLL_SECONDS):
        with run_lock:
            finished = [op for op, proc in running_operations.items() if proc.poll() is not None]
            for op in finished:
                proc = running_operations.pop(op)
                broadcast_event({"type": "run_finished", "operation": op, "exit_code": proc.returncode})
            _drain_pending_locked()


def app_version() -> str:
    """Versión de la app: única fuente ``APP_VERSION`` en la página principal."""
    try:
        match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', UI_PAGE.read_text(encoding="utf-8"))
    except OSError:
        match = None
    return match.group(1) if match else "desconocida"


def freeze_resultados_por_run(results_path: Path, queue_directory: Path, prefix: str, jsonl: bool = False) -> None:
    """Copia los resultados activos a un archivo por corrida antes de limpiar
    el activo: el historial no pierde la corrida anterior. Idempotente: una
    corrida ya congelada no se duplica."""
    try:
        data = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, list):
        return
    por_run: dict[str, list] = {}
    for item in data:
        if isinstance(item, dict):
            por_run.setdefault(str(item.get("run_id") or "sin_run"), []).append(item)
    for run_id, items in por_run.items():
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", run_id)[:80] or "sin_run"
        target = queue_directory / f"{prefix}_{safe}.resultado.jsonl" if jsonl else queue_directory / f"{prefix}_{safe}.resultado.json"
        existing: list = []
        if jsonl:
            try:
                for line in target.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        try:
                            existing.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            except OSError:
                pass
        else:
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                existing = loaded if isinstance(loaded, list) else []
            except (OSError, ValueError):
                pass
        seen = {json.dumps(e, sort_keys=True, ensure_ascii=False) for e in existing}
        merged = existing + [e for e in items if json.dumps(e, sort_keys=True, ensure_ascii=False) not in seen]
        try:
            if jsonl:
                target.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in merged), encoding="utf-8")
            else:
                target.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


def freeze_queue(active_path: Path, frozen_path: Path, run_id: str) -> Path:
    """Copia una cola activa a un archivo inmutable identificado por ``run_id``.

    El runner trabaja sobre esa copia: un ``PUT`` posterior solo prepara el
    borrador de la próxima tanda sin alterar la ejecución en curso.
    """
    try:
        payload = json.loads(active_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    frozen = {
        **payload,
        "run_id": run_id,
        "frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    frozen_path.write_text(json.dumps(frozen, indent=2, ensure_ascii=False), encoding="utf-8")
    return frozen_path


def freeze_active_queue(queue_directory: Path, run_id: str) -> Path:
    """Congela la cola de documentación activa (``cola_activa.json``)."""
    return freeze_queue(queue_directory / ACTIVE_QUEUE, queue_directory / f"{run_id}.json", run_id)


def freeze_active_close_queue(queue_directory: Path, run_id: str) -> Path:
    """Congela la cola de cierre activa (``cola_cierre_activa.json``)."""
    return freeze_queue(
        queue_directory / ACTIVE_CLOSE_QUEUE,
        queue_directory / f"cierre_{run_id}.json",
        run_id,
    )


def freeze_active_lectura_queue(queue_directory: Path, run_id: str) -> Path:
    """Congela la cola de lectura activa (``cola_lectura_activa.json``)."""
    return freeze_queue(
        queue_directory / ACTIVE_LECTURA_QUEUE,
        queue_directory / f"lectura_{run_id}.json",
        run_id,
    )


def freeze_active_distribucion_queue(queue_directory: Path, run_id: str) -> Path:
    """Congela la cola de distribución activa (``cola_distribucion_activa.json``)."""
    return freeze_queue(
        queue_directory / ACTIVE_DISTRIBUCION_QUEUE,
        queue_directory / f"distribucion_{run_id}.json",
        run_id,
    )


def find_listening_pid(port: str) -> str | None:
    """Devuelve el PID que escucha en el puerto local indicado, si existe."""
    try:
        output = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(f":{port}"):
            return parts[4]
    return None


def dedicated_profile_pids(profile_directory: Path) -> list[str]:
    """PIDs de msedge.exe/chrome.exe corriendo con el ``--user-data-dir`` dedicado.

    Cubre el caso de un navegador del perfil vivo pero sin escuchar el puerto
    esperado (p. ej. uno lanzado por WebDriver con ``--remote-debugging-port=0``):
    la búsqueda por puerto no lo ve y el reinicio quedaría con dos instancias
    sobre el mismo perfil (el segundo arranque falla por el lock).
    """
    script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -and ($_.Name -eq 'msedge.exe' -or $_.Name -eq 'chrome.exe') } | "
        'ForEach-Object { "$($_.ProcessId)|$($_.CommandLine)" }'
    )
    try:
        output = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    needle = os.path.normcase(os.path.normpath(str(profile_directory)))
    pids = []
    marker = re.compile(r"--user-data-dir=(?:\"([^\"]+)\"|'([^']+)'|(\S+))")
    for line in output.splitlines():
        pid_text, _, command_line = line.partition("|")
        match = marker.search(command_line)
        if not match:
            continue
        raw_profile = next(group for group in match.groups() if group)
        profile = os.path.normcase(os.path.normpath(raw_profile.strip()))
        if profile == needle and pid_text.strip().isdigit():
            pids.append(pid_text.strip())
    return pids


def _attach_session_once(config: dict, debugger_address: str) -> str:
    """Una sonda de adjunte: ``ok``, ``transient`` o ``wedged``.

    El timeout de 15 s de ``create_driver`` es la señal real de puerto
    trabado (``/json`` responde pero la sesión nunca se crea). Los demás
    errores —un driver anterior cerrándose o la página cargando— son
    transitorios y ameritan un reintento antes de reiniciar el navegador.
    """
    try:
        browser, executable = detect_browser(config["browser"])
        driver = create_driver(
            browser,
            executable,
            local_path(config["profile_directory"]),
            debugger_address,
        )
    except BrowserAttachError as error:
        return "wedged" if error.wedged else "transient"
    except Exception as error:  # noqa: BLE001 — cualquier fallo de adjunte cuenta como transitorio
        return "wedged" if is_driver_wedge(error) else "transient"
    release_driver(driver)
    return "ok"


def estado_calentamiento(config: dict) -> str:
    """Estado del navegador tras un reinicio (o arranque del servidor):
    ``calentando``, ``listo`` o ``calentamiento_fallido``.

    Sondas puras por HTTP (``/json``) — nada de WebDriver, para no adjuntar
    una sesión mientras el navegador restaura sus pestañas: ese adjunte
    prematuro es justo el wedge que el calentamiento evita.
    """
    segundos = time.monotonic() - browser_started_monotonic
    debugger_address = config.get("debugger_address", "127.0.0.1:9222")
    pestanas = False
    salesforce = False
    if debugger_http_ready(debugger_address):
        targets = debugger_tab_targets(debugger_address)
        pestanas = bool(targets)
        host = urlparse(config.get("salesforce_url", "")).hostname or ""
        salesforce = any(host and host in (t.get("url") or "") for t in targets)
    return evaluar_calentamiento(segundos, pestanas, salesforce)


def debugger_session_attachable(config: dict, debugger_address: str) -> bool:
    """Sonda real: que el puerto responda HTTP no basta. Cuando el depurador
    se traba, ``/json`` contesta pero Selenium nunca logra crear la sesión.

    Solo el timeout de sesión marca el puerto como trabado de inmediato; un
    fallo rápido se reintenta una vez para no reiniciar el navegador por un
    error transitorio.
    """
    outcome = _attach_session_once(config, debugger_address)
    if outcome == "ok":
        return True
    if outcome == "wedged":
        return False
    time.sleep(2.0)
    return _attach_session_once(config, debugger_address) == "ok"


def restart_browser(config: dict) -> None:
    """Reinicia el navegador del perfil dedicado: cierra el que escucha en el
    puerto de depuración y lo vuelve a abrir. Las pestañas de la app y de
    Salesforce se abren solo si faltan: si el navegador restauró su sesión,
    no se duplican."""
    # Con turnos: el testigo se toma en exclusivo (un bot en curso termina su
    # lead primero) y el epoch sube para que los bots recreen su sesión.
    # Sin tope en la espera: reiniciar sin el turno mataría el navegador a
    # mitad de un lead — peor que esperar (el TTL lo libera si el dueño muere).
    testigo = open_lease(config) if TURNOS_ACTIVOS else None
    cortar_latido = acquire_forever(testigo, "reinicio", "monitor")
    try:
        _restart_browser_body(config)
    finally:
        if testigo is not None:
            # El navegador cambió (aunque el puerto no haya abierto): las
            # sesiones viejas son inválidas y los bots deben recrearlas.
            testigo.bump_epoch()
            if cortar_latido is not None:
                cortar_latido()
            testigo.release("reinicio")
            testigo.close()


def _restart_browser_body(config: dict) -> None:
    global monitor_window_handle, browser_started_monotonic
    browser_started_monotonic = time.monotonic()
    debugger_address = config.get("debugger_address", "127.0.0.1:9222")
    port = debugger_address.rpartition(":")[2]
    # La sesión persistente y el handle de ventana apuntan al navegador que
    # se va a matar: se descartan antes para que el próximo ciclo recree.
    # El descarte es asíncrono — un quit() sobre la sesión del navegador
    # moribundo puede colgar y aquí bloquearía el reinicio entero.
    _drop_monitor_driver_async()
    monitor_window_handle = None
    _, executable = detect_browser(config["browser"])
    profile_directory = local_path(config["profile_directory"])
    pid = find_listening_pid(port)
    # Sin proceso en el puerto puede seguir vivo un Edge del perfil lanzado
    # con --remote-debugging-port=0: hay que tumbarlo por su user-data-dir
    # o el relanzamiento falla sobre el mismo perfil.
    pids = [pid] if pid else dedicated_profile_pids(profile_directory)
    for target_pid in pids:
        subprocess.run(
            ["taskkill", "/PID", target_pid, "/T", "/F"],
            capture_output=True,
            timeout=30,
        )
    if pids:
        deadline = time.monotonic() + 15
        while debugger_is_listening(debugger_address) and time.monotonic() < deadline:
            time.sleep(0.5)
        # El puerto deja de escuchar apenas muere su proceso dueño, pero los
        # demás procesos del perfil tardan más en salir: relanzar antes de
        # que desaparezcan delega el nuevo arranque al Edge que aún muere
        # (singleton del user-data-dir) y el puerto nunca abre — el loop de
        # navegador_trabado que se veía tras los reinicios programados.
        deadline = time.monotonic() + 15
        while dedicated_profile_pids(profile_directory) and time.monotonic() < deadline:
            time.sleep(0.5)
    subprocess.run(["taskkill", "/IM", "msedgedriver.exe", "/F"], capture_output=True)
    launch_persistent_browser(executable, profile_directory, debugger_address)
    if not wait_for_debugger(debugger_address):
        # Sin este aviso el reinicio "exitoso" que no levanta el puerto era
        # invisible: el loop repetía navegador_trabado sin explicar por qué.
        global browser_restart_failed
        browser_restart_failed = True
        print(
            f"[monitor] reinicio: el navegador no abrió el puerto de depuración "
            f"({debugger_address}). Revisar que Edge del perfil dedicado abra a mano.",
            flush=True,
        )
        monitor_history.append_event(
            _monitor_history_dir(config),
            "error",
            clase="reinicio_fallido",
            mensaje=f"el navegador no abrió el puerto de depuración ({debugger_address})",
        )
        broadcast_event(
            {
                "type": "monitor",
                "status": "reinicio_fallido",
                "motivo": "el navegador no abrió el puerto de depuración",
            }
        )
        return
    browser_restart_failed = False
    # /json/version responde antes de que la restauración de sesión pueble
    # las pestañas: sin esta espera se abrirían la app y Salesforce duplicadas.
    wait_for_restored_tabs(debugger_address)
    # Primera pestaña la app (lo que el operador necesita ver) y Salesforce al lado.
    urls = [f"http://127.0.0.1:{SERVER_PORT}/", config["salesforce_url"]]
    open_missing_tabs(executable, profile_directory, debugger_address, urls)
    # El relanzamiento usa about:blank como URL inicial (sin URL Edge abre
    # el NTP online que cuelga la sesión): queda sobrando cuando la
    # restauración recupera las pestañas. Se cierra solo si queda otra
    # pestaña viva — cerrar la última tumbaría el navegador entero.
    targets = debugger_tab_targets(debugger_address)
    if any(t["url"] != "about:blank" for t in targets):
        close_stuck_debugger_targets(debugger_address, url_prefixes=("about:blank",))


def write_session_file(ui_output_directory: Path, port: int, token: str) -> Path:
    """Publica puerto y token donde la UI puede leerlos (carpeta ya vinculada)."""
    ui_output_directory.mkdir(parents=True, exist_ok=True)
    session_path = ui_output_directory / SESSION_FILE
    session_path.write_text(
        json.dumps({"port": port, "token": token}, indent=2),
        encoding="utf-8",
    )
    return session_path


def make_handler(token: str, config: dict | None = None):
    class BotRequestHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_binary(self, payload: bytes, content_type: str, filename: str) -> None:
            """Descarga binaria (los .xlsx del reparto se generan en memoria)."""
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _authorized(self) -> bool:
            # Sin el token de la sesión ninguna otra página local puede disparar el bot.
            return self.headers.get("X-Bot-Token") == token

        def do_OPTIONS(self) -> None:  # preflight CORS para el header del token
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "X-Bot-Token, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, PUT")
            self.end_headers()

        def _serve_ui_page(self) -> None:
            if not UI_PAGE.is_file():
                self._send(404, {"error": "no se encontró documentador_predictivo.html"})
                return
            # Entorno: el repo tiene .git junto al HTML; el paquete instalado
            # no. La marca "DEV" del pie distingue qué instalación se está viendo.
            env = "dev" if (UI_PAGE.parent / ".git").is_dir() else "prod"
            html = (
                UI_PAGE.read_text(encoding="utf-8")
                .replace(TOKEN_PLACEHOLDER, token)
                .replace("__BOT_ENV__", env)
            )
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_api_file(self) -> None:
            route = urlparse(self.path).path
            target = API_FILES[route]
            try:
                payload = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = []
            if payload == []:
                fallback = RESULTS_FALLBACK_GLOBS.get(route)
                if fallback and fallback[0] not in live_operations():
                    payload = _latest_frozen_results(target.parent, *fallback)
            self._send(200, payload if isinstance(payload, (list, dict)) else [])

        def _query_token(self) -> str:
            return (parse_qs(urlparse(self.path).query).get("token") or [""])[0]

        def _serve_events(self) -> None:
            """SSE: EventSource no manda headers, el token llega por query."""
            if self._query_token() != token:
                self._send(403, {"error": "token inválido o ausente"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            subscriber: queue_module.Queue = queue_module.Queue()
            with event_subscribers_lock:
                event_subscribers.append(subscriber)
            try:
                self.wfile.write(b": conectado\n\n")
                self.wfile.flush()
                while True:
                    try:
                        payload = subscriber.get(timeout=SSE_HEARTBEAT_SECONDS)
                    except queue_module.Empty:
                        payload = None
                    line = (
                        b": ping\n\n"
                        if payload is None
                        else b"data: " + json.dumps(payload, ensure_ascii=False).encode() + b"\n\n"
                    )
                    self.wfile.write(line)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with event_subscribers_lock:
                    if subscriber in event_subscribers:
                        event_subscribers.remove(subscriber)

        def _monitor_payload(self) -> dict:
            state = monitor_read_state(config or load_config())
            return {
                "enabled": state["enabled"],
                "solo_listar": state["solo_listar"],
                "enviar_whatsapp": state["enviar_whatsapp"],
                "notificar": state.get("notificar", True),
                "paused_reason": state["paused_reason"],
                "last_cycle_at": state["last_cycle_at"],
                "cycle_running": monitor_cycle_active,
                "bot_running": bool(live_operations()),
                "reinicio_fallido": browser_restart_failed,
                "alertas": alertas_activas(state),
                "bandejas": state["bandejas"],
                "schedule": state["schedule"],
                "equipo": state.get("equipo", []),
                "results": state["results"][-50:],
            }

        def do_GET(self) -> None:
            route = urlparse(self.path).path
            if route in ("/", "/index.html"):
                self._serve_ui_page()
                return
            if route == "/api/events":
                self._serve_events()
                return
            if route == "/api/monitor":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                self._send(200, self._monitor_payload())
                return
            if route == "/api/ui-prefs":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                self._send(200, {"prefs": read_ui_prefs(config or load_config())})
                return
            if route == "/api/distribucion-equipo":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                self._send(200, load_equipo_reparto(equipo_reparto_path(config or load_config())))
                return
            if route == "/api/apertura/disponibles":
                # Leads tomados en apertura no consumidos, para Distribuir.
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                params = parse_qs(urlparse(self.path).query)
                self._send(
                    200,
                    {
                        "disponibles": apertura_store.disponibles(
                            _apertura_store_dir(cfg), bandeja=(params.get("bandeja") or [None])[0]
                        ),
                        "lotes": [
                            {
                                "lote_id": lote["lote_id"],
                                "bandeja": lote.get("bandeja"),
                                "desde": lote.get("desde"),
                                "hasta": lote.get("hasta"),
                                "creado": lote.get("creado"),
                                "leads": [
                                    {"lead_id": lead_id, **entry} for lead_id, entry in lote.get("leads", {}).items()
                                ],
                            }
                            for lote in apertura_store.lotes(_apertura_store_dir(cfg))
                        ],
                    },
                )
                return
            if route == "/api/laboratorio/engines":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                lab_cfg = cfg.get("agent_browser") or {}
                self._send(
                    200,
                    {
                        "selenium": True,
                        "agent_browser": agent_browser_available(str(lab_cfg.get("command") or "")),
                    },
                )
                return
            if route == "/api/laboratorio/status":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                ui_output = ROOT / cfg.get("ui_output_directory", "ui_output")
                store = LaboratoryStore(store_path_for(ui_output))
                latest = store.latest_run() or {}
                running = "laboratorio" in live_operations()
                payload = {
                    "bot_running": running,
                    "operation": "laboratorio" if running else None,
                    "latest_run": latest,
                    "runs": store.recent_runs(20),
                }
                # Heartbeat del worker: sin progreso > presupuesto por lead =
                # corrida colgada aunque el proceso siga vivo (watchdog caído
                # o hang fuera del presupuesto).
                progress_path = progress_path_for(
                    ROOT / cfg["queue_directory"] / "cola_laboratorio_activa.resultado.json"
                )
                progress = {}
                try:
                    progress = json.loads(progress_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                if running and progress:
                    payload["progreso"] = progress
                    payload["sin_progreso"] = is_progress_stale(
                        progress.get("updated_at", ""), timeout_seconds=lead_timeout_seconds(cfg)
                    )
                campaign_id = str((latest or {}).get("campaign_id") or "")
                if campaign_id:
                    payload["operations"] = store.counts_for_campaign(campaign_id)
                self._send(200, payload)
                return
            if route == "/api/laboratorio/results":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                params = parse_qs(urlparse(self.path).query)
                run_id = str((params.get("run_id") or [""])[0]).strip()
                cfg = config or load_config()
                queue_directory = ROOT / cfg["queue_directory"]
                results_path = API_FILES["/api/laboratorio-results"]
                if run_id:
                    # Resultados históricos por run: nunca se pisan entre
                    # corridas. run_id se valida para no salir del directorio.
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", run_id):
                        self._send(400, {"error": "run_id inválido"})
                        return
                    results_path = queue_directory / f"laboratorio_{run_id}.resultado.jsonl"
                entries = []
                if results_path.exists():
                    for line in results_path.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line:
                            try:
                                entries.append(json.loads(line))
                            except json.JSONDecodeError:
                                continue
                # Enriquecimiento con el journal: ejes doc/send/evidencia por
                # lead para la campaña del run consultado.
                ui_output = ROOT / cfg.get("ui_output_directory", "ui_output")
                store = LaboratoryStore(store_path_for(ui_output))
                if run_id:
                    run_info = store.run_info(run_id) or {}
                    run_campaign = str(run_info.get("campaign_id") or "")
                    if run_campaign:
                        for entry in entries:
                            lead_id = str(entry.get("lead_id") or "")
                            if not lead_id:
                                continue
                            op = store.get_operation(run_campaign, lead_id)
                            if op:
                                try:
                                    evidence = json.loads(op.get("evidence") or "{}")
                                except (TypeError, ValueError):
                                    evidence = {}
                                entry["journal"] = {
                                    "doc_status": op.get("doc_status"),
                                    "send_status": op.get("send_status"),
                                    "review_reason": op.get("review_reason"),
                                    "stage": op.get("stage"),
                                    "evidence": {
                                        "outcome": evidence.get("outcome"),
                                        "reason": evidence.get("reason"),
                                    },
                                }
                self._send(200, {"results": entries})
                return
            if route == "/status":
                with run_lock:
                    live = sorted(live_operations())
                    dead = [p for p in running_operations.values() if p.poll() is not None]
                    pending = [item["operation"] for item in pending_operations]
                self._send(
                    200,
                    {
                        "running": bool(live),
                        "operations": live,
                        "operation": live[0] if live else None,
                        "exit_code": dead[0].returncode if dead else None,
                        "pending_operations": pending,
                        "monitor_cycle": monitor_cycle_active,
                        "version": app_version(),
                    },
                )
                return
            if route == "/api/historial":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                params = parse_qs(urlparse(self.path).query)
                cola = str((params.get("cola") or [""])[0]).strip()
                status_filter = str((params.get("status") or [""])[0]).strip()
                desde = str((params.get("desde") or [""])[0]).strip()
                hasta = str((params.get("hasta") or [""])[0]).strip()
                entries = history_entries(cfg)
                if cola:
                    entries = [e for e in entries if e["cola"] == cola]
                if status_filter:
                    entries = [e for e in entries if e["status"] == status_filter]
                if desde:
                    entries = [e for e in entries if e["at"][:10] >= desde[:10]]
                if hasta:
                    entries = [e for e in entries if e["at"][:10] <= hasta[:10]]
                self._send(200, {"entries": entries})
                return
            if route == "/api/monitor/historial":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                params = parse_qs(urlparse(self.path).query)
                desde = str((params.get("desde") or [""])[0]).strip()
                hasta = str((params.get("hasta") or [""])[0]).strip()
                interval = float(cfg.get("monitor_interval_seconds") or MONITOR_INTERVAL_SECONDS)
                self._send(
                    200,
                    monitor_history.aggregate(
                        _monitor_history_dir(cfg), desde=desde, hasta=hasta, interval_seconds=interval
                    ),
                )
                return
            if route == "/api/monitor/historial/export":
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                cfg = config or load_config()
                params = parse_qs(urlparse(self.path).query)
                desde = str((params.get("desde") or [""])[0]).strip()
                hasta = str((params.get("hasta") or [""])[0]).strip()
                lines = [
                    json.dumps(e, ensure_ascii=False)
                    for e in monitor_history.iter_events(_monitor_history_dir(cfg), desde, hasta)
                ]
                rango = f"{(desde or 'todo')}_a_{(hasta or 'hoy')}"
                self._send_binary(
                    ("\n".join(lines) + "\n").encode("utf-8"),
                    "application/x-ndjson",
                    f"monitor_historial_{rango}.jsonl",
                )
                return
            if route in API_FILES:
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                self._read_api_file()
                return
            if route == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            self._send(404, {"error": "ruta desconocida"})

        def _read_json_body(self) -> dict | None:
            try:
                body_length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(body_length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError):
                self._send(400, {"error": "JSON inválido"})
                return None
            return payload

        def do_PUT(self) -> None:
            route = urlparse(self.path).path
            if route == "/api/distribucion-equipo":
                # Equipo del día del reparto equitativo: [{nombre, trabaja}].
                # Se guarda entero en cada cambio (alta, baja o tilde).
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                payload = self._read_json_body()
                if payload is None:
                    return
                entries = payload.get("equipo") if isinstance(payload, dict) else payload
                try:
                    equipo = validate_equipo_reparto(entries)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                save_equipo_reparto(equipo_reparto_path(config or load_config()), equipo)
                self._send(200, equipo)
                return
            if route == "/api/ui-prefs":
                # Preferencias de UI (vista de columnas, toggles): persisten
                # del lado del servidor para que sigan al usuario aunque
                # cambie de navegador o el perfil borre el localStorage.
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                payload = self._read_json_body()
                if payload is None:
                    return
                incoming = payload.get("prefs") if isinstance(payload, dict) else None
                if not isinstance(incoming, dict):
                    self._send(400, {"error": "se esperaba un objeto 'prefs'"})
                    return
                bad_keys = [key for key in incoming if not isinstance(key, str) or not PREF_KEY_PATTERN.match(key)]
                if bad_keys:
                    self._send(400, {"error": f"claves de preferencia inválidas: {bad_keys[:3]}"})
                    return
                cfg = config or load_config()
                prefs = read_ui_prefs(cfg)
                prefs.update(incoming)
                try:
                    serialized = json.dumps(prefs, ensure_ascii=False)
                except (TypeError, ValueError):
                    self._send(400, {"error": "valores no serializables"})
                    return
                if len(serialized.encode("utf-8")) > UI_PREFS_MAX_BYTES:
                    self._send(413, {"error": "preferencias demasiado grandes"})
                    return
                write_ui_prefs(cfg, prefs)
                self._send(200, {"status": "guardado"})
                return
            if route in ("/api/monitor/config", "/api/monitor/schedule", "/api/monitor/equipo"):
                if not self._authorized():
                    self._send(403, {"error": "token inválido o ausente"})
                    return
                payload = self._read_json_body()
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    self._send(400, {"error": "se esperaba un objeto JSON"})
                    return
                cfg = config or load_config()
                state = monitor_read_state(cfg)
                try:
                    if route == "/api/monitor/config":
                        state["bandejas"] = validate_bandejas(payload.get("bandejas"))
                    elif route == "/api/monitor/equipo":
                        equipo = validate_equipo(payload.get("equipo"))
                        franjas = [slot for member in equipo for slot in member["franjas"]]
                        sin_bandeja = next(
                            (
                                f"{m['nombre']} {s['start']}–{s['end']}"
                                for m in equipo
                                for s in m["franjas"]
                                if not s["bandejas"]
                            ),
                            None,
                        )
                        if sin_bandeja:
                            raise ValueError(f"Cada franja debe indicar al menos una bandeja ({sin_bandeja}).")
                        missing = _franjas_con_bandeja_no_disponible(state, franjas)
                        if missing:
                            raise ValueError(
                                f"Franjas apuntan a bandejas no disponibles: {', '.join(sorted(missing))}."
                            )
                        # Una sola persona por bandeja y horario: la franja
                        # de equipo no puede pisar la franja propia en la
                        # misma bandeja (el bot no sabría a quién asignar).
                        check_solape_propio_equipo(state.get("schedule") or [], equipo)
                        state["equipo"] = equipo
                    else:
                        schedule = validate_schedule(payload.get("schedule"))
                        sin_bandeja = next(
                            (f"{s['start']}–{s['end']}" for s in schedule if not s["bandejas"]),
                            None,
                        )
                        if sin_bandeja:
                            raise ValueError(f"Cada franja debe indicar al menos una bandeja ({sin_bandeja}).")
                        missing = _franjas_con_bandeja_no_disponible(state, schedule)
                        if missing:
                            raise ValueError(
                                f"Franjas apuntan a bandejas no disponibles: {', '.join(sorted(missing))}."
                            )
                        check_solape_propio_equipo(schedule, state.get("equipo") or [])
                        state["schedule"] = schedule
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                monitor_write_state(cfg, state)
                broadcast_event({"type": "monitor_state", "equipo": state["equipo"]})
                self._send(200, {"status": "guardado"})
                return
            if route not in WRITABLE_API:
                self._send(404, {"error": "ruta desconocida"})
                return
            if not self._authorized():
                self._send(403, {"error": "token inválido o ausente"})
                return
            payload = self._read_json_body()
            if payload is None:
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("leads"), list):
                self._send(400, {"error": "se esperaba un objeto con la lista 'leads'"})
                return
            try:
                # El modo de país se congela en la cola: se rechaza de entrada
                # cualquier valor que los runners no puedan interpretar.
                normalize_country(payload.get("country"))
            except ValueError as error:
                self._send(400, {"error": str(error)})
                return
            if urlparse(self.path).path == "/api/close-queue":
                try:
                    validate_close_queue(payload)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
            elif urlparse(self.path).path == "/api/distribucion-queue":
                try:
                    validate_distribucion_queue(payload)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
            elif urlparse(self.path).path == "/api/laboratorio-queue":
                try:
                    validate_laboratory_queue(payload)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
            elif urlparse(self.path).path == "/api/lectura-queue":
                try:
                    validate_lectura_queue(payload)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
            target = API_FILES[urlparse(self.path).path]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            response = {"status": "guardada", "leads": len(payload["leads"])}
            if urlparse(self.path).path == "/api/distribucion-queue":
                # Advertencia (no bloqueo): un monitor activo puede tomar los
                # mismos leads de la bandeja mientras corre el lote.
                try:
                    response["monitor_activo"] = bool(monitor_read_state(config or load_config()).get("enabled"))
                except (OSError, ValueError):
                    response["monitor_activo"] = False
            self._send(200, response)

        def do_POST(self) -> None:
            route = urlparse(self.path).path
            if not self._authorized():
                self._send(403, {"error": "token inválido o ausente"})
                return
            if route == "/api/distribucion/parse":
                # El archivo de la BD de leads se parsea en memoria y nunca
                # se persiste: la respuesta trae hojas/encabezados/filas.
                body_length = int(self.headers.get("Content-Length") or 0)
                if body_length > PARSE_MAX_BYTES:
                    self._send(413, {"error": "archivo demasiado grande"})
                    return
                payload = self._read_json_body()
                if not isinstance(payload, dict):
                    return
                filename = str(payload.get("filename") or "").strip()
                content_b64 = payload.get("content_b64")
                if not filename or not isinstance(content_b64, str) or not content_b64:
                    self._send(400, {"error": "se esperaba filename y content_b64"})
                    return
                try:
                    parsed = parse_archivo(filename, base64.b64decode(content_b64, validate=True))
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                self._send(200, parsed)
                return
            if route == "/api/distribucion/reparto":
                # Reparto equitativo del lote entre quienes trabajan hoy.
                # El algoritmo vive acá (puro, testeable con unittest); la
                # UI solo muestra las asignaciones y arma la misma cola.
                payload = self._read_json_body()
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    self._send(400, {"error": "se esperaba un objeto con 'filas' y 'trabajan'"})
                    return
                try:
                    asignaciones, resumen = repartir(payload.get("filas"), payload.get("trabajan"))
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                whatsapp_list = [
                    {"lead_id": asignacion["lead_id"], "persona": asignacion["destino"]}
                    for asignacion in asignaciones
                    if asignacion["whatsapp"]
                ]
                self._send(
                    200,
                    {
                        "asignaciones": asignaciones,
                        "resumen": resumen,
                        "whatsapp_list": whatsapp_list,
                    },
                )
                return
            if route == "/api/distribucion/exportar":
                # Exportación Excel del reparto: el .xlsx se genera en
                # memoria y viaja como descarga — nada queda persistido.
                payload = self._read_json_body()
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    self._send(400, {"error": "se esperaba un objeto con 'tipo' y 'filas'"})
                    return
                try:
                    filename, content = build_export_xlsx(payload.get("tipo"), payload.get("filas"))
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                self._send_binary(
                    content,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    filename,
                )
                return
            if route == "/api/apertura/preview":
                # Vista previa de solo lectura: clasifica los QUALIF del
                # rango pedido sin tocar ni un lead (REQ-831/832).
                payload = self._read_json_body()
                if not isinstance(payload, dict):
                    return
                try:
                    result = apertura_preview(
                        config, payload.get("bandeja"), payload.get("desde"), payload.get("hasta")
                    )
                except AperturaOcupada as error:
                    self._send(409, {"error": str(error)})
                    return
                except AperturaLecturaFallida as error:
                    self._send(502, {"error": str(error)})
                    return
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                self._send(200, result)
                return
            if route == "/api/apertura/mezclar":
                # Mezcla de Distribuir: las filas actuales + los disponibles
                # seleccionados, unificados por Lead ID (REQ-835).
                payload = self._read_json_body()
                if not isinstance(payload, dict):
                    return
                filas = payload.get("filas")
                lead_ids = payload.get("lead_ids")
                if not isinstance(filas, list) or not isinstance(lead_ids, list):
                    self._send(400, {"error": "se esperaba 'filas' y 'lead_ids' (listas)"})
                    return
                cfg = config or load_config()
                merged, resumen = mezclar_apertura(
                    filas,
                    apertura_store.disponibles(_apertura_store_dir(cfg)),
                    [str(x or "") for x in lead_ids],
                )
                self._send(200, {"filas": merged, **resumen})
                return
            if route == "/api/apertura/confirm":
                # Confirmación: solo IDs elegibles del preview, toma a nombre
                # del usuario de sesión y comprobante por lead (REQ-833/834).
                payload = self._read_json_body()
                if not isinstance(payload, dict):
                    return
                try:
                    result = apertura_confirm(config, payload.get("preview_id"), payload.get("lead_ids"))
                except AperturaOcupada as error:
                    self._send(409, {"error": str(error)})
                    return
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                    return
                self._send(200, result)
                return
            if route == "/api/monitor/clear-results":
                if not cycle_lock.acquire(blocking=False):
                    with run_lock:
                        position = enqueue_operation("monitor_clear_results")
                    self._send(
                        202,
                        {
                            "status": "encolado",
                            "position": position,
                            "mensaje": "Hay una revisión del monitor en curso: la lista se limpia apenas termine.",
                        },
                    )
                    return
                try:
                    cfg = config or load_config()
                    state = monitor_read_state(cfg)
                    removed = clear_results(state)
                    monitor_write_state(cfg, state)
                finally:
                    cycle_lock.release()
                broadcast_event({"type": "monitor", "status": "results_cleared"})
                self._send(200, {"status": "lista limpiada", "removed": removed})
                return
            if route == "/api/distribucion/clear-results":
                # El runner appendea al archivo durante la corrida: limpiar a
                # mitad mezclaría corridas — mismo motivo por el que cada run
                # arranca con el resultado borrado.
                if "distribucion" in live_operations():
                    with run_lock:
                        position = enqueue_operation("distribucion_clear_results")
                    self._send(
                        202,
                        {
                            "status": "encolado",
                            "position": position,
                            "mensaje": "La distribución está corriendo: la lista se limpia apenas termine.",
                        },
                    )
                    return
                try:
                    API_FILES["/api/distribucion-results"].unlink(missing_ok=True)
                except OSError as error:
                    self._send(500, {"error": f"no se pudo limpiar la lista: {error}"})
                    return
                self._send(200, {"status": "lista limpiada"})
                return
            if route == "/api/monitor/toggle":
                cfg = config or load_config()
                state = monitor_read_state(cfg)
                enabled = None
                if int(self.headers.get("Content-Length") or 0):
                    body = self._read_json_body()
                    if body is None:
                        return
                    enabled = body.get("enabled") if isinstance(body, dict) else None
                state["enabled"] = not state["enabled"] if enabled is None else bool(enabled)
                monitor_write_state(cfg, state)
                _record_power(cfg, state, "toggle_usuario")
                broadcast_event({"type": "monitor_state", "enabled": state["enabled"]})
                self._send(200, {"enabled": state["enabled"]})
                return
            if route == "/api/monitor/dry-run":
                cfg = config or load_config()
                state = monitor_read_state(cfg)
                solo_listar = None
                if int(self.headers.get("Content-Length") or 0):
                    body = self._read_json_body()
                    if body is None:
                        return
                    solo_listar = body.get("solo_listar") if isinstance(body, dict) else None
                state["solo_listar"] = not state["solo_listar"] if solo_listar is None else bool(solo_listar)
                monitor_write_state(cfg, state)
                _record_power(cfg, state, "solo_listar_on" if state["solo_listar"] else "solo_listar_off")
                broadcast_event({"type": "monitor_state", "solo_listar": state["solo_listar"]})
                self._send(200, {"solo_listar": state["solo_listar"]})
                return
            if route == "/api/monitor/whatsapp":
                cfg = config or load_config()
                state = monitor_read_state(cfg)
                enviar = None
                if int(self.headers.get("Content-Length") or 0):
                    body = self._read_json_body()
                    if body is None:
                        return
                    enviar = body.get("enviar_whatsapp") if isinstance(body, dict) else None
                state["enviar_whatsapp"] = not state["enviar_whatsapp"] if enviar is None else bool(enviar)
                monitor_write_state(cfg, state)
                broadcast_event({"type": "monitor_state", "enviar_whatsapp": state["enviar_whatsapp"]})
                self._send(200, {"enviar_whatsapp": state["enviar_whatsapp"]})
                return
            if route == "/api/monitor/notify":
                # Activa/pausa el toast nativo de Windows (el aviso gris del
                # navegador duplicaba este toast y se eliminó de la UI).
                cfg = config or load_config()
                state = monitor_read_state(cfg)
                notificar = None
                if int(self.headers.get("Content-Length") or 0):
                    body = self._read_json_body()
                    if body is None:
                        return
                    notificar = body.get("notificar") if isinstance(body, dict) else None
                state["notificar"] = not state["notificar"] if notificar is None else bool(notificar)
                monitor_write_state(cfg, state)
                broadcast_event({"type": "monitor_state", "notificar": state["notificar"]})
                self._send(200, {"notificar": state["notificar"]})
                return
            if route == "/api/monitor/notify-test":
                windows_toast(
                    "Monitor de Bandeja — prueba",
                    "Si ves este aviso, las notificaciones de Windows funcionan.",
                )
                self._send(200, {"ok": True})
                return
            if route == "/api/monitor/check":
                # Revisión manual: corre ya, sin importar toggle ni franja
                # horaria. Con ciclo o corrida en curso se encola (arranca
                # apenas termine) en vez de rechazar con 409.
                cfg = config or load_config()
                if monitor_cycle_active or (live_operations() and not TURNOS_ACTIVOS) or not start_manual_check(cfg):
                    with run_lock:
                        position = enqueue_operation("monitor_check")
                    self._send(
                        202,
                        {
                            "status": "encolado",
                            "position": position,
                            "mensaje": "Hay un bot o una revisión en curso: la revisión manual corre apenas termine.",
                        },
                    )
                else:
                    self._send(202, {"status": "revision en curso"})
                return
            if route == "/api/reload":
                # Reinicio intencional: el proceso sale con 0 y el guardián
                # lo relanza al instante sin contarlo como caída. Sirve para
                # recargar código recién sincronizado sin taskkill.
                self._send(200, {"status": "reiniciando el servidor"})
                threading.Timer(0.4, _force_clean_exit).start()
                return
            if route == "/api/operations/stop":
                payload = self._read_json_body()
                if payload is None:
                    return
                operation = str((payload or {}).get("operation") or "").strip()
                if not operation:
                    self._send(400, {"error": "se esperaba {'operation': '<nombre>'}"})
                    return
                status, body = stop_operation(operation, config or load_config())
                self._send(status, body)
                return
            if route == "/api/restart-browser":
                live = live_operations()
                if (live and not TURNOS_ACTIVOS) or monitor_cycle_active:
                    # El reinicio tumba el navegador compartido: se encola y
                    # corre solo apenas termine la última corrida/ciclo.
                    with run_lock:
                        position = enqueue_operation("restart_browser")
                    self._send(
                        202,
                        {
                            "status": "encolado",
                            "position": position,
                            "mensaje": "Hay tareas en curso: el navegador del bot se reinicia apenas terminen.",
                        },
                    )
                    return
                self._send(202, {"status": "reiniciando el navegador del bot"})
                threading.Thread(target=restart_browser, args=(config or load_config(),), daemon=True).start()
                return
            if route == "/api/laboratorio/control":
                # detener|reanudar sobre la campaña del laboratorio. "detener"
                # marca el diario SQLite: el runner lo consulta antes de cada
                # lead y frena en el próximo punto seguro (nunca a mitad de un
                # clic reservado).
                payload = self._read_json_body()
                if payload is None:
                    return
                action = str((payload or {}).get("action") or "").strip()
                run_id = str((payload or {}).get("run_id") or "").strip()
                cfg = config or load_config()
                ui_output = ROOT / cfg.get("ui_output_directory", "ui_output")
                store = LaboratoryStore(store_path_for(ui_output))
                if action == "detener":
                    target = run_id or str((store.active_run() or {}).get("run_id") or "")
                    if not target:
                        self._send(409, {"error": "no hay un run del laboratorio en curso"})
                        return
                    if store.request_stop(target):
                        broadcast_event({"type": "laboratorio", "status": "deteniendo", "run_id": target})
                        self._send(200, {"status": "deteniendo", "run_id": target})
                    else:
                        self._send(409, {"error": "el run indicado no está en curso"})
                    return
                if action == "reanudar":
                    # Reanudar = relanzar la cola activa: el runner omite las
                    # operaciones terminal/ambiguas del diario y continúa con
                    # las pendientes de la misma campaña.
                    route = "/run-laboratorio"
                else:
                    self._send(400, {"error": "action inválida (detener|reanudar)"})
                    return
            if route not in ROUTE_OPERATION:
                self._send(404, {"error": "ruta desconocida"})
                return
            operation = ROUTE_OPERATION[route]
            with run_lock:
                live = live_operations()
                if operation in live or (TURNOS_ACTIVOS and live):
                    # Ocupada (misma operación o cualquiera con turnos activos):
                    # se encola y arranca sola apenas termine la corrida actual
                    # (avisado por evento y en /status).
                    position = enqueue_operation(route)
                    self._send(
                        202,
                        {
                            "status": "encolado",
                            "operation": operation,
                            "position": position,
                            "mensaje": "La tarea quedó encolada: se ejecuta apenas termine la corrida actual.",
                        },
                    )
                    return
                # Sin turnos, operaciones distintas corren en paralelo: cada
                # runner usa su propia pestaña del navegador dedicado y los
                # ciclos del monitor usan su ventana fija — no se pisan.
                cfg = config or load_config()
                browser_error = _ensure_browser_ready(cfg, route)
                if browser_error:
                    self._send(503, {"error": browser_error})
                    return
                queue_directory = ROOT / "queues"
                queue_directory.mkdir(parents=True, exist_ok=True)
                run_id = "run_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + secrets.token_hex(3)
                code, error = _start_run(route, cfg, queue_directory, run_id)
                if error:
                    self._send(code, {"error": error})
                    return
            queue_name = {
                "/run-close": ACTIVE_CLOSE_QUEUE,
                "/run-distribucion": ACTIVE_DISTRIBUCION_QUEUE,
                "/run-laboratorio": ACTIVE_LABORATORY_QUEUE,
                "/run-lectura": ACTIVE_LECTURA_QUEUE,
            }.get(route, ACTIVE_QUEUE)
            self._send(202, {"status": "iniciado", "queue": queue_name, "run_id": run_id})

        def log_message(self, *_args) -> None:
            pass

    return BotRequestHandler


def main() -> int:
    config = load_config()
    ui_output_directory = ROOT / config.get("ui_output_directory", "ui_output")
    instance_lock = acquire_instance_lock(ui_output_directory)
    if instance_lock is None:
        # En Windows dos servidores podrían bindear el mismo puerto
        # (SO_REUSEADDR): el lock evita esa convivencia antes del bind.
        print("Ya hay un servidor del bot corriendo; esta instancia cierra.")
        return 0
    token = load_or_create_token(ui_output_directory)
    pendientes = apertura_store.reconciliar_en_curso(ui_output_directory / "apertura")
    if pendientes:
        print(f"[apertura] {pendientes} lead(s) en_curso pasaron a revisar tras el reinicio.")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", SERVER_PORT), make_handler(token, config))
    except OSError:
        print(f"El puerto {SERVER_PORT} ya está en uso por otro proceso; esta instancia cierra.")
        return 0
    session_path = write_session_file(ui_output_directory, SERVER_PORT, token)
    # Arranque = evento power: también cierra el tramo de una caída previa.
    _record_power(config, monitor_read_state(config), "arranque_servidor")
    print(f"Servidor del bot en http://127.0.0.1:{SERVER_PORT} (solo localhost).")
    print(f"Sesión para la UI: {session_path}")
    print("La UI dispara el bot con el botón 'Ejecutar bot'. Ctrl+C para salir.")
    monitor_thread = threading.Thread(target=monitor_loop, args=(config, monitor_stop), daemon=True)
    watcher_thread = threading.Thread(target=run_status_watcher, args=(monitor_stop,), daemon=True)
    monitor_thread.start()
    watcher_thread.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        monitor_stop.set()
        _drop_monitor_driver()
        live = live_operations()
        if live:
            print(f"Deteniendo el bot en curso ({', '.join(live)})...")
            for operation in live:
                running_operations[operation].terminate()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
