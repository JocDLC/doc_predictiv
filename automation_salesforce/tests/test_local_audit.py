import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from selenium.common.exceptions import NoSuchWindowException

from local_audit import capture_failure, mask_lead_id


class MaskLeadIdTests(unittest.TestCase):
    def test_masks_middle_of_standard_lead_id(self):
        self.assertEqual(mask_lead_id("00QbD00000t6sipUAA"), "00Qb...pUAA")

    def test_masks_short_value(self):
        self.assertEqual(mask_lead_id("1234"), "****")


class CaptureFailureTests(unittest.TestCase):
    class _AliveDriver:
        def save_screenshot(self, path):
            Path(path).write_bytes(b"png")

    class _DeadDriver:
        def save_screenshot(self, path):
            raise NoSuchWindowException("target window already closed")

    def test_capture_writes_the_png_when_the_window_is_alive(self):
        with TemporaryDirectory() as tmp:
            artifact = capture_failure(self._AliveDriver(), Path(tmp), "queue_error")

            self.assertEqual(artifact.suffix, ".png")
            self.assertTrue(artifact.exists())

    def test_dead_window_does_not_abort_the_batch(self):
        """Una pestaña muerta (Edge la cerró/crasheó) no puede tumbar el
        registro del error ni la tanda entera."""
        with TemporaryDirectory() as tmp:
            artifact = capture_failure(self._DeadDriver(), Path(tmp), "queue_error")

            self.assertEqual(artifact.suffix, ".txt")
            self.assertTrue(artifact.exists())
            self.assertIn("NoSuchWindowException", artifact.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
