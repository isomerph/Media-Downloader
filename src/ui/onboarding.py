"""
Four-step first-run wizard: welcome + terms, save folder, preferences,
quick tour with a setup check.

Replaces the single legal-disclaimer dialog that used to run before the
main window. Shown only when CONFIG_PATH doesn't yet exist, so existing
users are never interrupted by it. Returns a partial settings dict that
main() feeds through persistence.validate_settings() and save_settings().
"""

import os
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget, QTextEdit
)

from core.constants import APP_NAME, __version__
from core.i18n import tr


def _muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


def _header(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "header")
    lbl.setWordWrap(True)
    return lbl


def setup_check_lines(folder: str, ffmpeg_path: Optional[str]) -> List[Tuple[str, str]]:
    """(level, message) rows for the wizard's last page. ``level`` is
    "ok" or "warn". Pure so it can be tested without a window."""
    rows: List[Tuple[str, str]] = []
    folder = (folder or "").strip()
    target = Path(folder) if folder else None
    probe = target
    while probe is not None and not probe.exists() and probe.parent != probe:
        probe = probe.parent  # nearest existing ancestor: where the folder would be created
    if target is None:
        rows.append(("warn", tr("No download folder chosen yet.", "Onboarding")))
    elif probe is not None and probe.exists() and os.access(str(probe), os.W_OK):
        rows.append(("ok", tr("Downloads will be saved to {folder}", "Onboarding").format(folder=folder)))
    else:
        rows.append(("warn", tr("{folder} can't be written to - pick another folder.", "Onboarding").format(folder=folder)))
    if ffmpeg_path:
        rows.append(("ok", tr("FFmpeg found - merging video and audio and converting formats will work.", "Onboarding")))
    else:
        rows.append(("warn", tr(
            "FFmpeg not found. Downloads still work, but merging the best video and "
            "audio, and converting to MP3, need it. Settings \u2192 Dependencies can help.",
            "Onboarding",
        )))
    return rows


