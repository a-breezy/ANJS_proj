"""One-time integration for Step 4 of the Sonder Face ID feature.

Run from the project folder: python scripts/apply_face_model_setup.py
Only changes exact known blocks; doesn't touch face templates or account data.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
changes = {}


def replace(path, old, new):
    full = ROOT / path
    if not full.is_file():
        raise RuntimeError(f"Missing file: {path}")
    content = changes.get(full, full.read_text(encoding="utf-8"))
    if old in content:
        if content.count(old) != 1:
            raise RuntimeError(f"Found {content.count(old)} matches in {path}; stopped for safety")
        changes[full] = content.replace(old, new, 1)
    elif new in content:
        print(f"Already updated: {path}")
    else:
        raise RuntimeError(
            f"Could not find the expected code in {path}. "
            "No files were changed; your branch may have different code."
        )


try:
    replace(
        "gui/pages/account.py",
        "from ..face_enroll_dialog import FaceEnrollDialog\n",
        "from ..face_enroll_dialog import FaceEnrollDialog\n"
        "from ..face_model_download_dialog import ensure_face_models\n",
    )
    replace(
        "gui/pages/account.py",
        '''        missing = missing_model()
        if missing:
            QMessageBox.warning(
                self, "Face ID files needed",
                f"Face ID needs a model file ({missing}). "
                "For now, see FACE_ID_SETUP.md to install it.",
            )
            return
''',
        '''        # Offer a one-time in-app download if the model files are missing.
        if missing_model() and not ensure_face_models(self):
            return
''',
    )
    replace(
        "gui/pages/login.py",
        "from ..face_dialog import FaceScanDialog\n",
        "from ..face_dialog import FaceScanDialog\n"
        "from ..face_model_download_dialog import ensure_face_models\n",
    )
    replace(
        "gui/pages/login.py",
        '''        if not self.store.enrolled_face_accounts():
            self.caption.setText("No face enrolled yet. Create an account and run the enrollment script first.")
            return
''',
        '''        if not self.store.enrolled_face_accounts():
            self.caption.setText("No face enrolled yet. Sign in with your password, then set up Face ID in Account.")
            return
        if not ensure_face_models(self):
            self.caption.setText("Face ID files are needed. You can still sign in with your password.")
            return
''',
    )
    replace(
        "tests/test_face_gui.py",
        '        with patch("gui.pages.login.FaceScanDialog", SuccessfulScan):\n',
        '        with patch("gui.pages.login.FaceScanDialog", SuccessfulScan), \\\n             patch("gui.pages.login.ensure_face_models", return_value=True):\n',
    )
    replace(
        "tests/test_face_gui.py",
        '        with patch("gui.pages.login.FaceScanDialog", CanceledScan):\n',
        '        with patch("gui.pages.login.FaceScanDialog", CanceledScan), \\\n             patch("gui.pages.login.ensure_face_models", return_value=True):\n',
    )
    replace(
        "tests/test_gui_smoke.py",
        '''    def test_face_scan_does_not_sign_in_without_enrolled_face(self) -> None:
        original = login_module.SCAN_MS
        login_module.SCAN_MS = 30
        try:
            self.win.show_login()
            self.win.login.scan_btn.click()
            self.assertFalse(self.win.login.scan_btn.isEnabled())
            QTest.qWait(200)
        finally:
            login_module.SCAN_MS = original
        self.assertIs(self.win.stack.currentWidget(), self.win.login)
''',
        '''    def test_face_scan_does_not_sign_in_without_enrolled_face(self) -> None:
        # When nobody has enrolled, clicking Scan should not open the camera.
        self.win.show_login()
        with mock.patch.object(login_module, "FaceScanDialog") as dialog:
            self.win.login.scan_btn.click()
            dialog.assert_not_called()
        self.assertTrue(self.win.login.scan_btn.isEnabled())
        self.assertIn("No face enrolled", self.win.login.caption.text())
        self.assertIs(self.win.stack.currentWidget(), self.win.login)
''',
    )
    doc_path = ROOT / "FACE_ID_SETUP.md"
    text = doc_path.read_text(encoding="utf-8")
    start = text.index("## 2. Download model files")
    end = text.index("## 3. Create a local account", start)
    new_section = '''## 2. Face ID model files (automatic setup)

Face ID uses YOLOv8 Face for detection, OpenCV YuNet for face alignment, and OpenCV SFace for recognition. The first time you use **Account > Set up Face ID**, Sonder will offer to download any missing model files (about 45 MB total). Confirm the download, and wait for it to finish. The **Face > Scan my face** login button can also prompt if models are missing.

The models are saved in `.data/models` (Git-ignored), **not** in the Git repository. Already installed model files are left alone. Newly downloaded files are checked against their official SHA-256 hashes before installation; an interrupted or invalid download is not installed. You can cancel or use password login instead. An internet connection is needed for the initial download only.

For manual recovery, download and place these files in `.data/models`:

- `yolov8n-face.pt` — [YOLOv8 Face release](https://github.com/akanametov/yolo-face/releases/download/1.0.0/yolov8n-face.pt)
- `face_detection_yunet_2023mar.onnx` — [OpenCV YuNet](https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx)
- `face_recognition_sface_2021dec.onnx` — [OpenCV SFace](https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx)

Only obtain model files from sources you trust. Do not commit them, face photos, or `.data/store.json`.

'''
    if start >= 0 and end > start:
        text = text[:start] + new_section + text[end:]
    old_enrollment_start = text.index("## 4. Enroll a face")
    old_enrollment_end = text.index("## 5. Log in using your face", old_enrollment_start)
    new_enrollment = '''## 4. Set up Face ID inside Sonder

1. Sign in with your account password and open **Account > Set up Face ID**.
2. If model files are missing, approve the one-time download.
3. Read the biometric-data consent notice and enter your account password to confirm.
4. Follow the onscreen camera prompts; Sonder collects **four** face scans automatically.
5. After checking that your face is not enrolled on a different local account, the app saves your templates. The Account page now displays **On (4 scans)**.

You can use **Re-scan my face** to replace the four scans or **Turn off Face ID** to remove them (password confirmation is required). If you cancel scanning, nothing new is saved. Raw camera photos are not stored by enrollment. A face already registered on another local account cannot be reused, to avoid ambiguous login.

For developers, `python scripts/enroll_face.py` is still available as the old manual enrollment tool.

'''
    text = text[:old_enrollment_start] + new_enrollment + text[old_enrollment_end:]
    if "## 2. Face ID model files (automatic setup)" not in doc_path.read_text(encoding="utf-8"):
        changes[doc_path] = text
    for path, content in changes.items():
        # All checks have completed; only now update the files.
        path.write_text(content, encoding="utf-8")
        print("Updated:", path.relative_to(ROOT))
    print("Step 4 integration applied. All local accounts and face templates were left alone.")
except (RuntimeError, ValueError, OSError) as error:
    print("Step 4 stopped:", error, file=sys.stderr)
    sys.exit(1)
