"""Soporte de las pruebas adversariales del cambio resiliencia-navegador-turnos.

Datos sintéticos, reloj virtual, modelo de referencia del testigo y simulador
de turnos. Nada de este módulo abre un navegador ni toca Salesforce.
"""

from __future__ import annotations

import json
import os
import random
import unittest
from dataclasses import dataclass, field
from pathlib import Path

RANGOS_PATH = Path(__file__).resolve().parent / "fixtures" / "rangos_normales.json"
RANGOS = json.loads(RANGOS_PATH.read_text(encoding="utf-8"))
TAREAS = RANGOS["tareas"]
PRESUPUESTOS = RANGOS["presupuestos"]

PRIORIDAD = {"monitor": 0, "apertura": 1, "bot": 1}


def fase_activa() -> int:
    """Fase del plan ya implementada, según ``ADVERSARIAL_FASE`` (0 = ninguna)."""
    return int(os.environ.get("ADVERSARIAL_FASE", "0") or 0)


def pendiente(fase: int, tarea: str):
    """Marca una prueba cuyo comportamiento llega en ``tarea`` de ``fase``.

    Mientras la fase no esté activa la prueba es un fallo esperado: la suite
    sigue en verde. Al implementar la tarea la prueba pasa, unittest lo
    reporta como éxito inesperado y la suite queda en rojo hasta que se quite
    la marca. Con ``ADVERSARIAL_FASE >= fase`` la prueba corre sin marca.
    """

    def decorar(prueba):
        prueba.tarea_del_plan = tarea
        prueba.fase_del_plan = fase
        return prueba if fase_activa() >= fase else unittest.expectedFailure(prueba)

    return decorar


def leads_sinteticos(cantidad: int, prefijo: str = "00QSYN") -> list[str]:
    """IDs de 18 caracteres con forma de Lead que no existen en Salesforce."""
    return [f"{prefijo}{indice:09d}AAA" for indice in range(cantidad)]


def duraciones(tarea: str, cantidad: int, semilla: int = 7) -> list[float]:
    """Duraciones sintéticas con la forma medida de ``tarea`` (p50, p95, max)."""
    rango = TAREAS[tarea]
    azar = random.Random(f"{tarea}-{semilla}")
    resultado = []
    for _ in range(cantidad):
        tirada = azar.random()
        if tirada < 0.5:
            valor = azar.uniform(rango["p50"] * 0.7, rango["p50"])
        elif tirada < 0.95:
            valor = azar.uniform(rango["p50"], rango["p95"])
        else:
            valor = azar.uniform(rango["p95"], rango["max"])
        resultado.append(round(valor, 1))
    return resultado


class RelojVirtual:
    """Reloj inyectable: el tiempo avanza solo cuando la prueba lo indica."""

    def __init__(self, inicio: float = 0.0):
        self.ahora = inicio

    def __call__(self) -> float:
        return self.ahora

    def avanzar(self, segundos: float) -> None:
        self.ahora += segundos


class TestigoReferencia:
    """Modelo en memoria del contrato del testigo (design.md D8).

    ``browser_lease.BrowserLease`` debe cumplir el mismo contrato; las pruebas
    de contrato corren contra ambos.
    """

    __test__ = False

    def __init__(self, clock, ttl_seconds: float = PRESUPUESTOS["caducidad_testigo_segundos"]):
        self._clock = clock
        self._ttl = ttl_seconds
        self._holder: str | None = None
        self._holder_latido = 0.0
        self._espera: dict[str, dict] = {}
        self._epoch = 0

    def _depurar_caducados(self) -> None:
        ahora = self._clock()
        if self._holder is not None and ahora - self._holder_latido > self._ttl:
            self._holder = None
        self._espera = {h: e for h, e in self._espera.items() if ahora - e["latido"] <= self._ttl}

    def try_acquire(self, holder: str, kind: str) -> bool:
        self._depurar_caducados()
        ahora = self._clock()
        if self._holder == holder:
            self._holder_latido = ahora
            return True
        entrada = self._espera.setdefault(holder, {"prioridad": PRIORIDAD[kind], "desde": ahora, "latido": ahora})
        entrada["latido"] = ahora
        if self._holder is not None:
            return False
        primero = min(self._espera, key=lambda h: (self._espera[h]["prioridad"], self._espera[h]["desde"]))
        if primero != holder:
            return False
        del self._espera[holder]
        self._holder, self._holder_latido = holder, ahora
        return True

    def release(self, holder: str) -> None:
        if self._holder == holder:
            self._holder = None

    def heartbeat(self, holder: str) -> None:
        if self._holder == holder:
            self._holder_latido = self._clock()

    def cancel(self, holder: str) -> None:
        self._espera.pop(holder, None)

    def current_holder(self) -> str | None:
        self._depurar_caducados()
        return self._holder

    def epoch(self) -> int:
        return self._epoch

    def bump_epoch(self) -> int:
        self._epoch += 1
        return self._epoch

    def heartbeat_forever(self, holder: str, interval=None):
        """Mismo contrato que ``BrowserLease``: latido en hilo aparte.

        Con reloj virtual no hay tiempo real que proteger: la parada es no-op."""
        return lambda: None

    def close(self) -> None:
        """Sin recursos que liberar (modelo en memoria)."""