class FirstRunWizard(QDialog):
    """A small wizard shown only on first launch.

    Navigation is a QStackedWidget of three pages with a shared Back /
    Next / Finish button row. The only mandatory step is accepting the
    terms on page 1 (Next is disabled until the checkbox is ticked);
    pages 2 and 3 have sensible defaults, so a user who just clicks
    through still gets a working setup."""

    TOTAL_STEPS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Welcome to {app}", "Onboarding").format(app=APP_NAME))
        self.resize(640, 480)
        self.setMinimumSize(520, 400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_welcome_page())
        self.pages.addWidget(self._build_folder_page())
        self.pages.addWidget(self._build_preferences_page())
        self.pages.addWidget(self._build_tour_page())
        layout.addWidget(self.pages, 1)

        nav_row = QHBoxLayout()
        self.step_label = _muted("")
        nav_row.addWidget(self.step_label)
        nav_row.addStretch(1)
        self.back_btn = QPushButton(tr("Back", "Onboarding"))
        self.back_btn.clicked.connect(self._go_back)
        nav_row.addWidget(self.back_btn)
        self.next_btn = QPushButton(tr("Next", "Onboarding"))
        self.next_btn.setProperty("variant", "accent")
        self.next_btn.clicked.connect(self._go_next)
        nav_row.addWidget(self.next_btn)
        layout.addLayout(nav_row)

        self.pages.currentChanged.connect(self._update_buttons)
        self._update_buttons()
        # L10: defensive deleteLater for symmetry with the other dialogs.
        # Only runs once per process today, but a future "reset first-run
        # wizard from Settings" flow would leak one wizard per reset
        # without this.
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------

    def _build_welcome_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        title = QLabel(tr("Welcome to {app}", "Onboarding").format(app=APP_NAME))
        title.setProperty("role", "header")
        layout.addWidget(title)
        layout.addWidget(_muted(tr("Version {v}", "Onboarding").format(v=__version__)))

        layout.addSpacing(8)

        layout.addWidget(_muted(tr(
            "This app downloads videos and audio from the internet using yt-dlp. "
            "Before you start, please read and accept the terms below.",
            "Onboarding",
        )))

        terms = QLabel(tr(
            "You are responsible for complying with the terms of service of the sites "
            "you download from, and with copyright law in your country. Only download "
            "content you have the rights to save.",
            "Onboarding",
        ))
        terms.setWordWrap(True)
        layout.addWidget(terms)

        layout.addSpacing(8)
        self.accept_check = QCheckBox(tr("I understand and accept these terms", "Onboarding"))
        self.accept_check.toggled.connect(self._update_buttons)
        layout.addWidget(self.accept_check)

        layout.addStretch(1)
        return page

    def _build_folder_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        layout.addWidget(_header(tr("Where should downloads go?", "Onboarding")))
        layout.addWidget(_muted(tr(
            "This is where finished files will be saved. You can change it later "
            "in Settings, and per-download from the Download page.",
            "Onboarding",
        )))

        row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(Path.home() / "Downloads"))
        self.folder_edit.setPlaceholderText(tr("Choose a folder...", "Onboarding"))
        row.addWidget(self.folder_edit, 1)
        browse = QPushButton(tr("Browse...", "Onboarding"))
        browse.clicked.connect(self._browse_folder)
        row.addWidget(browse)
        layout.addLayout(row)

        layout.addStretch(1)
        return page

    def _build_tour_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)
        layout.addWidget(_header(tr("You're ready", "Onboarding")))
        layout.addWidget(_muted(tr("How it works:", "Onboarding")))
        for line in (
            tr("1.  Paste or drop one or more links on the Download page.", "Onboarding"),
            tr("2.  Pick a quality, or leave it on the default.", "Onboarding"),
            tr("3.  Click Download. Progress, pause and retry live on the Queue page.", "Onboarding"),
            tr("Tip: press Ctrl+K for the command palette, or F1 for all shortcuts.", "Onboarding"),
        ):
            label = QLabel(line)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addSpacing(8)
        layout.addWidget(_header(tr("Setup check", "Onboarding")))
        self.setup_check_label = QLabel("")
        self.setup_check_label.setWordWrap(True)
        layout.addWidget(self.setup_check_label)
        layout.addStretch(1)
        return page

    def _refresh_setup_check(self) -> None:
        try:
            from core.utils import find_ffmpeg
            ffmpeg = find_ffmpeg()
        except Exception:  # noqa: BLE001
            ffmpeg = None
        rows = setup_check_lines(self.folder_edit.text(), ffmpeg)
        self.setup_check_label.setText("\n".join(
            ("\u2713  " if level == "ok" else "\u26a0  ") + text for level, text in rows
        ))

    def _build_preferences_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        layout.addWidget(_header(tr("How will you use it?", "Onboarding")))
        layout.addWidget(_muted(tr(
            "These set the defaults. Every download can still be adjusted "
            "individually - nothing here is final.",
            "Onboarding",
        )))

        layout.addWidget(QLabel(tr("Default download type:", "Onboarding")))
        self.quality_combo = QComboBox()
        self.quality_combo.addItem(tr("Video, best quality available", "Onboarding"), "video_best")
        self.quality_combo.addItem(tr("Video, capped at 1080p", "Onboarding"), "video_1080")
        self.quality_combo.addItem(tr("Audio only (MP3)", "Onboarding"), "audio")
        layout.addWidget(self.quality_combo)

        layout.addSpacing(12)
        self.tray_check = QCheckBox(tr(
            "Minimize to the system tray when I close the window", "Onboarding",
        ))
        self.tray_check.setChecked(True)
        self.tray_check.setToolTip(tr(
            "Downloads keep running in the background. Turn this off to make "
            "the X button fully quit the app instead.",
            "Onboarding",
        ))
        layout.addWidget(self.tray_check)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Choose download folder", "Onboarding"),
            self.folder_edit.text() or str(Path.home()),
        )
        if chosen:
            self.folder_edit.setText(chosen)

    def _update_buttons(self, *_args) -> None:
        index = self.pages.currentIndex()
        self.step_label.setText(
            tr("Step {n} of {total}", "Onboarding").format(n=index + 1, total=self.TOTAL_STEPS)
        )
        self.back_btn.setVisible(index > 0)
        if index == self.TOTAL_STEPS - 1:
            self._refresh_setup_check()
        self.next_btn.setText(
            tr("Finish", "Onboarding") if index == self.TOTAL_STEPS - 1
            else tr("Next", "Onboarding")
        )
        # The Next button is disabled on the welcome page until the user
        # accepts the terms - the only mandatory step.
        if index == 0:
            self.next_btn.setEnabled(self.accept_check.isChecked())
        else:
            self.next_btn.setEnabled(True)

    def _go_back(self) -> None:
        self.pages.setCurrentIndex(max(0, self.pages.currentIndex() - 1))

    def _go_next(self) -> None:
        if self.pages.currentIndex() < self.TOTAL_STEPS - 1:
            self.pages.setCurrentIndex(self.pages.currentIndex() + 1)
        else:
            self.accept()

    # ------------------------------------------------------------------
    # Result
    # ------------------------------------------------------------------

    def result_settings(self) -> dict:
        """Partial settings dict. Missing keys default via
        persistence.validate_settings()."""
        result: dict = {
            "folder": self.folder_edit.text().strip() or str(Path.home() / "Downloads"),
            "minimize_to_tray": self.tray_check.isChecked(),
        }
        choice = self.quality_combo.currentData()
        if choice == "audio":
            result["media_type"] = "audio"
            result["audio_format"] = "MP3"
        elif choice == "video_1080":
            result["media_type"] = "video"
            result["preferred_quality"] = "1080p"
        else:
            result["media_type"] = "video"
            result["preferred_quality"] = "Best"
        return result


