"""Pruebas adversariales de los turnos por lead (design.md D8).

Tres grupos, todos con datos sintéticos y reloj virtual, sin navegador ni
Salesforce:

- Contrato del testigo: corre contra el modelo de referencia (hoy) y contra
  ``browser_lease.BrowserLease`` (pendiente hasta la tarea 3.1).
- Simulación: monitor y bots compitiendo por el navegador, con fallas inyectadas.
- Presupuestos de desempeño: tiempos dentro de los rangos normales medidos
  (``tests/fixtures/rangos_normales.json``) y plazo de toma de 10 minutos.
"""

from __future__ import annotations

import random
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

try:
    import sinteticos as sim
except ImportError:  # corrida por id: python -m unittest tests.test_adversarial_turnos
    from tests import sinteticos as sim

TTL = sim.PRESUPUESTOS["caducidad_testigo_segundos"]
PLAZO_TOMA = sim.PRESUPUESTOS["plazo_toma_segundos"]
INTERVALO = sim.PRESUPUESTOS["intervalo_monitor_segundos"]
TAREAS_BOT = ("documentacion", "cierre", "distribucion", "lectura", "laboratorio")
PASO = 1.0
VUELTAS_POR_PROCESO = 25
TRABAJADOR = f"""
import sys, time
from pathlib import Path
import browser_lease

ruta, bitacora, nombre = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
testigo = browser_lease.BrowserLease(ruta)
for _ in range({VUELTAS_POR_PROCESO}):
    while not testigo.try_acquire(nombre, "bot"):
        time.sleep(0.005)
    with bitacora.open("a", encoding="utf-8") as archivo:
        archivo.write("entra " + nombre + chr(10))
    time.sleep(0.01)
    with bitacora.open("a", encoding="utf-8") as archivo:
        archivo.write("sale " + nombre + chr(10))
    testigo.release(nombre)
"""


