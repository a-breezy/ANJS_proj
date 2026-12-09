"""gui.speech with a fake microphone and a fake Whisper model (no audio, no download)."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
except ImportError:  # numpy ships with faster-whisper; without it these tests cannot build audio
    raise unittest.SkipTest("numpy is not installed")

from gui import speech  # noqa: E402


class FakeStream:
    instances = []

    def __init__(self, samplerate, channels, dtype, callback):
        self.callback, self.started, self.closed = callback, False, False
        FakeStream.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True

    def feed(self, seconds, level=0.1):
        n = int(seconds * speech.SAMPLE_RATE)
        self.callback(np.full((n, 1), level, dtype="float32"), n, None, None)


def fake_sounddevice(devices=None, start_error=None):
    module = types.ModuleType("sounddevice")

    class PortAudioError(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def stream(**kw):
        if start_error:
            raise PortAudioError(start_error)
        return FakeStream(**kw)

    module.PortAudioError, module.CallbackStop = PortAudioError, CallbackStop
    module.InputStream = stream
    module.query_devices = lambda: [{"max_input_channels": 1}] if devices is None else devices
    return module


class FakeWhisper(types.ModuleType):
    def __init__(self, text="Do you have Dracula by Bram Stoker?", fail=None):
        super().__init__("faster_whisper")
        self.calls = []
        outer = self

        class WhisperModel:
            def __init__(self, name, device, compute_type):
                if fail:
                    raise OSError(fail)
                outer.calls.append(("init", name, device, compute_type))

            def transcribe(self, audio, **kw):
                outer.calls.append(("transcribe", kw))
                return iter([types.SimpleNamespace(text=f" {text} ")] if text else []), None

        self.WhisperModel = WhisperModel


class SpeechTestCase(unittest.TestCase):
    def setUp(self):
        FakeStream.instances = []
        speech._model, speech._model_name = None, ""
        self.addCleanup(setattr, speech, "_model", None)


class RecorderTests(SpeechTestCase):
    def test_records_in_memory_and_closes_the_stream(self):
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sounddevice()}):
            rec = speech.Recorder()
            rec.start()
            stream = FakeStream.instances[0]
            self.assertTrue(stream.started and rec.active)
            stream.feed(0.5)
            audio = rec.stop()
        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(len(audio), speech.SAMPLE_RATE // 2)
        self.assertTrue(stream.closed and not rec.active)

    def test_cancel_closes_and_drops_audio(self):
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sounddevice()}):
            rec = speech.Recorder()
            rec.start()
            FakeStream.instances[0].feed(0.5)
            rec.cancel()
            self.assertTrue(FakeStream.instances[0].closed)
            self.assertEqual(len(rec.stop()), 0)

    def test_length_cap_stops_collecting(self):
        sd = fake_sounddevice()
        with mock.patch.dict(sys.modules, {"sounddevice": sd}):
            rec = speech.Recorder(max_seconds=1)
            rec.start()
            with self.assertRaises(sd.CallbackStop):
                FakeStream.instances[0].feed(2)
            self.assertTrue(rec.limit_reached)
            self.assertEqual(len(rec.stop()), speech.SAMPLE_RATE)

    def test_start_twice_opens_one_stream(self):
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sounddevice()}):
            rec = speech.Recorder()
            rec.start()
            rec.start()
            rec.cancel()
        self.assertEqual(len(FakeStream.instances), 1)

    def test_no_input_device(self):
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sounddevice(devices=[{"max_input_channels": 0}])}):
            with self.assertRaises(speech.NoMicrophone):
                speech.Recorder().start()

    def test_permission_denied(self):
        sd = fake_sounddevice(start_error="Permission denied")
        with mock.patch.dict(sys.modules, {"sounddevice": sd}):
            with self.assertRaises(speech.PermissionDenied) as ctx:
                speech.Recorder().start()
        self.assertIn("Privacy & Security", str(ctx.exception))

    def test_sounddevice_missing(self):
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            with self.assertRaises(speech.PackagesMissing) as ctx:
                speech.Recorder().start()
        self.assertIn("pip install", str(ctx.exception))

    def test_portaudio_library_missing(self):
        class Boom:
            def __getattr__(self, name):
                raise OSError("PortAudio library not found")

        def fake_import(name, *a, **k):
            raise OSError("PortAudio library not found")

        with mock.patch.dict(sys.modules, {"sounddevice": None}), mock.patch("builtins.__import__", side_effect=fake_import):
            with self.assertRaises(speech.PackagesMissing) as ctx:
                speech._import_sounddevice()
        self.assertIn("libportaudio2", str(ctx.exception))


class TranscribeTests(SpeechTestCase):
    def speech_audio(self, seconds=1.0):
        return np.full(int(seconds * speech.SAMPLE_RATE), 0.1, dtype="float32")

    def test_transcribes_with_the_expected_settings(self):
        fw = FakeWhisper()
        with mock.patch.dict(sys.modules, {"faster_whisper": fw}):
            text = speech.transcribe(self.speech_audio())
        self.assertEqual(text, "Do you have Dracula by Bram Stoker?")
        self.assertEqual(fw.calls[0], ("init", speech.MODEL, "cpu", "int8"))
        opts = fw.calls[1][1]
        self.assertEqual((opts["language"], opts["vad_filter"]), ("en", True))

    def test_model_is_loaded_once(self):
        fw = FakeWhisper()
        with mock.patch.dict(sys.modules, {"faster_whisper": fw}):
            speech.transcribe(self.speech_audio())
            speech.transcribe(self.speech_audio())
        self.assertEqual([c[0] for c in fw.calls].count("init"), 1)

    def test_empty_transcript_is_nothing_heard(self):
        with mock.patch.dict(sys.modules, {"faster_whisper": FakeWhisper(text="")}):
            with self.assertRaises(speech.NothingHeard):
                speech.transcribe(self.speech_audio())

    def test_silence_and_too_short_never_reach_the_model(self):
        fw = FakeWhisper()
        with mock.patch.dict(sys.modules, {"faster_whisper": fw}):
            with self.assertRaises(speech.NothingHeard) as ctx:
                speech.transcribe(np.zeros(speech.SAMPLE_RATE, dtype="float32"))
            self.assertIn("Microphone", str(ctx.exception))  # exact zeros: a permission hint
            with self.assertRaises(speech.NothingHeard):
                speech.transcribe(self.speech_audio(0.05))
        self.assertEqual(fw.calls, [])

    def test_download_failure_names_the_size(self):
        with mock.patch.dict(sys.modules, {"faster_whisper": FakeWhisper(fail="offline")}):
            with self.assertRaises(speech.ModelDownloadFailed) as ctx:
                speech.transcribe(self.speech_audio())
        self.assertIn("MB", str(ctx.exception))
        self.assertIn("internet", str(ctx.exception))

    def test_faster_whisper_missing(self):
        with mock.patch.dict(sys.modules, {"faster_whisper": None}):
            with self.assertRaises(speech.PackagesMissing) as ctx:
                speech.transcribe(self.speech_audio())
            with self.assertRaises(speech.PackagesMissing):
                speech.check_packages()
        self.assertIn("faster-whisper", str(ctx.exception))

    def test_importing_the_module_needs_neither_package(self):
        self.assertFalse(hasattr(speech, "sounddevice") or hasattr(speech, "faster_whisper"))


if __name__ == "__main__":
    unittest.main()