def run_first_run_wizard(parent=None) -> Optional[dict]:
    """Show the wizard modally. Returns the settings dict on Finish, or
    None if the user cancelled / closed the dialog."""
    wizard = FirstRunWizard(parent)
    if wizard.exec() == QDialog.Accepted:
        return wizard.result_settings()
    return None


# Item 5: What's New dialog shown once per version bump.

# Curated release notes keyed by version. A version without an entry
# here produces no dialog, so a patch release with no user-visible
# changes simply doesn't nag anyone. The newest key wins when
# multiple versions are skipped (e.g. 0.1.0 -> 0.3.0 shows 0.3.0
# only).
_WHATS_NEW_NOTES = {
    "0.1.0": (
        "First release. Highlights:\n"
        "  \u2022 Download video/audio from any yt-dlp-supported site\n"
        "  \u2022 Persistent queue with pause, priority, and retry\n"
        "  \u2022 Scheduled start (one-shot or recurring)\n"
        "  \u2022 Post-download verification and SHA-256 fingerprinting\n"
        "  \u2022 Audio/video post-processing tools\n"
        "  \u2022 Cookie profile manager and in-app login browser\n"
        "  \u2022 Statistics dashboard\n"
    ),
}


class WhatsNewDialog(QDialog):
    """Item 5: shows the release notes for the current version after an
    update.

    Triggered from main.main() when settings["last_seen_version"] is
    non-empty (i.e. this is an update, not a first install) and differs
    from __version__. The dialog is purely informational; it doesn't
    write settings itself - the caller stamps last_seen_version after
    it closes so a crash mid-dialog doesn't lose the notice.
    """

    def __init__(self, version: str, notes: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("What's new in {app} {version}", "Onboarding").format(
            app=APP_NAME, version=version,
        ))
        self.resize(560, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(14)

        header = QLabel(tr("What's new in {app} {version}", "Onboarding").format(
            app=APP_NAME, version=version,
        ))
        header.setProperty("role", "header")
        header.setWordWrap(True)
        layout.addWidget(header)

        body = QTextEdit()
        body.setReadOnly(True)
        body.setPlainText(notes)
        layout.addWidget(body, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        ok_btn = QPushButton(tr("Got it", "Onboarding"))
        ok_btn.setProperty("variant", "accent")
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)
        self.finished.connect(self.deleteLater)


def maybe_show_whats_new(settings: dict, parent=None) -> Optional[str]:
    """Item 5: show the What's New dialog if this is an update to a
    version with release notes.

    Returns the version string whose notes were shown, or None if no
    dialog was displayed. Callers (main.main) stamp the returned
    version into settings["last_seen_version"] and save.
    """
    last_seen = str(settings.get("last_seen_version", "") or "").strip()
    current = __version__
    if not last_seen or last_seen == current:
        return None
    notes = _WHATS_NEW_NOTES.get(current)
    if not notes:
        return None
    dlg = WhatsNewDialog(current, notes, parent)
    dlg.exec()
    return current