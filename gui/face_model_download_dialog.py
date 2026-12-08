"""One-time, user-approved Face ID model download in the desktop app."""
from __future__ import annotations

from threading import Event

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout,
)

from .face_model_files import DownloadCancelled, ModelDownloadError, download_models, needed_models


class ModelDownloadWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal()
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self._stop = Event()

    def cancel(self):
        self._stop.set()

    def run(self):
        try:
            download_models(
                progress=lambda name, downloaded, total: self.progress.emit(name, downloaded, total),
                cancelled=self._stop.is_set,
            )
        except DownloadCancelled:
            return
        except ModelDownloadError as error:
            self.failed.emit(str(error))
        except Exception as error:
            self.failed.emit(f"Face ID download failed: {error}")
        else:
            if not self._stop.is_set():
                self.completed.emit()


class ModelDownloadDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sonder - Download Face ID files")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        self.message = QLabel("Downloading Face ID models...")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        layout.addWidget(self.cancel_button)

        self.worker = ModelDownloadWorker()
        self.worker.progress.connect(self._on_progress)
        self.worker.completed.connect(self._on_completed)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_progress(self, filename, downloaded, total):
        self.message.setText(f"Downloading {filename} ({downloaded // 1_000_000} MB received)")
        if total:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(min(100, round(100 * downloaded / total)))
        else:
            self.progress_bar.setRange(0, 0)

    def _on_completed(self):
        self.accept()

    def _on_failed(self, reason):
        self.message.setText(reason)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.cancel_button.setText("Close")

    def done(self, result):
        self.worker.cancel()
        # Requests have a timeout, but exiting during a slow request may briefly block.
        self.worker.wait()
        super().done(result)


def ensure_face_models(parent=None) -> bool:
    """Only prompt when files are needed; never download without permission."""
    missing = needed_models()
    if not missing:
        return True

    names = ", ".join(model.filename for model in missing)
    choice = QMessageBox.question(
        parent, "Face ID setup",
        "Face ID needs a one-time download of its AI model files (up to about 45 MB). "
        "They come from the model authors and are saved only on this computer. "
        f"Download now?\n\nMissing: {names}",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    if choice != QMessageBox.StandardButton.Yes:
        return False

    dialog = ModelDownloadDialog(parent)
    return dialog.exec() == QDialog.DialogCode.Accepted and not needed_models()
