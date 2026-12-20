"""Four-step first-run wizard: welcome + terms, save folder, preferences,.

Split out of dialogs.py; everything here is still importable from dialogs."""

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    APP_NAME,
    __version__,
    tr,
)
from ui.dialogs.dialogs_basic import (
    _muted,
)


def _header(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "header")
    lbl.setWordWrap(True)
    return lbl


from core.downloads.services import setup_check_lines as setup_check_lines  # noqa: E402,F401  (logic lives in core)


class FirstRunWizard(QDialog):
    """A small wizard shown only on first launch.

    Navigation is a QStackedWidget of three pages with a shared Back /
    Next / Finish button row. The only mandatory step is accepting the
    terms on page 1 (Next is disabled until the checkbox is ticked).
    Nothing else is asked: folder, make default, done. Quality, tray and
    the rest keep their defaults and live in Settings."""

    TOTAL_STEPS = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Welcome to {app}", "Onboarding").format(app=APP_NAME))
        self.resize(640, 480)
        self.setMinimumSize(520, 400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_folder_page())
        self.pages.addWidget(self._build_default_page())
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

    def _build_folder_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        title = QLabel(tr("Welcome to {app}", "Onboarding").format(app=APP_NAME))
        title.setProperty("role", "header")
        layout.addWidget(title)
        layout.addWidget(_muted(tr("Version {v}", "Onboarding").format(v=__version__)))
        layout.addSpacing(4)
        layout.addWidget(_header(tr("Where should downloads go?", "Onboarding")))
        row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(Path.home() / "Downloads"))
        self.folder_edit.setPlaceholderText(tr("Choose a folder...", "Onboarding"))
        row.addWidget(self.folder_edit, 1)
        browse = QPushButton(tr("Browse...", "Onboarding"))
        browse.clicked.connect(self._browse_folder)
        row.addWidget(browse)
        layout.addLayout(row)

        layout.addSpacing(8)
        terms = QLabel(
            tr(
                "You are responsible for complying with the terms of service of the sites "
                "you download from, and with copyright law in your country. Only download "
                "content you have the rights to save.",
                "Onboarding",
            )
        )
        terms.setWordWrap(True)
        layout.addWidget(terms)
        self.accept_check = QCheckBox(tr("I understand and accept these terms", "Onboarding"))
        self.accept_check.toggled.connect(self._update_buttons)
        layout.addWidget(self.accept_check)
        layout.addStretch(1)
        return page

    def _build_default_page(self) -> QWidget:
        from core.system import associations

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)
        layout.addWidget(_header(tr("Make it your default?", "Onboarding")))
        layout.addWidget(
            _muted(
                tr(
                    "Downloads from your browser, magnet links and .torrent files can open here, and the app can "
                    "start quietly with Windows. You can change any of this later under File.",
                    "Onboarding",
                )
            )
        )
        self.default_check = QCheckBox(tr("Make {app} my default download manager", "Onboarding").format(app=APP_NAME))
        self.default_check.setChecked(associations.supported())
        self.default_check.setEnabled(associations.supported())
        layout.addWidget(self.default_check)
        if not associations.supported():
            layout.addWidget(_muted(tr("Available on Windows.", "Onboarding")))
        layout.addWidget(
            _muted(
                tr(
                    "The browser extension is installed from your browser, so it is the one step the app cannot do for you. "
                    "It is shown right after this window.",
                    "Onboarding",
                )
            )
        )
        layout.addStretch(1)
        return page

    def _build_tour_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)
        layout.addWidget(_header(tr("You're ready", "Onboarding")))
        layout.addWidget(
            _muted(
                tr(
                    "Paste or drop links on the Download page, then click Download. Press F1 for all shortcuts.",
                    "Onboarding",
                )
            )
        )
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
        self.setup_check_label.setText(
            "\n".join(("\u2713  " if level == "ok" else "\u26a0  ") + text for level, text in rows)
        )

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("Choose download folder", "Onboarding"),
            self.folder_edit.text() or str(Path.home()),
        )
        if chosen:
            self.folder_edit.setText(chosen)

    def _update_buttons(self, *_args) -> None:
        index = self.pages.currentIndex()
        self.step_label.setText(tr("Step {n} of {total}", "Onboarding").format(n=index + 1, total=self.TOTAL_STEPS))
        self.back_btn.setVisible(index > 0)
        if index == self.TOTAL_STEPS - 1:
            self._refresh_setup_check()
        self.next_btn.setText(tr("Finish", "Onboarding") if index == self.TOTAL_STEPS - 1 else tr("Next", "Onboarding"))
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
            "minimize_to_tray": True,
            "media_type": "video",
            "preferred_quality": "Best",
            "make_default": self.default_check.isChecked(),  # acted on by main(); not a saved setting
        }
        return result


