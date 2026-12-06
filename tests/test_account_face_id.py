"""Face ID settings tests. They never open a real webcam."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from gui import auth
from gui.pages.account import AccountPage
from gui.session import Session
from gui.store import Store


class AccountFaceIdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = Store(Path(self.folder.name) / "store.json")
        self.email = "jane@example.com"
        user = auth.register(self.store, "Jane", self.email, "remember-me")
        self.session = Session(self.store)
        self.session.sign_in(user)
        self.page = AccountPage(self.session)
        self.addCleanup(self.page.close)

    def _enroll(self, scans, password="remember-me", accepted=True):
        with patch("gui.pages.account.missing_model", return_value=None), \
             patch("gui.pages.account.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
             patch("gui.pages.account.QInputDialog.getText", return_value=(password, True)), \
             patch("gui.pages.account.QMessageBox.information"), \
             patch("gui.pages.account.QMessageBox.warning") as warning, \
             patch("gui.pages.account.FaceEnrollDialog") as dialog_type:
            dialog = dialog_type.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected
            dialog.templates = scans
            self.page._set_up_face()
            return dialog_type.called, warning.called

    def test_starts_with_face_id_off(self):
        self.assertEqual(self.page.face_status.text(), "Not set up")
        self.assertFalse(self.page.face_setup_btn.isHidden())
        self.assertTrue(self.page.face_rescan_btn.isHidden())
        self.assertTrue(self.page.face_remove_btn.isHidden())

    def test_successful_enrollment_saves_four_scans(self):
        scans = [[0.2] * 128 for _ in range(4)]
        opened, warned = self._enroll(scans)
        self.assertTrue(opened)
        self.assertFalse(warned)
        self.assertEqual(Store(self.store.path).get_user(self.email)["face_templates"], scans)
        self.assertEqual(self.page.face_status.text(), "On (4 scans)")
        self.assertTrue(self.page.face_setup_btn.isHidden())
        self.assertFalse(self.page.face_remove_btn.isHidden())

    def test_wrong_password_never_opens_camera(self):
        opened, warned = self._enroll([[0.2] * 128 for _ in range(4)], password="wrong-password")
        self.assertFalse(opened)
        self.assertTrue(warned)
        self.assertNotIn("face_templates", self.store.get_user(self.email))

    def test_cancelled_scan_does_not_save(self):
        opened, _ = self._enroll(None, accepted=False)
        self.assertTrue(opened)
        self.assertNotIn("face_templates", self.store.get_user(self.email))

    def test_same_face_on_another_account_is_rejected(self):
        auth.register(self.store, "Alex", "alex@example.com", "alex-password")
        self.store.add_face_template("alex@example.com", [0.2] * 128)
        opened, warned = self._enroll([[0.2] * 128 for _ in range(4)])
        self.assertTrue(opened)
        self.assertTrue(warned)
        self.assertNotIn("face_templates", self.store.get_user(self.email))

    def test_rescan_replaces_existing_scans(self):
        self.store.add_face_template(self.email, [0.1] * 128)
        scans = [[0.2] * 128 for _ in range(4)]
        self._enroll(scans)
        self.assertEqual(self.store.get_user(self.email)["face_templates"], scans)

    def test_turn_off_requires_password(self):
        self.store.add_face_template(self.email, [0.1] * 128)
        self.page.refresh()
        with patch("gui.pages.account.QInputDialog.getText", return_value=("wrong", True)), \
             patch("gui.pages.account.QMessageBox.warning"), \
             patch("gui.pages.account.QMessageBox.question") as confirm:
            self.page._turn_off_face()
        confirm.assert_not_called()
        self.assertIn("face_templates", self.store.get_user(self.email))

    def test_turn_off_removes_scans(self):
        self.store.add_face_template(self.email, [0.1] * 128)
        self.page.refresh()
        with patch("gui.pages.account.QInputDialog.getText", return_value=("remember-me", True)), \
             patch("gui.pages.account.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
             patch("gui.pages.account.QMessageBox.information"):
            self.page._turn_off_face()
        self.assertNotIn("face_templates", self.store.get_user(self.email))
        self.assertEqual(self.page.face_status.text(), "Not set up")


if __name__ == "__main__":
    unittest.main()
