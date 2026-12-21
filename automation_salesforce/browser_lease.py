"""Testigo persistente del navegador dedicado (design.md D8).

Un solo proceso a la vez envía comandos al navegador. La coordinación vive
en SQLite con ``BEGIN IMMEDIATE``: segura entre procesos y a prueba de
carreras. Prioridad ``monitor`` (0) sobre ``apertura``/``bot`` (1) y orden
de llegada entre iguales.

La conexión queda abierta por velocidad (<50 ms por adquirir+liberar) y se
libera con ``close()``, ``__exit__`` o al recolectarse el objeto — el
archivo no queda tomado en Windows.

Degradación: si el archivo no se puede abrir, el testigo opera en ``modo
solitario`` — concede siempre y registra una vez; el trabajo nunca se
bloquea por la coordinación.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

# Monitor antes que cualquier bot; entre iguales gana el que pidió primero.
PRIORIDAD = {"monitor": 0, "apertura": 1, "bot": 1}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS lease(
    id INTEGER PRIMARY KEY CHECK(id = 1),
    holder TEXT,
    heartbeat REAL NOT NULL DEFAULT 0,
    epoch INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO lease(id, holder, heartbeat, epoch) VALUES (1, NULL, 0, 0);
CREATE TABLE IF NOT EXISTS waiters(
    holder TEXT PRIMARY KEY,
    prioridad INTEGER NOT NULL,
    desde REAL NOT NULL,
    latido REAL NOT NULL
);
"""