class TestigoRoto(TestigoReferencia):
    """Testigo defectuoso que concede siempre: prueba que las pruebas detectan."""

    def try_acquire(self, holder: str, kind: str) -> bool:
        return True


@dataclass
class ActorMonitor:
    """Ciclo periódico del monitor: pide el testigo al vencer el intervalo."""

    duraciones_ciclo: list[float]
    intervalo: float = PRESUPUESTOS["intervalo_monitor_segundos"]
    nombre: str = "monitor"
    clase: str = "monitor"
    proximo: float = 0.0
    pedido_desde: float | None = None
    fin: float | None = None
    inicio: float = 0.0
    ciclos: list[tuple[float, float]] = field(default_factory=list)
    esperas: list[float] = field(default_factory=list)

    def trabajando(self) -> bool:
        return self.fin is not None

    def terminar(self, ahora: float, testigo) -> None:
        if self.fin is None:
            return
        testigo.heartbeat(self.nombre)
        if ahora >= self.fin:
            testigo.release(self.nombre)
            self.ciclos.append((self.inicio, ahora))
            self.proximo, self.fin = ahora + self.intervalo, None

    def pedir(self, ahora: float, testigo) -> None:
        if self.fin is not None or ahora < self.proximo or not self.duraciones_ciclo:
            return
        if self.pedido_desde is None:
            self.pedido_desde = ahora
        if testigo.try_acquire(self.nombre, self.clase):
            self.esperas.append(ahora - self.pedido_desde)
            self.inicio, self.fin = ahora, ahora + self.duraciones_ciclo.pop(0)
            self.pedido_desde = None


@dataclass
class ActorBot:
    """Bot que procesa leads de a uno: adquiere por lead y libera al terminarlo."""

    duraciones_lead: list[float]
    nombre: str = "bot"
    clase: str = "bot"
    muere_en_lead: int | None = None
    fin: float | None = None
    inicio: float = 0.0
    muerto: bool = False
    leads: list[tuple[float, float]] = field(default_factory=list)
    terminado_en: float | None = None
    epoch_visto: int = 0
    sesiones_recreadas: int = 0
    pedido_desde: float | None = None
    esperas: list[float] = field(default_factory=list)

    def trabajando(self) -> bool:
        return self.fin is not None and not self.muerto

    def terminar(self, ahora: float, testigo) -> None:
        if self.fin is None or self.muerto:
            return
        testigo.heartbeat(self.nombre)
        if ahora >= self.fin:
            testigo.release(self.nombre)
            self.leads.append((self.inicio, ahora))
            self.fin = None
            if not self.duraciones_lead:
                self.terminado_en = ahora

    def pedir(self, ahora: float, testigo) -> None:
        if self.fin is not None or self.muerto or not self.duraciones_lead:
            return
        if self.pedido_desde is None:
            self.pedido_desde = ahora
        if not testigo.try_acquire(self.nombre, self.clase):
            return
        self.esperas.append(ahora - self.pedido_desde)
        self.pedido_desde = None
        if testigo.epoch() != self.epoch_visto:
            self.epoch_visto = testigo.epoch()
            self.sesiones_recreadas += 1
        self.inicio, self.fin = ahora, ahora + self.duraciones_lead.pop(0)
        if self.muere_en_lead is not None and len(self.leads) == self.muere_en_lead:
            self.muerto = True  # deja de latir y nunca libera


