"""Download the three Face ID models into the local, Git-ignored model folder.

Only downloads a missing (or obviously invalid) file. The model bytes are
verified against pinned SHA-256 checksums before they replace a file on disk.
No pictures or biometric data are sent by this downloader.
"""
from __future__ import annotations

import hashlib
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .face_camera import SFACE_FILE, YOLO_FILE, YUNET_FILE


@dataclass(frozen=True)
class ModelSpec:
    filename: str
    path: Path
    url: str
    sha256: str
    minimum_bytes: int


MODELS = (
    ModelSpec(
        "yolov8n-face.pt", YOLO_FILE,
        "https://github.com/akanametov/yolo-face/releases/download/1.0.0/yolov8n-face.pt",
        "d545bf1add5aa736a4febac4f4f9245a6d596cd0fe70d5d57989fe0cb9e626ca",
        1_000_000,
    ),
    ModelSpec(
        "face_detection_yunet_2023mar.onnx", YUNET_FILE,
        "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        100_000,
    ),
    ModelSpec(
        "face_recognition_sface_2021dec.onnx", SFACE_FILE,
        "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        10_000_000,
    ),
)


class ModelDownloadError(Exception):
    """A model could not be downloaded or did not pass verification."""


class DownloadCancelled(ModelDownloadError):
    """The user cancelled downloading models."""


def needed_models() -> list[ModelSpec]:
    """Leave existing plausible model files alone (including custom versions)."""
    result = []
    for model in MODELS:
        if not model.path.is_file() or model.path.stat().st_size < model.minimum_bytes:
            result.append(model)
    return result


def download_models(
    progress: Callable[[str, int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    opener=None,
) -> list[str]:
    """Fetch missing models, atomically. Progress receives (filename, bytes, total)."""
    opener = opener or urllib.request.urlopen
    completed = []
    for model in needed_models():
        if cancelled and cancelled():
            raise DownloadCancelled("Download cancelled.")
        if model.path.name != model.filename:
            raise ModelDownloadError(
                f"A custom Face ID filename is configured ({model.path.name}). "
                "Use the matching local model file or restore the default filename in .env."
            )
        model.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            # The temporary file lives in the same directory, so replace() is atomic.
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".face-model-", suffix=".tmp",
                dir=model.path.parent, delete=False,
            ) as temp:
                temp_path = Path(temp.name)
                digest = hashlib.sha256()
                read_bytes = 0
                request = urllib.request.Request(
                    model.url, headers={"User-Agent": "ANJS-Sonder-FaceID/1.0"}
                )
                with opener(request, timeout=25) as response:
                    total = int(response.headers.get("Content-Length", 0) or 0)
                    while True:
                        if cancelled and cancelled():
                            raise DownloadCancelled("Download cancelled.")
                        block = response.read(256 * 1024)
                        if not block:
                            break
                        read_bytes += len(block)
                        if read_bytes > 100_000_000:
                            raise ModelDownloadError(f"Unexpectedly large model: {model.filename}")
                        temp.write(block)
                        digest.update(block)
                        if progress:
                            progress(model.filename, read_bytes, total)

            if read_bytes < model.minimum_bytes or digest.hexdigest() != model.sha256:
                raise ModelDownloadError(
                    f"The downloaded {model.filename} failed verification. "
                    "Nothing was installed for this model. Please retry."
                )
            temp_path.replace(model.path)
            temp_path = None
            completed.append(model.filename)
        except (OSError, ValueError, urllib.error.URLError) as error:
            raise ModelDownloadError(
                f"Couldn't download {model.filename}: {error}. Check your connection and try again."
            ) from error
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    return completed
