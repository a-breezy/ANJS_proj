"""Speech to text for the Ask tab: record from the microphone, transcribe locally.

Recording uses `sounddevice <https://python-sounddevice.readthedocs.io/>`_ and
transcription uses `faster-whisper <https://github.com/SYSTRAN/faster-whisper>`_
on the CPU (``int8``). Nothing leaves the computer and the audio is kept only in
memory: it is never written to disk and is dropped once it has been transcribed.

Both packages are imported only when voice is used, so the app starts without
them. Every failure is a :class:`SpeechError` whose message is meant to be shown
to the user as is. This module has no Qt dependency, like :mod:`gui.llm`.

Settings (environment variables):

* ``ANJS_WHISPER_MODEL`` - model name, default ``small.en`` (see :data:`MODEL_MB`).
"""
from __future__ import annotations

import os
import threading

MODEL = os.environ.get("ANJS_WHISPER_MODEL", "").strip() or "small.en"
SAMPLE_RATE = 16_000  # what Whisper expects
MAX_SECONDS = 60  # a recording stops by itself after this long
MIN_SECONDS = 0.3  # anything shorter is treated as a mis-click
SILENCE_PEAK = 0.005  # a recording that never gets louder than this was silent
BEAM_SIZE = 3
# Approximate download sizes, shown to the user before the first download.
MODEL_MB = {
    "tiny": 75, "tiny.en": 75, "base": 145, "base.en": 145,
    "small": 465, "small.en": 465, "medium": 1500, "medium.en": 1500,
}
INSTALL = "pip install faster-whisper sounddevice"
MAC_PERMISSION = (
    "On macOS, open System Settings > Privacy & Security > Microphone and allow the "
    "app you started Sonder from (Terminal, iTerm, VS Code or Python), then restart it."
)


class SpeechError(Exception):
    """Something went wrong with voice input. ``str(exc)`` is safe to show to the user."""


class PackagesMissing(SpeechError):
    pass


class NoMicrophone(SpeechError):
    pass


class PermissionDenied(SpeechError):
    pass


class ModelDownloadFailed(SpeechError):
    pass


class NothingHeard(SpeechError):
    pass


def model_size_text(name: str | None = None) -> str:
    mb = MODEL_MB.get(name or MODEL)
    return f"about {mb} MB" if mb else "a few hundred MB"


def _import_sounddevice():
    try:
        import sounddevice
    except ImportError as exc:
        raise PackagesMissing(f"Voice input needs the sounddevice package. Install it with: {INSTALL}") from exc
    except OSError as exc:  # the PortAudio library itself is missing (common on Linux)
        raise PackagesMissing(
            "Voice input needs the PortAudio library. On Linux install it with "
            f"'sudo apt install libportaudio2', then run: {INSTALL}"
        ) from exc
    return sounddevice


def _import_numpy():
    try:
        import numpy
    except ImportError as exc:
        raise PackagesMissing(f"Voice input needs numpy (installed with faster-whisper): {INSTALL}") from exc
    return numpy


def check_packages() -> None:
    """Raise :class:`PackagesMissing` early (before recording) if voice cannot work."""
    import importlib.util

    _import_sounddevice()
    try:
        found = importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        found = False
    if not found:
        _import_whisper()  # raises with the friendly message


def _looks_like_permission(text: str) -> bool:
    text = text.lower()
    return any(word in text for word in ("permission", "denied", "not authorized", "not authorised", "access"))


