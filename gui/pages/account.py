"Account tab: profile, appearance, Face ID, and sign out."
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox, QVBoxLayout,
)

from .. import auth
from ..face_camera import missing_model
from ..face_enroll_dialog import FaceEnrollDialog
from ..face_model_download_dialog import ensure_face_models
from ..face_login import MIN_SCORE, similarity
from ..review_dialog import SuperUserModerationDialog
from ..session import Session
from ..widgets import Avatar, Column, Page, ThemeSwitch, make_button, make_label


class AccountPage(Page):
    sign_out_requested = Signal()

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        column = Column(max_width=560)
        outer.addWidget(column)
        col = column.col
        col.addWidget(make_label("Account", "h2"))
        row = QHBoxLayout()
        self.avatar = Avatar("?", 56)
        row.addWidget(self.avatar)
        row.addSpacing(12)
        who = QVBoxLayout()
        who.setSpacing(0)
        self.name = make_label("", "h3")
        self.email = make_label("", "muted")
        who.addWidget(self.name)
        who.addWidget(self.email)
        row.addLayout(who)
        row.addStretch()
        col.addLayout(row)
        col.addSpacing(8)

        col.addWidget(make_label("Appearance", "field"))
        col.addWidget(ThemeSwitch())
        col.addSpacing(14)

        # Keep the layout simple, like the current Account page.
        col.addWidget(make_label("Face ID", "field"))
        col.addWidget(make_label(
            "Use your camera to sign in. Your face scans are stored on this computer.",
            "muted", wrap=True,
        ))
        self.face_status = make_label("Not set up", "muted")
        col.addWidget(self.face_status)

        self.face_setup_btn = make_button("Set up Face ID", "primary", height=44)
        self.face_setup_btn.clicked.connect(self._set_up_face)
        col.addWidget(self.face_setup_btn)

        self.face_rescan_btn = make_button("Re-scan my face", "outline", height=44)
        self.face_rescan_btn.clicked.connect(self._set_up_face)
        col.addWidget(self.face_rescan_btn)

        self.face_remove_btn = make_button("Turn off Face ID", "outline", height=44)
        self.face_remove_btn.clicked.connect(self._turn_off_face)
        col.addWidget(self.face_remove_btn)

        col.addSpacing(14)
        self.su_btn = make_button("SU: Order Lists & Taboo Words", "primary", height=46)
        self.su_btn.clicked.connect(lambda: SuperUserModerationDialog(self.session, self).exec())
        col.addWidget(self.su_btn)
        col.addStretch()
        sign_out = make_button("Sign out", "outline", height=50)
        sign_out.clicked.connect(self.sign_out_requested)
        col.addWidget(sign_out)
        session.user_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        user = self.session.user
        self.avatar.set_initial(user.initial if user else "?")
        self.name.setText(user.name if user else "")
        self.email.setText(user.email if user else "")
        self.su_btn.setVisible(bool(user and user.is_admin))

        record = self.session.store.get_user(user.email) if user else None
        count = len(record.get("face_templates", [])) if record else 0
        self.face_status.setText(f"On ({count} scans)" if count else "Not set up")
        self.face_setup_btn.setVisible(bool(user) and count == 0)
        self.face_rescan_btn.setVisible(bool(user) and count > 0)
        self.face_remove_btn.setVisible(bool(user) and count > 0)

    def _confirm_password(self, email: str) -> bool:
        password, ok = QInputDialog.getText(
            self, "Confirm your password", "Enter your account password:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return False
        try:
            user = auth.authenticate_password(self.session.store, email, password)
        except auth.AuthError as error:
            QMessageBox.warning(self, "Face ID", str(error))
            return False
        if user is None:
            QMessageBox.warning(self, "Face ID", "Incorrect password. No changes were made.")
            return False
        return True

    def _face_is_registered_elsewhere(self, email: str, templates: list[list[float]]) -> bool:
        """Don't enroll the same face in two different local accounts."""
        for account in self.session.store.enrolled_face_accounts():
            if account["email"].lower() == email.lower():
                continue
            for old_scan in account["face_templates"]:
                if any(similarity(scan, old_scan) >= MIN_SCORE for scan in templates):
                    return True
        return False

    def _set_up_face(self) -> None:
        user = self.session.user
        if user is None:
            return
        email = user.email

        # Offer a one-time in-app download if the model files are missing.
        if missing_model() and not ensure_face_models(self):
            return

        consent = QMessageBox.question(
            self, "Set up Face ID",
            "Face ID will save numerical face data on this computer. "
            "It won't save camera photos, but the data is not encrypted and "
            "this prototype cannot reliably detect a printed photo. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if consent != QMessageBox.StandardButton.Yes:
            return
        if not self._confirm_password(email):
            return

        # The camera only returns scans. Saving happens here after every check.
        dialog = FaceEnrollDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.templates is None:
            return
        templates = dialog.templates

        # A dialog may remain open while the user/session changes.
        if self.session.user is None or self.session.user.email != email:
            return
        if len(templates) != 4:
            QMessageBox.warning(self, "Face ID", "Four complete scans are needed. Try again.")
            return
        if self._face_is_registered_elsewhere(email, templates):
            QMessageBox.warning(
                self, "Face ID",
                "This face may already be set up on another account on this computer. "
                "No scans were saved.",
            )
            return

        try:
            self.session.store.set_face_templates(email, templates)
        except (ValueError, TypeError) as error:
            QMessageBox.warning(self, "Face ID", str(error))
            return

        self.refresh()
        QMessageBox.information(self, "Face ID", "Face ID is on. You can now sign in with your camera.")

    def _turn_off_face(self) -> None:
        user = self.session.user
        if user is None:
            return
        email = user.email
        if not self._confirm_password(email):
            return
        answer = QMessageBox.question(
            self, "Turn off Face ID",
            "Remove the face scans saved for this account? Password sign-in will still work.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.session.user is None or self.session.user.email != email:
            return
        self.session.store.remove_face_templates(email)
        self.refresh()
        QMessageBox.information(self, "Face ID", "Face ID is turned off for this account.")
