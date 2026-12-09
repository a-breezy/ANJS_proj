"""The mic button on the Ask page, with the recorder and model replaced by fakes."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui import speech  # noqa: E402
from gui.pages import chat as chat_module  # noqa: E402
from gui.session import Session  # noqa: E402
from gui.store import Store  # noqa: E402

app = QApplication.instance() or QApplication([])


class FakeRecorder:
    made = []

    def __init__(self, start_error=None):
        self.active = False
        self.limit_reached = False
        self.cancelled = False
        self.start_error = start_error
        FakeRecorder.made.append(self)

    def start(self):
        if self.start_error:
            raise self.start_error
        self.active = True

    def stop(self):
        self.active = False
        return [0.1] * 16000

    def cancel(self):
        self.active = False
        self.cancelled = True


def wait_until(predicate, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


class VoiceChatTests(unittest.TestCase):
    def setUp(self):
        FakeRecorder.made = []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patches = [
            mock.patch.object(speech, "Recorder", FakeRecorder),
            mock.patch.object(speech, "check_packages", lambda: None),
            mock.patch.object(speech, "model_loaded", lambda: True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.transcribe = mock.Mock(return_value="Do you have Dracula by Bram Stoker?")
        p = mock.patch.object(speech, "transcribe", self.transcribe)
        p.start()
        self.addCleanup(p.stop)
        self.chat = chat_module.ChatPage(Session(Store(Path(folder.name) / "store.json")))
        self.addCleanup(self.chat.stop_voice)

    def click(self):
        self.chat.mic_btn.click()

    def test_idle_to_recording_to_text_in_box_and_not_sent(self):
        self.assertEqual(self.chat._voice_state, "idle")
        self.click()
        self.assertEqual(self.chat._voice_state, "recording")
        self.assertIn("Listening", self.chat.mic_btn.toolTip())
        self.click()
        self.assertEqual(self.chat._voice_state, "transcribing")
        self.assertFalse(self.chat.mic_btn.isEnabled())
        self.assertTrue(wait_until(lambda: self.chat._voice_state == "idle"))
        self.assertEqual(self.chat.input.text(), "Do you have Dracula by Bram Stoker?")
        self.assertEqual(self.chat._history, [])  # not sent
        self.assertFalse(self.chat.busy)
        self.assertTrue(self.chat.mic_btn.isEnabled())

    def test_transcript_is_appended_to_existing_text(self):
        self.chat.input.setText("Hello")
        self.click()
        self.click()
        wait_until(lambda: self.chat._voice_state == "idle")
        self.assertEqual(self.chat.input.text(), "Hello Do you have Dracula by Bram Stoker?")

    def test_never_two_recordings(self):
        self.click()
        self.chat._start_recording()
        self.assertEqual(len(FakeRecorder.made), 1)

    def test_new_chat_cancels_recording(self):
        self.click()
        recorder = FakeRecorder.made[0]
        self.chat.reset()
        self.assertTrue(recorder.cancelled)
        self.assertEqual(self.chat._voice_state, "idle")

    def test_result_after_new_chat_is_ignored(self):
        gate = []
        self.transcribe.side_effect = lambda audio: (gate.append(1), time.sleep(0.2), "late words")[2]
        self.click()
        self.click()
        wait_until(lambda: gate)
        self.chat.reset()
        time.sleep(0.4)
        app.processEvents()
        self.assertEqual(self.chat.input.text(), "")
        self.assertEqual(self.chat._voice_state, "idle")

    def test_hiding_the_page_stops_recording(self):
        self.click()
        recorder = FakeRecorder.made[0]
        self.chat.show()
        self.chat.hide()
        self.assertTrue(recorder.cancelled)

    def test_length_cap_stops_automatically(self):
        self.click()
        FakeRecorder.made[0].limit_reached = True
        self.chat._check_voice_limit()
        self.assertEqual(self.chat._voice_state, "transcribing")
        self.assertTrue(wait_until(lambda: self.chat._voice_state == "idle"))

    def test_errors_show_a_message_and_keep_typing_working(self):
        for exc in (speech.NoMicrophone("No microphone was found."), speech.PermissionDenied("Not allowed.")):
            FakeRecorder.made = []
            with mock.patch.object(speech, "Recorder", lambda e=exc: FakeRecorder(start_error=e)):
                self.click()
            self.assertEqual(self.chat._voice_state, "idle")
            self.assertEqual(self.chat.voice_status.text(), str(exc))
            self.assertFalse(self.chat.voice_status.isHidden())
        self.assertTrue(self.chat.input.isEnabled() and self.chat.send_btn.isEnabled())

    def test_transcription_error_is_shown(self):
        self.transcribe.side_effect = speech.NothingHeard("I didn't catch any words.")
        self.click()
        self.click()
        wait_until(lambda: self.chat._voice_state == "idle")
        self.assertEqual(self.chat.voice_status.text(), "I didn't catch any words.")
        self.assertEqual(self.chat.input.text(), "")

    def test_first_use_download_is_announced(self):
        seen = []
        self.chat._voice_bridge.status.connect(lambda _i, m: seen.append(m))
        with mock.patch.object(speech, "model_loaded", lambda: False), \
                mock.patch.object(speech, "model_downloaded", lambda: False), \
                mock.patch.object(speech, "load_model", lambda: None):
            self.click()
            self.click()
            wait_until(lambda: self.chat._voice_state == "idle")
        self.assertTrue(any("Downloading" in m and "MB" in m and "internet" in m for m in seen), seen)


class VoiceUnavailableTests(unittest.TestCase):
    def test_missing_packages_explain_and_typing_still_works(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        chat = chat_module.ChatPage(Session(Store(Path(folder.name) / "store.json")))
        with mock.patch.dict(sys.modules, {"sounddevice": None, "faster_whisper": None}):
            chat.mic_btn.click()
        self.assertEqual(chat._voice_state, "idle")
        self.assertIn("pip install", chat.voice_status.text())
        chat.input.setText("hello")
        self.assertTrue(chat.send_btn.isEnabled())
        chat.input.setText("")


if __name__ == "__main__":
    unittest.main()