class BrowserLease:
    """Testigo del navegador persistente en ``path`` (SQLite)."""

    def __init__(self, path: Path, clock=time.monotonic, ttl_seconds: float = 180.0):
        self._path = Path(path)
        self._clock = clock
        self._ttl = ttl_seconds
        self._conn: sqlite3.Connection | None = None
        self._solitario = False
        self._lock = threading.Lock()  # hilos del mismo proceso
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # check_same_thread=False: el latido corre en un hilo aparte
            # (heartbeat_forever) — sin esto sqlite rechaza la conexión
            # creada en otro hilo y el testigo caía a modo solitario. La
            # serialización la da self._lock en cada operación.
            self._conn = sqlite3.connect(
                str(self._path), timeout=30, isolation_level=None, check_same_thread=False
            )
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.executescript(_SCHEMA)
        except (OSError, sqlite3.Error):
            # Si el fallo fue tras connect (PRAGMA/schema), la conexión quedó
            # abierta: sin este close el archivo sigue tomado en Windows.
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
            self._solitario = True
            print(f"[lease] testigo inaccesible ({self._path}): modo solitario", flush=True)

    def close(self) -> None:
        """Cierra la conexión y suelta el archivo (seguro llamarlo dos veces)."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *_a) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def _degradar(self, error) -> None:
        """El almacenamiento falló en caliente: no bloquear el trabajo."""
        if not self._solitario:
            self._solitario = True
            print(f"[lease] testigo falló ({error}): modo solitario", flush=True)

    def _depurar(self, conn: sqlite3.Connection, ahora: float) -> None:
        conn.execute(
            "UPDATE lease SET holder = NULL WHERE holder IS NOT NULL AND ? - heartbeat > ?",
            (ahora, self._ttl),
        )
        conn.execute("DELETE FROM waiters WHERE ? - latido > ?", (ahora, self._ttl))

    def _transaccion(self):
        """BEGIN IMMEDIATE sobre la conexión; rollback garantizado al salir mal."""
        conn = self._conn
        conn.execute("BEGIN IMMEDIATE")
        return conn

    def _ejecutar(self, sentencias):
        """Corre ``sentencias(conn)`` en una transacción inmediata."""
        conn = self._transaccion()
        try:
            resultado = sentencias(conn)
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return resultado

    def try_acquire(self, holder: str, kind: str) -> bool:
        """True si ``holder`` queda como titular. Idempotente para el titular."""
        if self._solitario or self._conn is None:
            return True
        ahora = self._clock()
        prioridad = PRIORIDAD.get(kind, 1)
        with self._lock:
            try:
                def _pasos(conn):
                    self._depurar(conn, ahora)
                    actual = conn.execute("SELECT holder FROM lease WHERE id = 1").fetchone()[0]
                    if actual == holder:
                        conn.execute("UPDATE lease SET heartbeat = ? WHERE id = 1", (ahora,))
                        return True
                    conn.execute(
                        "INSERT INTO waiters(holder, prioridad, desde, latido) VALUES (?,?,?,?) "
                        "ON CONFLICT(holder) DO UPDATE SET latido = excluded.latido",
                        (holder, prioridad, ahora, ahora),
                    )
                    if actual is not None:
                        return False
                    primero = conn.execute(
                        "SELECT holder FROM waiters ORDER BY prioridad, desde LIMIT 1"
                    ).fetchone()
                    if not primero or primero[0] != holder:
                        return False
                    conn.execute("DELETE FROM waiters WHERE holder = ?", (holder,))
                    conn.execute("UPDATE lease SET holder = ?, heartbeat = ? WHERE id = 1", (holder, ahora))
                    return True

                return self._ejecutar(_pasos)
            except (OSError, sqlite3.Error) as error:
                self._degradar(error)
                return True

    def release(self, holder: str) -> None:
        """Libera solo si ``holder`` es el titular; ignorar a intrusos."""
        self._una_sentencia(
            "UPDATE lease SET holder = NULL WHERE holder = ?", (holder,)
        )

    def heartbeat(self, holder: str) -> None:
        """Renueva el latido del titular (los ajenos se ignoran)."""
        self._una_sentencia(
            "UPDATE lease SET heartbeat = ? WHERE holder = ?", (self._clock(), holder)
        )

    def cancel(self, holder: str) -> None:
        """Saca a ``holder`` de la fila de espera."""
        self._una_sentencia("DELETE FROM waiters WHERE holder = ?", (holder,))

    def _una_sentencia(self, sql: str, parametros: tuple) -> None:
        if self._solitario or self._conn is None:
            return
        with self._lock:
            try:
                self._conn.execute(sql, parametros)
            except (OSError, sqlite3.Error) as error:
                self._degradar(error)

    def current_holder(self) -> str | None:
        """Titular vigente (los caducados se depuran al consultar)."""
        if self._solitario or self._conn is None:
            return None
        ahora = self._clock()
        with self._lock:
            try:
                def _pasos(conn):
                    self._depurar(conn, ahora)
                    return conn.execute("SELECT holder FROM lease WHERE id = 1").fetchone()[0]

                return self._ejecutar(_pasos)
            except (OSError, sqlite3.Error) as error:
                self._degradar(error)
                return None

    def epoch(self) -> int:
        """Época del navegador: sube en cada reinicio coordinado."""
        if self._solitario or self._conn is None:
            return 0
        with self._lock:
            try:
                return self._conn.execute("SELECT epoch FROM lease WHERE id = 1").fetchone()[0]
            except (OSError, sqlite3.Error) as error:
                self._degradar(error)
                return 0

    def bump_epoch(self) -> int:
        """Sube la época (lo hace quien reinicia el navegador)."""
        if self._solitario or self._conn is None:
            return 0
        with self._lock:
            try:
                def _pasos(conn):
                    conn.execute("UPDATE lease SET epoch = epoch + 1 WHERE id = 1")
                    return conn.execute("SELECT epoch FROM lease WHERE id = 1").fetchone()[0]

                return self._ejecutar(_pasos)
            except (OSError, sqlite3.Error) as error:
                self._degradar(error)
                return 0

    def heartbeat_forever(self, holder: str, interval: float | None = None):
        """Latido en hilo aparte mientras se posee el testigo.

        Devuelve la función de parada: llamarla justo antes de ``release``.
        Los leads que superan el TTL no pierden el testigo a mitad."""
        stop = threading.Event()
        latido = interval or max(1.0, self._ttl / 3)

        def _latir() -> None:
            while not stop.wait(latido):
                self.heartbeat(holder)

        threading.Thread(target=_latir, daemon=True).start()
        return stop.set


def lease_path(config: dict, root: Path | None = None) -> Path:
    """Archivo del testigo: junto al resto del estado compartido de la UI."""
    if root is None:
        from salesforce_session import ROOT

        root = ROOT
    return Path(root) / (config or {}).get("ui_output_directory", "ui_output") / "browser_lease.sqlite3"


def open_lease(config: dict | None = None, root: Path | None = None) -> BrowserLease:
    """Abre el testigo del navegador. Nunca levanta: el almacenamiento
    inaccesible degrada a modo solitario dentro de ``BrowserLease``."""
    try:
        return BrowserLease(lease_path(config or {}, root))
    except Exception as error:  # noqa: BLE001 — la coordinación nunca corta el trabajo
        print(f"[lease] no se pudo abrir el testigo ({error}): modo solitario", flush=True)
        lease = BrowserLease.__new__(BrowserLease)
        lease._conn = None
        lease._solitario = True
        lease._lock = threading.Lock()
        lease._clock = time.monotonic
        lease._ttl = 180.0
        return lease


def acquire_forever(lease: BrowserLease, holder: str, kind: str, poll: float = 0.2):
    """Espera el turno hasta obtenerlo (sin tope: un lead dura <TTL).

    Devuelve la función que corta el latido; llamarla justo antes de
    ``release``. ``None`` de lease o espera cancelada ⇒ ``None``."""
    if lease is None:
        return None
    while not lease.try_acquire(holder, kind):
        time.sleep(poll)
    return lease.heartbeat_forever(holder)


def acquire_wait(lease: BrowserLease, holder: str, kind: str, timeout: float, poll: float = 0.1):
    """Espera el turno hasta ``timeout`` s. Devuelve el cortador del latido o
    ``None`` si el turno no llegó (la espera se cancela para no ocupar fila)."""
    if lease is None:
        return None
    limite = time.monotonic() + timeout
    while not lease.try_acquire(holder, kind):
        if time.monotonic() >= limite:
            lease.cancel(holder)
            return None
        time.sleep(poll)
    return lease.heartbeat_forever(holder)
