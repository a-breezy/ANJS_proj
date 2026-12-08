"""Tests for face enrollment storage. No webcam is needed."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")  # tests use the 8 sample books

from gui import auth
from gui.store import Store


class FaceTemplateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "store.json"
        self.store = Store(self.path)
        auth.register(self.store, "Jane", "jane@example.com", "testpassword")

    def test_enrollment_is_saved(self):
        self.store.add_face_template("jane@example.com", [0.1] * 128)
        new_store = Store(self.path)
        self.assertEqual(len(new_store.get_user("jane@example.com")["face_templates"]), 1)

    def test_multiple_scans(self):
        self.store.add_face_template("jane@example.com", [0.1] * 128)
        self.store.add_face_template("jane@example.com", [0.2] * 128)
        self.assertEqual(len(self.store.get_user("jane@example.com")["face_templates"]), 2)

    def test_unknown_account_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add_face_template("nobody@example.com", [0.1] * 128)

    def test_invalid_features_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add_face_template("jane@example.com", [0.1] * 10)

    def test_can_delete_scans(self):
        self.store.add_face_template("jane@example.com", [0.1] * 128)
        self.store.remove_face_templates("jane@example.com")
        self.assertNotIn("face_templates", Store(self.path).get_user("jane@example.com"))

    def test_replace_face_scans(self):
        email = "jane@example.com"
        self.store.add_face_template(email, [0.1] * 128)

        new_scans = [[0.2] * 128 for _ in range(4)]
        self.store.set_face_templates(email, new_scans)

        saved = Store(self.path).get_user(email)["face_templates"]
        self.assertEqual(saved, new_scans)

    def test_invalid_scan_does_not_replace_old_scans(self):
        email = "jane@example.com"
        self.store.add_face_template(email, [0.1] * 128)

        bad_scans = [[0.2] * 128, [0.3] * 10]

        with self.assertRaises(ValueError):
            self.store.set_face_templates(email, bad_scans)

        saved = Store(self.path).get_user(email)["face_templates"]
        self.assertEqual(saved, [[0.1] * 128])

    def test_cannot_save_more_than_four_scans(self):
        scans = [[0.2] * 128 for _ in range(5)]

        with self.assertRaises(ValueError):
            self.store.set_face_templates("jane@example.com", scans)


if __name__ == "__main__":
    unittest.main()
