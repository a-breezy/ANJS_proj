"""Model download tests use fake HTTP responses, no network or camera."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gui import face_model_files as models


class FakeResponse:
    def __init__(self, data):
        self.data = data
        self.index = 0
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size):
        part = self.data[self.index:self.index + size]
        self.index += len(part)
        return part


class FaceModelFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "yolov8n-face.pt"
        self.content = b"a small simulated model file"
        self.spec = models.ModelSpec(
            "yolov8n-face.pt", self.path, "https://example.org/test-model.pt",
            hashlib.sha256(self.content).hexdigest(), 10,
        )
        patcher = patch.object(models, "MODELS", (self.spec,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_downloads_valid_model(self):
        names = models.download_models(opener=lambda request, timeout: FakeResponse(self.content))
        self.assertEqual(names, [self.spec.filename])
        self.assertEqual(self.path.read_bytes(), self.content)

    def test_existing_model_is_not_replaced(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"already a valid local model")
        self.assertEqual(models.download_models(opener=lambda *a, **k: self.fail("should not fetch")), [])

    def test_bad_checksum_cannot_overwrite_existing_file(self):
        self.path.write_bytes(b"tiny")
        with self.assertRaises(models.ModelDownloadError):
            models.download_models(opener=lambda request, timeout: FakeResponse(b"wrong model contents"))
        self.assertEqual(self.path.read_bytes(), b"tiny")
        self.assertFalse(list(self.path.parent.glob(".face-model-*")))

    def test_cancelled_download_saves_nothing(self):
        with self.assertRaises(models.DownloadCancelled):
            models.download_models(cancelled=lambda: True,
                                   opener=lambda *a, **k: self.fail("should not fetch"))
        self.assertFalse(self.path.exists())

    def test_progress_is_reported(self):
        changes = []
        models.download_models(progress=lambda *args: changes.append(args),
                               opener=lambda request, timeout: FakeResponse(self.content))
        self.assertTrue(changes)
        self.assertEqual(changes[-1], (self.spec.filename, len(self.content), len(self.content)))


if __name__ == "__main__":
    unittest.main()