class ContratoTestigo:
    """Contrato que debe cumplir cualquier implementación del testigo."""

    def crear(self, reloj, ttl=TTL):
        raise NotImplementedError

    def setUp(self):
        self.reloj = sim.RelojVirtual()

    def test_t01_un_solo_titular(self):
        testigo = self.crear(self.reloj)
        self.assertTrue(testigo.try_acquire("bot-a", "bot"))
        self.assertFalse(testigo.try_acquire("monitor", "monitor"))
        self.assertEqual(testigo.current_holder(), "bot-a")
        testigo.release("bot-a")
        self.assertTrue(testigo.try_acquire("monitor", "monitor"))

    def test_t02_el_titular_puede_volver_a_pedir(self):
        testigo = self.crear(self.reloj)
        self.assertTrue(testigo.try_acquire("bot-a", "bot"))
        self.assertTrue(testigo.try_acquire("bot-a", "bot"))

    def test_t03_el_monitor_pasa_antes_que_un_bot_que_llego_primero(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        self.reloj.avanzar(1)
        self.assertFalse(testigo.try_acquire("bot-b", "bot"))
        self.reloj.avanzar(1)
        self.assertFalse(testigo.try_acquire("monitor", "monitor"))
        testigo.release("bot-a")
        self.assertFalse(testigo.try_acquire("bot-b", "bot"))
        self.assertTrue(testigo.try_acquire("monitor", "monitor"))

    def test_t04_misma_prioridad_respeta_el_orden_de_llegada(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        self.reloj.avanzar(1)
        testigo.try_acquire("bot-b", "bot")
        self.reloj.avanzar(1)
        testigo.try_acquire("apertura", "apertura")
        testigo.release("bot-a")
        self.assertFalse(testigo.try_acquire("apertura", "apertura"))
        self.assertTrue(testigo.try_acquire("bot-b", "bot"))
        testigo.release("bot-b")
        self.assertTrue(testigo.try_acquire("apertura", "apertura"))

    def test_t05_un_recien_llegado_no_se_cuela_delante_del_monitor(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        self.reloj.avanzar(1)
        testigo.try_acquire("monitor", "monitor")
        testigo.release("bot-a")
        self.assertFalse(testigo.try_acquire("bot-nuevo", "bot"))
        self.assertTrue(testigo.try_acquire("monitor", "monitor"))

    def test_t06_titular_muerto_caduca_y_titular_vivo_no(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        self.reloj.avanzar(TTL - 1)
        testigo.heartbeat("bot-a")
        self.reloj.avanzar(TTL - 1)
        self.assertFalse(testigo.try_acquire("monitor", "monitor"), "con latido vigente no caduca")
        self.reloj.avanzar(2)
        self.assertTrue(testigo.try_acquire("monitor", "monitor"), "sin latido por más del TTL caduca")

    def test_t07_un_solicitante_muerto_no_bloquea_para_siempre(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        testigo.try_acquire("monitor", "monitor")  # queda en espera y muere
        testigo.release("bot-a")
        self.assertFalse(testigo.try_acquire("bot-b", "bot"))
        self.reloj.avanzar(TTL + 1)
        self.assertTrue(testigo.try_acquire("bot-b", "bot"))

    def test_t08_cancelar_la_espera_libera_el_lugar(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        testigo.try_acquire("monitor", "monitor")
        testigo.cancel("monitor")
        testigo.release("bot-a")
        self.assertTrue(testigo.try_acquire("bot-b", "bot"))

    def test_t09_liberar_sin_ser_titular_no_cambia_nada(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        testigo.release("intruso")
        self.assertEqual(testigo.current_holder(), "bot-a")

    def test_t10_el_latido_ajeno_no_renueva_al_titular(self):
        testigo = self.crear(self.reloj)
        testigo.try_acquire("bot-a", "bot")
        self.reloj.avanzar(TTL - 1)
        testigo.heartbeat("intruso")
        self.reloj.avanzar(2)
        self.assertIsNone(testigo.current_holder())

    def test_t11_el_epoch_sube_y_persiste_entre_titulares(self):
        testigo = self.crear(self.reloj)
        inicial = testigo.epoch()
        testigo.try_acquire("monitor", "monitor")
        self.assertEqual(testigo.bump_epoch(), inicial + 1)
        testigo.release("monitor")
        testigo.try_acquire("bot-a", "bot")
        self.assertEqual(testigo.epoch(), inicial + 1)


class TestigoReferenciaContratoTests(ContratoTestigo, unittest.TestCase):
    """Valida el contrato y el modelo que usa la simulación."""

    def crear(self, reloj, ttl=TTL):
        return sim.TestigoReferencia(reloj, ttl_seconds=ttl)


class TestigoProduccionContratoTests(ContratoTestigo, unittest.TestCase):
    """El testigo real (SQLite) debe cumplir el mismo contrato."""

    def crear(self, reloj, ttl=TTL):
        import browser_lease

        carpeta = TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        return browser_lease.BrowserLease(Path(carpeta.name) / "browser_lease.sqlite3", clock=reloj, ttl_seconds=ttl)

    def test_t12_adquirir_y_liberar_cuesta_menos_de_50_ms(self):
        testigo = self.crear(time.time)
        tiempos = []
        for _ in range(200):
            inicio = time.perf_counter()
            testigo.try_acquire("bot-a", "bot")
            testigo.release("bot-a")
            tiempos.append(time.perf_counter() - inicio)
        self.assertLess(sim.percentil(tiempos, 0.95), 0.05)

    def test_t13_almacenamiento_inaccesible_no_bloquea(self):
        import browser_lease

        testigo = browser_lease.BrowserLease(Path("Z:/no/existe/browser_lease.sqlite3"), clock=time.time)
        self.assertTrue(testigo.try_acquire("bot-a", "bot"), "modo solitario: el trabajo sigue")

    def test_t15_un_init_que_falla_tras_conectar_cierra_la_conexion(self):
        """Si un PRAGMA o el schema falla después de ``sqlite3.connect``, la
        conexión abierta se cierra igual: pisarla a ``None`` sin cerrar dejaba
        el handle vivo — en Windows el archivo del testigo quedaba tomado y el
        teardown temporal reventaba con PermissionError (flake de test_i10)."""
        import browser_lease
        import sqlite3

        conn = Mock()
        conn.executescript.side_effect = sqlite3.OperationalError("database is locked")
        with TemporaryDirectory() as carpeta, patch("browser_lease.sqlite3.connect", return_value=conn):
            testigo = browser_lease.BrowserLease(Path(carpeta) / "browser_lease.sqlite3")
        conn.close.assert_called_once()
        self.assertTrue(testigo.try_acquire("bot-a", "bot"), "modo solitario tras init fallido")

    def test_t14_dos_procesos_reales_nunca_tienen_el_testigo_a_la_vez(self):
        """No ejecutada al escribirla: valida el testigo real entre procesos."""
        with TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "browser_lease.sqlite3"
            bitacora = Path(carpeta) / "bitacora.txt"
            procesos = [
                subprocess.Popen(
                    [sys.executable, "-c", TRABAJADOR, str(ruta), str(bitacora), nombre],
                    cwd=Path(__file__).resolve().parents[1],
                )
                for nombre in ("proceso-a", "proceso-b")
            ]
            codigos = [proceso.wait(timeout=120) for proceso in procesos]
            eventos = [linea.split() for linea in bitacora.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(codigos, [0, 0])
        self.assertEqual(len(eventos), 2 * 2 * VUELTAS_POR_PROCESO)
        for entra, sale in zip(eventos[0::2], eventos[1::2]):
            self.assertEqual((entra[0], sale[0]), ("entra", "sale"), "dos procesos dentro a la vez")
            self.assertEqual(entra[1], sale[1], "entró un proceso y salió otro")


def _leads_para_hora_y_media(tarea):
    """Cantidad de leads sintéticos para que la corrida dure ~90 minutos."""
    return int(5400 / sim.TAREAS[tarea]["p50"]) + 1


def _correr(tarea, leads=None, testigo_cls=sim.TestigoReferencia, semilla=7, **bot):
    leads = leads or _leads_para_hora_y_media(tarea)
    reloj = sim.RelojVirtual()
    testigo = testigo_cls(reloj)
    monitor = sim.ActorMonitor(sim.duraciones("monitor_ciclo", 2000, semilla))
    actor = sim.ActorBot(sim.duraciones(tarea, leads, semilla), **bot)
    resultado = sim.simular(testigo, reloj, [monitor, actor], hasta=40_000, paso=PASO)
    return resultado, monitor, actor


def _se_solapan(tramos_a, tramos_b):
    return any(inicio_a < fin_b and inicio_b < fin_a for inicio_a, fin_a in tramos_a for inicio_b, fin_b in tramos_b)


class SimulacionTurnosTests(unittest.TestCase):
    """Monitor y bot compitiendo por el único navegador, con fallas inyectadas."""

    def test_s01_nunca_hay_dos_usando_el_navegador(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                resultado, _monitor, _bot = _correr(tarea)
                self.assertEqual(resultado.violaciones_exclusion, 0)

    def test_s02_la_simulacion_detecta_un_testigo_defectuoso(self):
        resultado, _monitor, _bot = _correr("documentacion", leads=120, testigo_cls=sim.TestigoRoto)
        self.assertGreater(resultado.violaciones_exclusion, 0, "sin esto, S01 no probaría nada")

    def test_s03_el_monitor_espera_como_maximo_un_lead(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                _resultado, monitor, _bot = _correr(tarea)
                self.assertLessEqual(max(monitor.esperas), sim.TAREAS[tarea]["max"] + 2 * PASO)

    def test_s04_el_monitor_no_se_pausa_y_el_bot_termina(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                _resultado, monitor, bot = _correr(tarea)
                self.assertEqual(len(bot.leads), _leads_para_hora_y_media(tarea), "el bot procesa todos sus leads")
                minimo_ciclos = int(
                    bot.terminado_en // (INTERVALO + sim.TAREAS["monitor_ciclo"]["max"] + sim.TAREAS[tarea]["max"])
                )
                self.assertGreaterEqual(len(monitor.ciclos), minimo_ciclos)

    def test_s05_ningun_lead_queda_a_medias(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                _resultado, monitor, bot = _correr(tarea)
                self.assertFalse(_se_solapan(bot.leads, monitor.ciclos))

    def test_s06_bot_muerto_con_el_testigo_no_deja_ciego_al_monitor(self):
        _resultado, monitor, bot = _correr("cierre", muere_en_lead=5)
        self.assertEqual(len(bot.leads), 5)
        huecos = [siguiente[0] - anterior[1] for anterior, siguiente in zip(monitor.ciclos, monitor.ciclos[1:])]
        self.assertLessEqual(max(huecos), INTERVALO + TTL + 2 * PASO)
        self.assertGreater(len(monitor.ciclos), 20, "el monitor sigue ciclando tras la muerte del bot")

    def test_s07_reinicio_del_navegador_hace_recrear_la_sesion_una_vez(self):
        reloj = sim.RelojVirtual()
        testigo = sim.TestigoReferencia(reloj)
        bot = sim.ActorBot(sim.duraciones("documentacion", 40))
        monitor = sim.ActorMonitor(sim.duraciones("monitor_ciclo", 200))
        sim.simular(testigo, reloj, [monitor, bot], hasta=40_000, eventos={200: lambda t: t.bump_epoch()})
        self.assertEqual(bot.sesiones_recreadas, 1)
        self.assertEqual(len(bot.leads), 40)

    def test_s08_apertura_y_bot_se_alternan_sin_dejarse_sin_turno(self):
        reloj = sim.RelojVirtual()
        testigo = sim.TestigoReferencia(reloj)
        monitor = sim.ActorMonitor(sim.duraciones("monitor_ciclo", 2000))
        bot = sim.ActorBot(sim.duraciones("distribucion", 60))
        apertura = sim.ActorBot(sim.duraciones("cierre", 60), nombre="apertura", clase="apertura")
        resultado = sim.simular(testigo, reloj, [monitor, bot, apertura], hasta=60_000)
        self.assertEqual(resultado.violaciones_exclusion, 0)
        self.assertEqual((len(bot.leads), len(apertura.leads)), (60, 60))
        tope = sim.TAREAS["cierre"]["max"] + sim.TAREAS["monitor_ciclo"]["max"] + 3 * PASO
        self.assertLessEqual(max(bot.esperas), tope, "el bot espera a lo sumo un lead ajeno y un ciclo")


def _llegadas(hasta, cantidad=200, semilla=11):
    azar = random.Random(semilla)
    return sorted(azar.uniform(0, hasta) for _ in range(cantidad))


class PresupuestosDesempenoTests(unittest.TestCase):
    """Los tiempos se mantienen en rango y la toma cumple el plazo de 10 minutos."""

    def test_p01_rangos_medidos_son_coherentes_y_caben_en_un_turno(self):
        for tarea, rango in sim.TAREAS.items():
            with self.subTest(tarea=tarea):
                self.assertLessEqual(rango["p50"], rango["p95"])
                self.assertLessEqual(rango["p95"], rango["max"])
                self.assertLess(rango["p95"], INTERVALO, "un lead o ciclo típico cabe en un intervalo")

    def test_p02_el_bot_no_se_ralentiza_mas_que_el_presupuesto(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                _resultado, _monitor, bot = _correr(tarea)
                solo = sum(fin - inicio for inicio, fin in bot.leads)
                ralentizacion = bot.terminado_en / solo
                self.assertLessEqual(
                    ralentizacion, sim.PRESUPUESTOS["ralentizacion_maxima_bot"], f"{ralentizacion:.2f}"
                )

    def test_p03_toma_dentro_del_plazo_con_un_bot_corriendo(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                _resultado, monitor, bot = _correr(tarea)
                latencias = sim.latencias_de_toma(_llegadas(bot.terminado_en - 2 * PLAZO_TOMA), monitor.ciclos)
                self.assertNotIn(None, latencias)
                self.assertLessEqual(max(latencias), PLAZO_TOMA)
                self.assertLessEqual(sim.percentil(latencias, 0.9), PLAZO_TOMA / 2)

    def test_p04_toma_dentro_del_plazo_aunque_el_bot_muera_con_el_testigo(self):
        _resultado, monitor, _bot = _correr("laboratorio", muere_en_lead=3)
        latencias = sim.latencias_de_toma(_llegadas(20_000), monitor.ciclos)
        self.assertNotIn(None, latencias)
        self.assertLessEqual(max(latencias), PLAZO_TOMA)

    def test_p05_peor_caso_medido_todo_al_maximo(self):
        for tarea in TAREAS_BOT:
            with self.subTest(tarea=tarea):
                reloj = sim.RelojVirtual()
                testigo = sim.TestigoReferencia(reloj)
                monitor = sim.ActorMonitor([sim.TAREAS["monitor_ciclo"]["max"]] * 2000)
                bot = sim.ActorBot([sim.TAREAS[tarea]["max"]] * 150)
                sim.simular(testigo, reloj, [monitor, bot], hasta=60_000)
                latencias = sim.latencias_de_toma(_llegadas(bot.terminado_en - 2 * PLAZO_TOMA), monitor.ciclos)
                self.assertLessEqual(max(monitor.esperas), sim.TAREAS[tarea]["max"] + 2 * PASO)
                self.assertLessEqual(max(latencias), PLAZO_TOMA)


if __name__ == "__main__":
    unittest.main()
