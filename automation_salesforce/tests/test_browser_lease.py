import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from browser_lease import BrowserLease


class BrowserLeaseThreadTests(unittest.TestCase):
    def test_latido_desde_otro_hilo_no_degrada_el_testigo(self):
        """Regresión 14-dic: la conexión SQLite se creaba en un hilo y el
        latido corría en otro → ProgrammingError → 'modo solitario' y el
        testigo perdía la exclusión real. Con check_same_thread=False +
        el lock interno, heartbeat desde otro hilo funciona."""
        with TemporaryDirectory() as tmp:
            lease = BrowserLease(Path(tmp) / "lease.sqlite3")
            try:
                errores = []

                def latir():
                    try:
                        lease.heartbeat("titular-x")
                    except Exception as error:  # noqa: BLE001 — capturar todo para el assert
                        errores.append(error)

                t = threading.Thread(target=latir)
                t.start()
                t.join()
                self.assertFalse(errores)
                self.assertFalse(lease._solitario)
                self.assertTrue(lease.try_acquire("titular-x", "bot"))
                lease.release("titular-x")
            finally:
                lease.close()

    def test_heartbeat_forever_no_degrada(self):
        """El latido automático en hilo (heartbeat_forever) tampoco cae a
        solitario — el caso exacto del log de producción."""
        with TemporaryDirectory() as tmp:
            lease = BrowserLease(Path(tmp) / "lease.sqlite3")
            try:
                self.assertTrue(lease.try_acquire("yo", "bot"))
                stop = lease.heartbeat_forever("yo", interval=0.01)
                import time

                time.sleep(0.05)
                stop()
                self.assertFalse(lease._solitario)
                self.assertEqual(lease.current_holder(), "yo")
            finally:
                lease.close()


if __name__ == "__main__":
    unittest.main()
