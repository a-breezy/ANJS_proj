"""Headless tests for the in-app Face ID enrollment window."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")

from PySide6.QtWidgets import QApplication, QDialog
from gui.face_enroll_dialog import FaceEnrollDialog, FaceEnrollWorker


class FaceEnrollDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self):
        # No camera or model files are needed for these tests.
        with patch.object(FaceEnrollWorker, "start"):
            return FaceEnrollDialog()

    def test_starts_with_no_scans(self):
        dialog = self.make_dialog()
        self.assertIsNone(dialog.templates)
        self.assertEqual(dialog.progress_label.text(), "0 of 4 face scans captured")
        dialog.reject()

    def test_progress_updates(self):
        dialog = self.make_dialog()
        dialog.worker.progress.emit(2)
        self.assertEqual(dialog.progress_label.text(), "2 of 4 face scans captured")
        dialog.reject()

    def test_four_scans_are_returned_but_not_saved(self):
        dialog = self.make_dialog()
        scans = [[0.1] * 128 for _ in range(4)]
        dialog.worker.captured.emit(scans)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.templates, scans)

    def test_cancel_discards_scans(self):
        dialog = self.make_dialog()
        dialog.reject()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(dialog.templates)
        # A late worker signal should not reopen a cancelled dialog.
        dialog.worker.captured.emit([[0.1] * 128 for _ in range(4)])
        self.assertIsNone(dialog.templates)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)


if __name__ == "__main__":
    unittest.main()
