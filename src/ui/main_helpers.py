"""window helpers used only by the mixin below.

Split out of main_parts.py; everything here is still importable from main_parts."""

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
)
from typing import Optional
from core.base import (
    tr,
)
from core.utils import (
    validate_url,
)


def _extract_mdu_scheme_url(text: str) -> Optional[str]:
    """If `text` is an mdu:// URL of the form ``mdu://add?url=<url>``
    (or ``mdu://?url=<url>``), return the decoded, validated inner URL.
    Otherwise return None.

    Lets a "Send to Media Downloader" browser bookmarklet, an external
    tool, or a shell script feed a link into the app via a custom URL
    scheme. The scheme itself has to be registered with the OS (a
    packaging concern, not an app concern); this helper handles the
    format once the string has reached the app — whether via argv,
    the clipboard monitor, or a future IPC channel.

    Accepts both ``mdu://add?url=X`` (host=add) and ``mdu://?url=X``
    (host empty) because a bookmarklet can't reliably know which form
    the OS handler will forward.
    """
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.lower().startswith("mdu://"):
        return None
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    params = parse_qs(parsed.query)
    url_values = params.get("url") or params.get("u")
    if not url_values:
        return None
    candidate = (url_values[0] or "").strip()
    if not candidate:
        return None
    ok, checked = validate_url(candidate)
    return checked if ok else None


# Phase 2: sidebar nav model. (key, icon_name, translated_label) rows.
# Kept as one module constant so _build_sidebar and _build_ui agree on
# order and count without threading tuples between them.
_NAV_ITEMS = (
    ("download", "download",    "Download"),
    ("queue",    "list-checks", "Queue"),
    ("torrents", "share-2",     "Torrents"),
    ("history",  "history",     "History"),
    ("tools",    "wrench",      "Tools"),
    ("settings", "settings",    "Settings"),
)


# Phase 3: thumbnail-fetch cap - a runaway 20MB "thumbnail" would sit in
# memory forever, so cap at 2MB, which is plenty for a cover image.
_MAX_THUMBNAIL_BYTES = 2_000_000


# Largest URL list file read on the GUI thread (import, command-line argument).


class _ThumbnailEmbedChoiceDialog(QDialog):
    """Small modal that explains the WebM/embed conflict and asks the
    user how to proceed. Two non-cancel options, plus a remember
    checkbox that persists the choice to settings.

    Kept as a module-level class so it can be unit-tested without
    spinning up the whole app. The static `ask` method returns
    (choice, remember) where choice is "mkv" | "skip" | "cancel"."""

    def __init__(self, reason: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Thumbnail embedding not supported", "MainWindow"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)

        header = QLabel(tr("Thumbnail embedding not supported for this format", "MainWindow"))
        header.setProperty("role", "header")
        header.setWordWrap(True)
        layout.addWidget(header)

        body_text = {
            "video_webm": tr(
                "You've chosen WebM as the video container. WebM can't hold "
                "an embedded thumbnail, so the thumbnail would be written "
                "next to the video instead of attached to it.",
                "MainWindow",
            ),
            "video_auto_maybe_webm": tr(
                "Your container is set to \"Auto\". YouTube's higher-quality "
                "streams (VP9 / AV1) merge into a .webm file, which can't "
                "hold an embedded thumbnail. H.264-only sources are fine, "
                "so this only affects some downloads.",
                "MainWindow",
            ),
            "audio_auto_maybe_webm": tr(
                "Your audio format is set to \"Auto (keep original)\". Most "
                "video sites serve the audio inside a .webm container, "
                "which can't hold an embedded thumbnail.",
                "MainWindow",
            ),
            "audio_wav": tr(
                "WAV files can't hold an embedded thumbnail. The thumbnail "
                "would be written next to the audio instead.",
                "MainWindow",
            ),
        }.get(reason, tr("The chosen format can't hold an embedded thumbnail.", "MainWindow"))

        body = QLabel(body_text)
        body.setWordWrap(True)
        layout.addWidget(body)

        layout.addSpacing(4)
        prompt = QLabel(tr("What would you like to do?", "MainWindow"))
        prompt.setProperty("role", "title")
        layout.addWidget(prompt)

        self.mkv_radio = QRadioButton(tr(
            "Switch to a compatible container (MKV for video, Opus for audio) and embed",
            "MainWindow",
        ))
        self.mkv_radio.setChecked(True)
        layout.addWidget(self.mkv_radio)

        mkv_hint = QLabel(tr(
            "Lossless remux — no re-encoding, no quality change. Only the "
            "container extension changes.",
            "MainWindow",
        ))
        mkv_hint.setProperty("role", "muted")
        mkv_hint.setWordWrap(True)
        mkv_hint.setIndent(24)
        layout.addWidget(mkv_hint)

        self.skip_radio = QRadioButton(tr(
            "Keep the current format and don't embed — download the thumbnail alongside",
            "MainWindow",
        ))
        layout.addWidget(self.skip_radio)

        skip_hint = QLabel(tr(
            "The image file stays next to the video or audio file instead "
            "of being attached.",
            "MainWindow",
        ))
        skip_hint.setProperty("role", "muted")
        skip_hint.setWordWrap(True)
        skip_hint.setIndent(24)
        layout.addWidget(skip_hint)

        self.remember_check = QCheckBox(tr("Remember my choice for future downloads", "MainWindow"))
        self.remember_check.setChecked(False)
        layout.addSpacing(6)
        layout.addWidget(self.remember_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
        )
        buttons.button(QDialogButtonBox.Ok).setText(tr("Continue", "MainWindow"))
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self.deleteLater)

    @classmethod
    def ask(cls, parent, reason: str):
        dlg = cls(reason, parent)
        accepted = dlg.exec() == QDialog.Accepted
        if not accepted:
            return "cancel", False
        choice = "mkv" if dlg.mkv_radio.isChecked() else "skip"
        return choice, dlg.remember_check.isChecked()