@dataclass
class ResultadoSimulacion:
    violaciones_exclusion: int
    duracion_total: float
    actores: list


def simular(testigo, reloj: RelojVirtual, actores: list, hasta: float, paso: float = 1.0, eventos=None):
    """Avanza el reloj virtual y deja que cada actor termine y pida el testigo.

    Los bots piden antes que el monitor en cada paso: el orden de llamada no
    debe darle ventaja a nadie, la prioridad la decide el testigo.
    ``eventos`` es un dict ``{segundo: funcion(testigo)}`` para inyectar fallas.
    """
    violaciones = 0
    eventos = dict(eventos or {})
    orden_pedido = sorted(actores, key=lambda actor: actor.clase == "monitor")
    bots = [actor for actor in actores if isinstance(actor, ActorBot)]
    while reloj() <= hasta:
        ahora = reloj()
        for segundo in [s for s in eventos if s <= ahora]:
            eventos.pop(segundo)(testigo)
        for actor in actores:
            actor.terminar(ahora, testigo)
        for actor in orden_pedido:
            actor.pedir(ahora, testigo)
        if sum(1 for actor in actores if actor.trabajando()) > 1:
            violaciones += 1
        if bots and all(_bot_listo(bot) for bot in bots) and not any(a.trabajando() for a in actores):
            break
        reloj.avanzar(paso)
    return ResultadoSimulacion(violaciones, reloj(), actores)


def _bot_listo(bot: ActorBot) -> bool:
    return not bot.muerto and not bot.trabajando() and not bot.duraciones_lead


def latencias_de_toma(llegadas: list[float], ciclos: list[tuple[float, float]]) -> list[float | None]:
    """Segundos entre el ingreso de un lead y el fin del primer ciclo que lo ve."""
    resultado = []
    for llegada in llegadas:
        fin = next((termina for empieza, termina in ciclos if empieza >= llegada), None)
        resultado.append(None if fin is None else fin - llegada)
    return resultado


def percentil(valores: list[float], fraccion: float) -> float:
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, int(len(ordenados) * fraccion))]


class TestigoEspia(TestigoReferencia):
    """Testigo de referencia que anota cada llamada en ``bitacora``.

    Las pruebas del código productivo lo inyectan en lugar del testigo real
    para verificar el orden: adquirir → trabajar un lead → liberar.
    """

    def __init__(self, clock=None):
        import time

        super().__init__(clock or time.monotonic)
        self.bitacora: list[tuple] = []
        self._clases: dict[str, str] = {}

    def try_acquire(self, holder: str, kind: str) -> bool:
        concedido = super().try_acquire(holder, kind)
        self._clases[holder] = kind
        self.bitacora.append(("adquirir" if concedido else "esperar", kind))
        return concedido

    def release(self, holder: str) -> None:
        self.bitacora.append(("liberar", self._clases.get(holder, "")))
        super().release(holder)

    def bump_epoch(self) -> int:
        self.bitacora.append(("epoch",))
        return super().bump_epoch()


def problemas_de_cesion(bitacora: list[tuple], clase: str) -> list[str]:
    """Revisa que cada ``("lead", id)`` ocurra con el testigo tomado por
    ``clase`` y que entre dos leads el testigo se haya liberado."""
    problemas = []
    tomado = False
    liberado_desde_el_ultimo_lead = True
    for evento in bitacora:
        if evento == ("adquirir", clase):
            tomado = True
        elif evento == ("liberar", clase):
            tomado, liberado_desde_el_ultimo_lead = False, True
        elif evento[0] == "lead":
            if not tomado:
                problemas.append(f"lead {evento[1]} procesado sin el testigo")
            if not liberado_desde_el_ultimo_lead:
                problemas.append(f"lead {evento[1]} sin ceder el turno desde el lead anterior")
            liberado_desde_el_ultimo_lead = False
    if tomado:
        problemas.append("el testigo quedó tomado al terminar")
    return problemas
