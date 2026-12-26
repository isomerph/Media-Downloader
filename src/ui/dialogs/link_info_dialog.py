"""Link Info dialog: a read-only technical breakdown of a checked link (split out of panels.py)."""

from PySide6.QtCore import (
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    tr,
)
from core.utils import (
    build_technical_format_rows,
    format_count,
    format_duration,
    format_size,
    format_upload_date,
)
from ui.pages.options_panel import _muted

# ============================================================================
# link_info_dialog - Link Info dialog: a read-only technical breakdown of a checked link.
# ============================================================================


def _hertz(value) -> str:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return "\u2014"
    return f"{number} Hz" if number > 0 else "\u2014"


def _kbps(value) -> str:
    """'128 kbps' for a number or numeric text, an em dash for anything else."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "\u2014"
    return f"{number:.0f} kbps" if number > 0 else "\u2014"


class LinkInfoDialog(QDialog):
    """Read-only view of everything the extractor reported for a link."""

    def __init__(self, url: str, result: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Link info", "LinkInfoDialog"))
        self.resize(940, 640)
        self.setMinimumSize(700, 480)
        self.url = url
        self.result = result
        self._rows = build_technical_format_rows(result.get("formats") or [])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(12)

        self._build_header(layout)
        self._build_tabs(layout)
        self._build_footer(layout)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_header(self, layout: QVBoxLayout) -> None:
        info = self.result.get("info") or {}

        title = QLabel(info.get("title") or self.url)
        title.setTextFormat(Qt.PlainText)
        title.setProperty("role", "header")
        title.setWordWrap(True)
        layout.addWidget(title)

        meta_parts = []
        duration = info.get("duration_string") or format_duration(info.get("duration"))
        if duration and duration != "Unknown":
            meta_parts.append(duration)
        if info.get("uploader"):
            meta_parts.append(str(info["uploader"]))
        if self.result.get("website"):
            meta_parts.append(str(self.result["website"]))
        view_count = info.get("view_count")
        if view_count is not None:
            meta_parts.append(tr("{n} views", "LinkInfoDialog").format(n=format_count(view_count)))
        like_count = self.result.get("like_count")
        if like_count is not None:
            meta_parts.append(tr("{n} likes", "LinkInfoDialog").format(n=format_count(like_count)))
        upload_date = self.result.get("upload_date")
        if upload_date:
            formatted = format_upload_date(upload_date)
            if formatted and formatted != "Unknown":
                meta_parts.append(formatted)
        if self.result.get("video_id"):
            meta_parts.append(tr("ID {id}", "LinkInfoDialog").format(id=self.result["video_id"]))
        layout.addWidget(_muted("  ·  ".join(meta_parts)))

        url_label = _muted(self.url)
        url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(url_label)

    def _build_tabs(self, layout: QVBoxLayout) -> None:
        self.tabs = QTabWidget()
        self.tabs.setObjectName("linkInfoTabs")

        self.tabs.addTab(self._build_formats_tab(), tr("Formats", "LinkInfoDialog"))
        self.tabs.addTab(self._build_audio_tab(), tr("Audio", "LinkInfoDialog"))
        self.tabs.addTab(self._build_subtitles_tab(), tr("Subtitles", "LinkInfoDialog"))
        # Item 18: only add the Chapters tab when the extractor
        # actually reported chapters. A video without chapter markers
        # has nothing to preview, and an empty tab is noise.
        if (self.result.get("info") or {}).get("chapters"):
            self.tabs.addTab(
                self._build_chapters_tab(),
                tr("Chapters", "LinkInfoDialog"),
            )

        layout.addWidget(self.tabs, 1)

    def _build_formats_tab(self) -> QWidget:
        table = QTableWidget(len(self._rows), 9)
        table.setHorizontalHeaderLabels(
            [
                tr("ID", "LinkInfoDialog"),
                tr("Type", "LinkInfoDialog"),
                tr("Resolution", "LinkInfoDialog"),
                tr("FPS", "LinkInfoDialog"),
                tr("Video codec", "LinkInfoDialog"),
                tr("Audio codec", "LinkInfoDialog"),
                tr("Bitrate", "LinkInfoDialog"),
                tr("Size", "LinkInfoDialog"),
                tr("Container", "LinkInfoDialog"),
            ]
        )
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setColumnWidth(0, 80)
        table.setColumnWidth(1, 110)
        table.setColumnWidth(2, 90)
        table.setColumnWidth(3, 55)
        table.setColumnWidth(4, 100)
        table.setColumnWidth(5, 100)
        table.setColumnWidth(6, 85)
        table.setColumnWidth(7, 90)
        table.horizontalHeader().setStretchLastSection(True)

        for r, row in enumerate(self._rows):
            type_label = {
                "video_audio": tr("Video+Audio", "LinkInfoDialog"),
                "video": tr("Video only", "LinkInfoDialog"),
                "audio": tr("Audio only", "LinkInfoDialog"),
            }.get(row["type"], str(row["type"]))
            values = [
                row["format_id"],
                type_label,
                row["resolution"],
                row["fps_label"],
                row["vcodec"],
                row["acodec"],
                row["bitrate_label"],
                row["size"],
                row["container"] + (f"  ·  {row.get('hdr_label') or 'HDR'}" if row.get("hdr") else ""),
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setData(Qt.UserRole, row)
                table.setItem(r, c, item)

            # Multi-line tooltip with raw codec strings so the friendly
            # labels (H.264, AAC) can be checked against the actual
            # yt-dlp identifier (avc1.640028, mp4a.40.2).
            raw_tip = []
            if row.get("vcodec_raw") and row["vcodec_raw"] != "—":
                raw_tip.append(f"vcodec: {row['vcodec_raw']}")
            if row.get("acodec_raw") and row["acodec_raw"] != "—":
                raw_tip.append(f"acodec: {row['acodec_raw']}")
            if row.get("dynamic_range"):
                raw_tip.append(f"dynamic_range: {row['dynamic_range']}")
            if raw_tip:
                tooltip = "\n".join(raw_tip)
                for c in range(table.columnCount()):
                    table.item(r, c).setToolTip(tooltip)

        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(
            _muted(
                tr(
                    "Every format yt-dlp reported for this link. Hover a row for the raw codec string.",
                    "LinkInfoDialog",
                )
            )
        )
        host_layout.addWidget(table, 1)
        return host

    def _build_audio_tab(self) -> QWidget:
        audio_formats = self.result.get("audio_formats") or []
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)

        if not audio_formats:
            host_layout.addWidget(
                _muted(
                    tr(
                        "This extractor didn't report any standalone audio streams.",
                        "LinkInfoDialog",
                    )
                )
            )
            return host

        host_layout.addWidget(
            _muted(
                tr(
                    "The standalone audio streams the site offers. In a "
                    "video+audio download the app picks the best available one "
                    "automatically.",
                    "LinkInfoDialog",
                )
            )
        )

        table = QTableWidget(len(audio_formats), 6)
        table.setHorizontalHeaderLabels(
            [
                tr("Format ID", "LinkInfoDialog"),
                tr("Codec", "LinkInfoDialog"),
                tr("Bitrate", "LinkInfoDialog"),
                tr("Sample rate", "LinkInfoDialog"),
                tr("Channels", "LinkInfoDialog"),
                tr("Size", "LinkInfoDialog"),
            ]
        )
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setColumnWidth(0, 90)
        table.setColumnWidth(1, 100)
        table.setColumnWidth(2, 100)
        table.setColumnWidth(3, 120)
        table.setColumnWidth(4, 90)
        table.horizontalHeader().setStretchLastSection(True)

        for r, fmt in enumerate(audio_formats):
            acodec = (fmt.get("acodec") or "").lower()
            codec_label = {
                "aac": "AAC",
                "opus": "Opus",
                "vorbis": "Vorbis",
                "mp3": "MP3",
                "flac": "FLAC",
                "wav": "WAV",
            }.get(acodec.split(".")[0], fmt.get("acodec") or "—")
            abr = fmt.get("abr")
            sample_rate = fmt.get("asr") or fmt.get("sample_rate")
            channels = fmt.get("audio_channels")
            filesize = fmt.get("filesize") or fmt.get("filesize_approx")
            values = [
                fmt.get("format_id", ""),
                codec_label,
                _kbps(abr),
                _hertz(sample_rate),
                str(channels) if channels else "—",
                format_size(filesize) if filesize else "—",
            ]
            for c, value in enumerate(values):
                table.setItem(r, c, QTableWidgetItem(str(value)))

        host_layout.addWidget(table, 1)
        return host

    def _build_subtitles_tab(self) -> QWidget:
        langs = self.result.get("subtitle_langs") or []
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)

        if not langs:
            host_layout.addWidget(
                _muted(
                    tr(
                        "No subtitle tracks reported for this link.",
                        "LinkInfoDialog",
                    )
                )
            )
            return host

        host_layout.addWidget(
            _muted(
                tr(
                    "Subtitle languages the extractor offers, including "
                    "auto-generated captions. Pick the ones you want in Advanced "
                    "options.",
                    "LinkInfoDialog",
                )
            )
        )
        list_widget = QListWidget()
        list_widget.setAlternatingRowColors(True)
        for lang in langs:
            list_widget.addItem(QListWidgetItem(lang))
        host_layout.addWidget(list_widget, 1)
        return host

    def _build_chapters_tab(self) -> QWidget:
        """Item 18: preview the chapter list before download.

        The extractor reports chapters as a list of dicts with
        start_time / end_time / title. Duration is derived here (the
        extractor doesn't always provide one). If the split_chapters
        option is enabled at download time, each chapter becomes its
        own output file; this tab is the preview of what that would
        produce."""
        chapters = (self.result.get("info") or {}).get("chapters") or []
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)

        if not chapters:
            host_layout.addWidget(
                _muted(
                    tr(
                        "This link has no chapter markers.",
                        "LinkInfoDialog",
                    )
                )
            )
            return host

        host_layout.addWidget(
            _muted(
                tr(
                    "Chapter markers reported by the extractor. Enable "
                    "\u201cSplit into separate files by chapter\u201d in "
                    "Advanced options to produce one file per chapter.",
                    "LinkInfoDialog",
                )
            )
        )

        table = QTableWidget(len(chapters), 4)
        table.setHorizontalHeaderLabels(
            [
                tr("#", "LinkInfoDialog"),
                tr("Title", "LinkInfoDialog"),
                tr("Start", "LinkInfoDialog"),
                tr("Duration", "LinkInfoDialog"),
            ]
        )
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setColumnWidth(0, 40)
        table.setColumnWidth(1, 400)
        table.horizontalHeader().setStretchLastSection(True)

        for r, ch in enumerate(chapters):
            start = ch.get("start_time")
            end = ch.get("end_time")
            duration = None
            try:
                if start is not None and end is not None:
                    duration = max(0.0, float(end) - float(start))
            except (TypeError, ValueError):
                duration = None
            title = (ch.get("title") or "").strip() or tr(
                "(untitled)",
                "LinkInfoDialog",
            )
            values = [
                str(r + 1),
                title,
                format_duration(start) if start is not None else "\u2014",
                format_duration(duration) if duration is not None else "\u2014",
            ]
            for c, value in enumerate(values):
                table.setItem(r, c, QTableWidgetItem(value))

        host_layout.addWidget(table, 1)
        return host

    def _build_footer(self, layout: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addStretch(1)

        copy_btn = QPushButton(tr("Copy as text", "LinkInfoDialog"))
        copy_btn.setToolTip(
            tr(
                "Copy every format as a plain-text table for pasting elsewhere.",
                "LinkInfoDialog",
            )
        )
        copy_btn.clicked.connect(self._copy_as_text)
        row.addWidget(copy_btn)

        close_btn = QPushButton(tr("Close", "LinkInfoDialog"))
        close_btn.setProperty("variant", "accent")
        close_btn.clicked.connect(self.accept)
        row.addWidget(close_btn)
        layout.addLayout(row)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Copy-to-clipboard
    # ------------------------------------------------------------------

    def _copy_as_text(self) -> None:
        lines = []
        info = self.result.get("info") or {}
        lines.append(info.get("title") or self.url)
        lines.append(self.url)
        lines.append("")

        if self._rows:
            # Column headers mirror the table's, minus the friendly
            # "Video+Audio" wording (use V+A / V / A for the text form).
            header = ["ID", "Type", "Resolution", "FPS", "Vcodec", "Acodec", "Bitrate", "Size", "Container"]
            cell_rows = []
            for row in self._rows:
                cell_rows.append(
                    [
                        row["format_id"],
                        {"video_audio": "V+A", "video": "V", "audio": "A"}.get(row["type"], str(row["type"])),
                        row["resolution"],
                        row["fps_label"],
                        row["vcodec"],
                        row["acodec"],
                        row["bitrate_label"],
                        row["size"],
                        row["container"],
                    ]
                )
            widths = [max(len(header[i]), *(len(str(r[i])) for r in cell_rows)) for i in range(len(header))]

            def _fmt(cells):
                return "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(cells))

            lines.append(_fmt(header))
            lines.append(_fmt(["-" * w for w in widths]))
            for cells in cell_rows:
                lines.append(_fmt(cells))

        audio_formats = self.result.get("audio_formats") or []
        if audio_formats:
            lines.append("")
            lines.append("Audio streams:")
            for fmt in audio_formats:
                abr_text = _kbps(fmt.get("abr"))
                lines.append(f"  {fmt.get('format_id', '')}  {fmt.get('acodec', '')}  {abr_text}")

        langs = self.result.get("subtitle_langs") or []
        if langs:
            lines.append("")
            lines.append("Subtitle languages: " + ", ".join(langs))

        QApplication.clipboard().setText("\n".join(lines))
