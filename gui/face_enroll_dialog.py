"""Camera window for collecting Face ID scans during enrollment.

This dialog only collects scans. It does not save them to an account.
"""
from __future__ import annotations

import time
from threading import Event

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout


SCAN_COUNT = 4
SCAN_GAP_SECONDS = 1.5
ENROLL_TIMEOUT_SECONDS = 60
PROMPTS = (
    "Look straight at the camera.",
    "Turn your head a little to the left.",
    "Turn your head a little to the right.",
    "Lift your chin a little.",
)


class FaceEnrollWorker(QThread):
    preview = Signal(QImage)
    status = Signal(str)
    progress = Signal(int)
    captured = Signal(object)

    def __init__(self):
        super().__init__()
        self._stop = Event()

    def stop(self):
        self._stop.set()

    def run(self):
        camera = None
        try:
            # Load these only when the camera opens, just like Face ID login.
            import cv2
            from ultralytics import YOLO
            from .face_camera import (
                CAMERA_INDEX, YOLO_FILE, YUNET_FILE, SFACE_FILE,
                get_features, missing_model,
            )

            missing = missing_model()
            if missing:
                self.status.emit(f"Missing Face ID model: {missing}. See FACE_ID_SETUP.md.")
                return

            self.status.emit("Loading face models...")
            yolo = YOLO(str(YOLO_FILE))
            detector = cv2.FaceDetectorYN.create(str(YUNET_FILE), "", (320, 320))
            recognizer = cv2.FaceRecognizerSF.create(str(SFACE_FILE), "")

            if self._stop.is_set():
                return

            camera = cv2.VideoCapture(CAMERA_INDEX)
            if not camera.isOpened():
                self.status.emit("Camera unavailable. Check camera permissions.")
                return

            scans = []
            last_scan = 0.0
            frame_number = 0
            started = time.monotonic()
            self.status.emit(PROMPTS[0])

            while not self._stop.is_set() and time.monotonic() - started < ENROLL_TIMEOUT_SECONDS:
                ok, frame = camera.read()
                if not ok or frame is None:
                    self.status.emit("Could not read your camera. Please try again.")
                    return

                # Show the live camera preview in the app.
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width = rgb.shape[:2]
                image = QImage(
                    rgb.data, width, height, rgb.strides[0],
                    QImage.Format.Format_RGB888,
                ).copy()
                self.preview.emit(image)

                frame_number += 1
                if frame_number % 3 != 0:
                    continue
                if time.monotonic() - last_scan < SCAN_GAP_SECONDS:
                    continue

                boxes = yolo.predict(frame, conf=0.5, imgsz=640, verbose=False)[0].boxes
                if len(boxes) != 1:
                    self.status.emit("Make sure only your face is in the camera.")
                    continue

                features = get_features(frame, boxes[0], detector, recognizer)
                if features is None:
                    self.status.emit("Face not clear. Try more light and look at the camera.")
                    continue

                scans.append(features.flatten().tolist())
                last_scan = time.monotonic()
                self.progress.emit(len(scans))

                if len(scans) == SCAN_COUNT:
                    if not self._stop.is_set():
                        self.captured.emit(scans)
                    return

                self.status.emit(PROMPTS[len(scans)])

            if not self._stop.is_set():
                self.status.emit("Enrollment timed out. Cancel and try again.")

        except Exception as error:
            self.status.emit(f"Face scan failed: {error}")
        finally:
            if camera is not None:
                camera.release()


class FaceEnrollDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sonder - Set up Face ID")
        self.resize(470, 460)
        self.templates = None  # Only populated after all four scans finish.
        self._cancelled = False

        layout = QVBoxLayout(self)
        self.video = QLabel("Starting camera...")
        self.video.setMinimumSize(400, 300)
        self.video.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video.setStyleSheet("background: #141923; color: white;")
        layout.addWidget(self.video)

        self.message = QLabel("Loading camera...")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        self.progress_label = QLabel(f"0 of {SCAN_COUNT} face scans captured")
        layout.addWidget(self.progress_label)

        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(cancel_button)

        self.worker = FaceEnrollWorker()
        self.worker.preview.connect(self.show_frame)
        self.worker.status.connect(self.message.setText)
        self.worker.progress.connect(self.show_progress)
        self.worker.captured.connect(self.scans_captured)
        self.worker.start()

    def show_frame(self, image):
        self.video.setPixmap(QPixmap.fromImage(image).scaled(
            self.video.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def show_progress(self, count):
        self.progress_label.setText(f"{count} of {SCAN_COUNT} face scans captured")

    def scans_captured(self, templates):
        if self._cancelled:
            return
        self.templates = templates
        self.accept()

    def done(self, result):
        # Cancelled scans must never return a partial enrollment.
        if result != QDialog.DialogCode.Accepted:
            self._cancelled = True
            self.templates = None
        self.worker.stop()
        self.worker.wait()
        super().done(result)