def run_first_run_wizard(parent=None) -> dict | None:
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
    "0.1.6": (
        "What's new:\n"
        "  \u2022 A setup wizard for ffmpeg, aria2c and Deno, with PATH help\n"
        "  \u2022 The site grabber can follow links two pages deep and read script-built pages\n"
        '  \u2022 Tick boxes on results and "Download selected", and tabs in the Details pane\n'
        "  \u2022 Optional automatic cleanup of old partial files, and Reset on more Settings pages\n"
        "  \u2022 Richer dark colour presets and a fix for the sidebar highlight in compact density\n"
    ),
    "0.1.5": (
        "What's new:\n"
        "  \u2022 A new Feeds page, and the sidebar now says Add and Downloads\n"
        '  \u2022 "Download this" on a link card queues just that link\n'
        "  \u2022 A Details button on Downloads, and search in the command palette (Ctrl+K) finds downloads and history\n"
        "  \u2022 The Colour, Windows and Wallpaper colour sources work again in the packaged app\n"
        "  \u2022 Exports are written safely, and the partial-file cleanup can keep recent files\n"
    ),
    "0.1.4": (
        "What's new:\n"
        "  \u2022 RSS feeds can follow videos and audio, not only torrents\n"
        "  \u2022 Web console: read-only Torrents and History views\n"
        "  \u2022 Browser extension: send all tabs in a window\n"
        '  \u2022 Bandwidth presets, optional folders by file type, and "A new link..." when retrying\n'
        "  \u2022 Queue filter also matches the destination folder\n"
    ),
    "0.1.3": (
        "What's new:\n"
        "  \u2022 Updates are now checked against the project's signed checksums before anything is installed\n"
        '  \u2022 "Why is it waiting?": right-click a download for Activity and status\n'
        "  \u2022 Retries can double their delay each time (Settings)\n"
        '  \u2022 Choosing "Recommended" undoes what a profile changed\n'
        "  \u2022 Stricter file checks, safer file name templates, and screen-reader names for settings fields\n"
    ),
    "0.1.2": (
        "What's new:\n"
        "  \u2022 Phones and the browser extension can no longer send links that point inside your network (a setting allows it)\n"
        "  \u2022 Fixes for the headless server and the Docker image\n"
        "  \u2022 Export Everything now includes subscriptions and site rules\n"
        '  \u2022 Undo for cancelled items, "Try as a file download", and Reset buttons on settings pages\n'
        "  \u2022 Python 3.12 is supported\n"
    ),
    "0.1.1": (
        "What's new:\n"
        "  \u2022 A cleaner Queue, Torrents, History, Settings, Download and Tools layout\n"
        "  \u2022 A notice when a download finishes, with Show in folder\n"
        "  \u2022 Editable keyboard shortcuts (Help menu)\n"
        '  \u2022 "?" help next to advanced settings\n'
        "  \u2022 Limits on how fast other programs can use the local API\n"
    ),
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
        self.setWindowTitle(
            tr("What's new in {app} {version}", "Onboarding").format(
                app=APP_NAME,
                version=version,
            )
        )
        self.resize(560, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(14)

        header = QLabel(
            tr("What's new in {app} {version}", "Onboarding").format(
                app=APP_NAME,
                version=version,
            )
        )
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


def maybe_show_whats_new(settings: dict, parent=None) -> str | None:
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