class Recorder:
    """Records mono 16 kHz audio into memory until :meth:`stop` (or the length cap).

    ``start()`` opens the input stream; ``stop()`` closes it (so the microphone light goes
    off) and returns the samples as a float32 array. ``cancel()`` closes it and drops them.
    """

    def __init__(self, max_seconds: float = MAX_SECONDS) -> None:
        self.max_seconds = max_seconds
        self._chunks: list = []
        self._frames = 0
        self._stream = None
        self._lock = threading.Lock()
        self.limit_reached = False

    @property
    def active(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        sd = _import_sounddevice()
        np = _import_numpy()
        try:
            if not [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]:
                raise NoMicrophone("No microphone was found. Plug one in or check your system sound settings, then try again.")
        except sd.PortAudioError as exc:
            raise NoMicrophone(f"The audio system could not be read ({exc}). Check that a microphone is connected.") from exc
        limit = int(self.max_seconds * SAMPLE_RATE)
        self._chunks, self._frames, self.limit_reached = [], 0, False

        def callback(indata, frames, _time, _status) -> None:
            with self._lock:
                room = limit - self._frames
                if room <= 0:
                    self.limit_reached = True
                    raise sd.CallbackStop
                part = np.array(indata[:room, 0], dtype="float32", copy=True)
                self._chunks.append(part)
                self._frames += len(part)
                if self._frames >= limit:
                    self.limit_reached = True
                    raise sd.CallbackStop

        stream = None
        try:
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=callback)
            stream.start()
        except Exception as exc:  # noqa: BLE001 - PortAudio raises several types
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
            text = str(exc)
            if _looks_like_permission(text):
                raise PermissionDenied(f"Sonder is not allowed to use the microphone. {MAC_PERMISSION}") from exc
            if "invalid number of channels" in text.lower() or "no default" in text.lower() or "device" in text.lower():
                raise NoMicrophone(f"No usable microphone was found ({text}). Plug one in and try again.") from exc
            raise NoMicrophone(f"The microphone could not be opened: {text}") from exc
        self._stream = stream

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def stop(self):
        """Stop recording and return the audio (float32 samples at 16 kHz)."""
        self._close()
        np = _import_numpy()
        with self._lock:
            chunks, self._chunks = self._chunks, []
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype="float32")

    def cancel(self) -> None:
        """Stop recording and throw the audio away."""
        try:
            self._close()
        finally:
            with self._lock:
                self._chunks = []


# --- transcription ---------------------------------------------------------
_model = None
_model_name = ""
_model_lock = threading.Lock()
_run_lock = threading.Lock()  # one transcription at a time


def _import_whisper():
    try:
        import faster_whisper
    except ImportError as exc:
        raise PackagesMissing(f"Voice input needs the faster-whisper package. Install it with: {INSTALL}") from exc
    return faster_whisper


def model_loaded() -> bool:
    return _model is not None and _model_name == MODEL


def model_downloaded() -> bool:
    """True when the model is already in the local cache (so loading needs no internet)."""
    if model_loaded():
        return True
    try:
        from faster_whisper.utils import download_model

        download_model(MODEL, local_files_only=True)
        return True
    except Exception:  # noqa: BLE001 - not cached (or the check itself is unavailable)
        return False


def load_model():
    """The cached WhisperModel, loading (and on first use downloading) it if needed."""
    global _model, _model_name
    with _model_lock:
        if _model is not None and _model_name == MODEL:
            return _model
        whisper = _import_whisper()
        try:
            _model = whisper.WhisperModel(MODEL, device="cpu", compute_type="int8")
        except Exception as exc:  # noqa: BLE001 - offline, bad name, disk full ...
            _model = None
            raise ModelDownloadFailed(
                f"The speech model '{MODEL}' ({model_size_text()}) could not be loaded. The first use "
                f"downloads it, so connect to the internet once and try again. ({exc})"
            ) from exc
        _model_name = MODEL
        return _model


def transcribe(audio) -> str:
    """Text spoken in ``audio`` (float32 mono samples at 16 kHz). Raises NothingHeard if empty."""
    np = _import_numpy()
    audio = np.asarray(audio, dtype="float32")
    if len(audio) < MIN_SECONDS * SAMPLE_RATE:
        raise NothingHeard("That was too short to hear anything. Click the mic, speak, then click it again.")
    peak = float(np.max(np.abs(audio)))
    if peak == 0.0:
        raise NothingHeard(
            "The microphone gave only silence. Check it is not muted and that Sonder may use it. " + MAC_PERMISSION
        )
    if peak < SILENCE_PEAK:
        raise NothingHeard("I didn't hear anything. Check your microphone and try speaking a little closer.")
    model = load_model()
    try:
        with _run_lock:
            segments, _info = model.transcribe(audio, language="en", beam_size=BEAM_SIZE, vad_filter=True)
            text = " ".join(s.text.strip() for s in segments).strip()
    except SpeechError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SpeechError(f"The speech could not be transcribed: {exc}") from exc
    if not text:
        raise NothingHeard("I didn't catch any words. Try again a little closer to the microphone.")
    return text
