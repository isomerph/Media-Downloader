"""Panels: options_panel, playlist_page, video_tab, link_info_dialog, simple_panel, command_palette.

Merged from separate modules; each section keeps its original name in the banner."""

import json
import time
import kit as ui_kit
import kit as icons
from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QObject,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from collections import OrderedDict
from kit import ChipGroup, color, ExpressiveDialog, FadeStack, pal, Segmented, Switch, TextField
from pathlib import Path
from typing import Callable, List, Optional, Sequence
from core import media as fc, media as raw_options, media as ps, utils as cs
from core.base import (
    AUDIO_BITRATES,
    AUDIO_FORMAT_OPTIONS,
    AUDIO_FORMATS_WITH_BITRATE,
    CONTAINER_OPTIONS,
    COOKIE_SOURCE_OPTIONS,
    DEFAULT_ARIA2C_CONNECTIONS,
    FILENAME_FORMAT_OPTIONS,
    FILENAME_TEMPLATES,
    FOLDER_STRUCTURE_OPTIONS,
    load_cookie_profiles,
    MAX_ARIA2C_CONNECTIONS,
    MIN_ARIA2C_CONNECTIONS,
    QUALITY_PRESET_MAP,
    QUALITY_PRESETS,
    SPONSORBLOCK_PRESET_MAP,
    SPONSORBLOCK_PRESETS,
    SUBTITLE_DELIVERY_MODES,
    SUBTITLE_FORMAT_OPTIONS,
    THUMBNAIL_FORMAT_OPTIONS,
    tr,
    VERIFY_SCOPE_OPTIONS,
    VIDEO_QUALITY_PRESETS,
)
from core.utils import (
    audio_label,
    available_acodec_labels,
    available_fps_values,
    available_vcodec_labels,
    build_audio_format_map,
    build_technical_format_rows,
    build_video_format_map,
    categorize_error,
    cookie_options_from_profile,
    estimate_video_size,
    find_aria2c,
    format_count,
    format_duration,
    format_language_list,
    format_size,
    format_upload_date,
    parse_language_list,
    pick_quality_for_target,
    translated_error_text,
)


# ============================================================================
# options_panel - Download-options panel: media type, quality, container, subtitles,
# ============================================================================

def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.PlainText)          # titles and addresses from a site must never be read as markup
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


class OptionsPanel(QGroupBox):
    # Emitted whenever every open per-URL tab should re-derive its
    # quality dropdown (media type flip, advanced-formats toggle, or a
    # preset that forces the panel into a different mode).
    quality_options_changed = Signal()

    # Emitted when "Apply to all tabs" is clicked for the preferred
    # quality combo - tabs should re-pick their selection towards
    # preferred_quality() without rebuilding their whole options list.
    apply_preferred_quality_requested = Signal()

    # Emitted when a quality preset is chosen - selector is a yt-dlp
    # format-selector string, or None for "Audio only" (media type flip
    # already covered by quality_options_changed in that case).
    quality_preset_applied = Signal(object)
    retry_policy_changed = Signal(dict)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("Format", "OptionsPanel"), parent)
        self._collapsed_frame: Optional[QWidget] = None
        self._build()
        self._apply_help_tooltips()
        self._on_filename_format_changed()

    def _apply_help_tooltips(self) -> None:
        """Plain-language help for options that had none. Existing
        tooltips are never replaced."""
        help_text = {
            'quality_preset_combo': tr('Ready-made combinations of quality, format and processing. Pick one to fill in the options below.', "OptionsPanel"),
            'preferred_quality_combo': tr("The highest resolution to download. If a video doesn't offer it, the next best is used.", "OptionsPanel"),
            'advanced_formats_check': tr('Also list rarely used formats (AV1, VP9, 60 fps, HDR) in the quality list.', "OptionsPanel"),
            'container_combo': tr('The file type to save as. MP4 plays almost everywhere; MKV holds more stream types.', "OptionsPanel"),
            'download_subs_check': tr('Save subtitle files for the languages you list. Needs the video to have subtitles.', "OptionsPanel"),
            'sub_lang_edit': tr('Language codes separated by commas, for example: en, es, fr.', "OptionsPanel"),
            'sub_format_combo': tr('File type for saved subtitles. SRT works in most players.', "OptionsPanel"),
            'auto_captions_check': tr('Also download automatic (machine-made) captions when no human-written ones exist.', "OptionsPanel"),
            'download_thumb_check': tr("Save the video's cover image next to the file.", "OptionsPanel"),
            'embed_metadata_check': tr("Write the title, uploader and date into the file's tags.", "OptionsPanel"),
            'embed_chapters_check': tr("Store the video's chapter markers inside the file so players can jump between them.", "OptionsPanel"),
            'avoid_overwrite_check': tr('If a file with the same name exists, save the new one as name (1), name (2), and so on.', "OptionsPanel"),
            'embed_thumb_in_file_check': tr('Put the cover image inside the file itself (shows as album art in many players).', "OptionsPanel"),
            'filename_format_combo': tr('How downloaded files are named.', "OptionsPanel"),
            'custom_filename_edit': tr('A yt-dlp output template. %(title)s is the title, %(ext)s the extension, %(uploader)s the channel.', "OptionsPanel"),
            'folder_structure_combo': tr('Whether downloads go straight into the folder or are sorted into subfolders.', "OptionsPanel"),
            'subdirectory_extractor_check': tr("Put each site's downloads in its own folder, such as YouTube or Vimeo.", "OptionsPanel"),
            'subdirectory_playlist_title_check': tr('Save each playlist in a folder named after the playlist.', "OptionsPanel"),
            'auto_verify_check': tr('After each download, check the file decodes cleanly so truncated or corrupt files are caught.', "OptionsPanel"),
            'auto_verify_scope_combo': tr('Which downloads to verify. Video checks take longer than audio checks.', "OptionsPanel"),
            'auto_verify_max_size_spin': tr('Skip verification for files larger than this many megabytes. 0 means no limit.', "OptionsPanel"),
            'cookie_profile_combo': tr('A saved login to use for sites that need an account or age check. Manage them under Settings → Authentication.', "OptionsPanel"),
            'cookie_source_combo': tr("Where to read cookies from: a cookies file, or a browser you're signed in to.", "OptionsPanel"),
            'cookie_file_edit': tr('Path to a cookies.txt file exported from your browser.', "OptionsPanel"),
            'proxy_edit': tr('Route downloads through a proxy, for example http://host:port or socks5://host:port. Leave empty for none. List several, separated by spaces or commas, to use them in turn: each download takes the next one, and one that fails is skipped for five minutes.', "OptionsPanel"),
            'user_agent_edit': tr('The browser identity sent to sites. Leave empty to use the default; change it only if a site blocks downloads.', "OptionsPanel"),
            'force_ip_combo': tr('Force IPv4 or IPv6. Useful when one of them is slow or blocked on your network.', "OptionsPanel"),
            'retry_network_check': tr('Retry automatically after connection problems.', "OptionsPanel"),
            'retry_http_check': tr('Retry automatically after server errors such as 500 or 503.', "OptionsPanel"),
            'retry_timeout_check': tr('Retry automatically when a request times out.', "OptionsPanel"),
            'retry_extraction_check': tr("Retry automatically when the page couldn't be read. Updating yt-dlp often fixes these instead.", "OptionsPanel"),
            'retry_fragments_check': tr('Retry automatically when a piece of a segmented video fails to download.', "OptionsPanel"),
            'retry_postprocessing_check': tr('Retry automatically when merging or converting fails.', "OptionsPanel"),
            'retry_stalled_check': tr('Retry automatically when a download stops making progress.', "OptionsPanel"),
            'retry_delay_spin': tr('Seconds to wait before an automatic retry.', "OptionsPanel"),
            'resume_partial_check': tr('Continue from the partly downloaded file instead of starting over.', "OptionsPanel"),
            'aria2c_enabled_check': tr("Use aria2c to download plain files over several connections at once. Doesn't apply to streaming video.", "OptionsPanel"),
            'download_archive_edit': tr('A text file listing videos already downloaded. Anything in it is skipped next time.', "OptionsPanel"),
            'sponsorblock_check': tr('Cut out sponsor segments that the SponsorBlock community has marked in the video.', "OptionsPanel"),
            'clip_enabled_check': tr('Download only part of the video, between the start and end times below.', "OptionsPanel"),
            'clip_end_edit': tr('End time, such as 90, 1:30 or 01:30:00. Leave empty to go to the end.', "OptionsPanel"),
            'clip_keyframes_check': tr('Cut exactly at the times you set. Slower, because the video is re-encoded around the cut.', "OptionsPanel"),
        }
        for name, text in help_text.items():
            widget = getattr(self, name, None)
            if widget is not None and not widget.toolTip():
                widget.setToolTip(text)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)

        # -- Always-visible basics: media type + quick preset ---------------
        # Kept outside the collapsible grid below so a user who only wants
        # "video, best quality" never has to open Advanced options at all.
        basic_row = QHBoxLayout()
        self.video_radio = QRadioButton(tr("Video", "OptionsPanel"))
        self.audio_radio = QRadioButton(tr("Audio only", "OptionsPanel"))
        self.video_radio.setChecked(True)
        media_group = QButtonGroup(self)
        media_group.addButton(self.video_radio)
        media_group.addButton(self.audio_radio)
        self.video_radio.toggled.connect(self._on_media_type_changed)
        basic_row.addWidget(self.video_radio)
        basic_row.addWidget(self.audio_radio)
        basic_row.addSpacing(16)
        self.quick_preset_label = QLabel(tr("Quick preset:", "OptionsPanel"))
        basic_row.addWidget(self.quick_preset_label)
        self.quality_preset_combo = QComboBox()
        self.quality_preset_combo.addItem("")  # no preset selected
        self.quality_preset_combo.addItems(QUALITY_PRESETS)
        self.quality_preset_combo.currentTextChanged.connect(self._on_quality_preset_selected)
        basic_row.addWidget(self.quality_preset_combo, 1)
        self.file_only_note = QLabel(tr(
            "These links are plain files, so they are saved exactly as they are. "
            "Video, audio, subtitle and metadata options don't apply.", "OptionsPanel"))
        self.file_only_note.setWordWrap(True)
        self.file_only_note.setVisible(False)
        basic_row.addWidget(self.file_only_note, 1)
        outer.addLayout(basic_row)

        grid_host = QTabWidget()
        self._collapsed_frame = grid_host
        outer.addWidget(grid_host)

        grid = None
        row = 0
        self._media_only_pages = []     # tabs that mean nothing for a plain file (zip, iso...)

        def add_category(name: str, media_only: bool = False) -> None:
            nonlocal grid, row
            page = QWidget()
            if media_only:
                self._media_only_pages.append(page)
            grid = QGridLayout(page)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(6)
            grid_host.addTab(page, name)
            row = 0

        add_category(tr("Format", "OptionsPanel"), media_only=True)

        # -- Preferred quality + advanced formats -------------------------
        self.preferred_quality_label = QLabel(tr("Preferred quality:", "OptionsPanel"))
        grid.addWidget(self.preferred_quality_label, row, 0)
        self.preferred_quality_combo = QComboBox()
        self.preferred_quality_combo.addItems(VIDEO_QUALITY_PRESETS)
        grid.addWidget(self.preferred_quality_combo, row, 1)

        self.apply_preferred_quality_btn = QPushButton(tr("Apply to all tabs", "OptionsPanel"))
        self.apply_preferred_quality_btn.clicked.connect(self.apply_preferred_quality_requested.emit)
        grid.addWidget(self.apply_preferred_quality_btn, row, 2)

        self.advanced_formats_check = QCheckBox(tr("Show advanced formats", "OptionsPanel"))
        self.advanced_formats_check.toggled.connect(self._on_advanced_formats_toggled)
        grid.addWidget(self.advanced_formats_check, row, 3)
        row += 1

        # -- Container / audio format + mp3 quality ------------------------
        self.container_label = QLabel(tr("Container:", "OptionsPanel"))
        grid.addWidget(self.container_label, row, 0)
        self.container_combo = QComboBox()
        self.container_combo.addItems(CONTAINER_OPTIONS)
        self.container_combo.setAccessibleName(tr("Video container", "OptionsPanel"))
        grid.addWidget(self.container_combo, row, 1)

        # Item 1: best quality under a target size. 0 = no cap.
        self.max_size_label = QLabel(tr("Max size (MB):", "OptionsPanel"))
        grid.addWidget(self.max_size_label, row, 2)
        self.max_size_spin = QSpinBox()
        self.max_size_spin.setRange(0, 1_000_000)
        self.max_size_spin.setSpecialValueText(tr("No limit", "OptionsPanel"))
        self.max_size_spin.setAccessibleName(tr("Maximum download size in megabytes", "OptionsPanel"))
        self.max_size_spin.setToolTip(tr(
            "Try to download the best format that fits under this size. "
            "Falls back to a lower resolution when the best one is over "
            "the limit; warns you when the cap can't be enforced.",
            "OptionsPanel",
        ))
        grid.addWidget(self.max_size_spin, row, 3)
        row += 1

        video_format_grid = grid
        video_format_row = row

        add_category(tr("Audio", "OptionsPanel"), media_only=True)
        self.audio_format_label = QLabel(tr("Save as:", "OptionsPanel"))
        self.audio_format_combo = QComboBox()
        # Display text is translated; the stored/compared value is the
        # itemData (the plain constants in AUDIO_FORMAT_OPTIONS).
        for fmt in AUDIO_FORMAT_OPTIONS:
            self.audio_format_combo.addItem(
                tr("Auto (keep original)", "OptionsPanel") if fmt == "Auto" else fmt, fmt,
            )
        self.audio_format_combo.setToolTip(tr(
            "Auto keeps the audio exactly as downloaded (no conversion, no quality loss). "
            "Other formats convert it with FFmpeg.", "OptionsPanel",
        ))
        self._select_data(self.audio_format_combo, "MP3")
        self.audio_format_combo.currentIndexChanged.connect(self._on_audio_format_changed)
        grid.addWidget(self.audio_format_label, row, 0)
        grid.addWidget(self.audio_format_combo, row, 1)

        # (Attribute names still say "mp3" - the persisted setting key is
        # "mp3_quality" and renaming it would need a settings migration for
        # no visible benefit. It now applies to every lossy audio format.)
        self.mp3_quality_label = QLabel(tr("Audio quality:", "OptionsPanel"))
        self.mp3_quality_combo = QComboBox()
        for bitrate in AUDIO_BITRATES:
            self.mp3_quality_combo.addItem(
                tr("Auto (keep source quality)", "OptionsPanel") if bitrate == "Auto" else bitrate, bitrate,
            )
        self.mp3_quality_combo.setToolTip(tr(
            "Bitrate for lossy formats. If the source is already in the chosen format "
            "it's copied as-is instead of being re-encoded.", "OptionsPanel",
        ))
        self._select_data(self.mp3_quality_combo, "192 kbps")
        grid.addWidget(self.mp3_quality_label, row, 2)
        grid.addWidget(self.mp3_quality_combo, row, 3)
        row += 1

        grid = video_format_grid
        row = video_format_row
        self.force_mkv_merge_check = QCheckBox(
            tr("Always merge separate video+audio streams into MKV (no re-encoding)", "OptionsPanel")
        )
        self.force_mkv_merge_check.setToolTip(
            tr(
                "Only matters when Container is 'Auto'. Unlike setting Container to MKV, "
                "this doesn't remux single-stream files - it just picks MKV as the "
                "container when a video and audio stream need to be merged.",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.force_mkv_merge_check, row, 0, 1, 4)
        row += 1

        # -- Subtitles ------------------------------------------------------
        add_category(tr("Subtitles", "OptionsPanel"), media_only=True)
        self.download_subs_check = QCheckBox(tr("Download subtitles, languages:", "OptionsPanel"))
        self.download_subs_check.toggled.connect(self._on_subs_toggled)
        grid.addWidget(self.download_subs_check, row, 0)

        # Comma-separated language codes ("en,es,ur"), editable by hand
        # for power users (yt-dlp patterns like "en.*" work too), with a
        # checklist dialog for everyone else.
        lang_row = QHBoxLayout()
        lang_row.setContentsMargins(0, 0, 0, 0)
        self.sub_lang_edit = QLineEdit("en")
        self.sub_lang_edit.setPlaceholderText(tr("e.g. en,es,ur", "OptionsPanel"))
        self.sub_lang_edit.setAccessibleName(tr("Subtitle languages", "OptionsPanel"))
        self.sub_lang_edit.setEnabled(False)
        lang_row.addWidget(self.sub_lang_edit, 1)
        self.sub_lang_pick_btn = QPushButton(tr("Choose...", "OptionsPanel"))
        self.sub_lang_pick_btn.setEnabled(False)
        self.sub_lang_pick_btn.clicked.connect(self._choose_sub_languages)
        lang_row.addWidget(self.sub_lang_pick_btn)
        lang_widget = QWidget()
        lang_widget.setLayout(lang_row)
        grid.addWidget(lang_widget, row, 1)

        grid.addWidget(QLabel(tr("Subtitle format:", "OptionsPanel")), row, 2)
        self.sub_format_combo = QComboBox()
        self.sub_format_combo.addItems(SUBTITLE_FORMAT_OPTIONS)
        self.sub_format_combo.setEnabled(False)
        grid.addWidget(self.sub_format_combo, row, 3)
        row += 1

        self.auto_captions_check = QCheckBox(tr("Include auto-generated captions", "OptionsPanel"))
        self.auto_captions_check.setChecked(True)
        self.auto_captions_check.setEnabled(False)
        grid.addWidget(self.auto_captions_check, row, 0, 1, 2)

        # Item 20: three-way delivery mode replaces the old "Embed
        # subtitles" checkbox. Sidecar saves the .srt/.vtt next to the
        # video; embed attaches a soft track (MKV/MP4 only); burn-in
        # re-encodes the video with subtitles permanently visible.
        grid.addWidget(QLabel(tr("Delivery:", "OptionsPanel")), row, 2)
        self.subtitle_delivery_combo = QComboBox()
        self.subtitle_delivery_combo.addItem(
            tr("Save as sidecar file", "OptionsPanel"), "sidecar",
        )
        self.subtitle_delivery_combo.addItem(
            tr("Embed as soft track", "OptionsPanel"), "embed",
        )
        self.subtitle_delivery_combo.addItem(
            tr("Burn into video (re-encodes)", "OptionsPanel"), "burn_in",
        )
        self.subtitle_delivery_combo.setToolTip(tr(
            "Sidecar: save the subtitle as a separate file next to "
            "the video.\n"
            "Embed: attach the subtitle as a soft track inside the "
            "container (MKV/MP4 only; ignored for audio).\n"
            "Burn-in: re-encode the video with the subtitle permanently "
            "visible. Slower and lossy; works with one language only.",
            "OptionsPanel",
        ))
        self.subtitle_delivery_combo.setEnabled(False)
        grid.addWidget(self.subtitle_delivery_combo, row, 3)
        row += 1

        # -- Thumbnail / metadata / chapters ---------------------------------
        add_category(tr("Metadata", "OptionsPanel"), media_only=True)
        self.download_thumb_check = QCheckBox(tr("Download thumbnail image", "OptionsPanel"))
        grid.addWidget(self.download_thumb_check, row, 0, 1, 2)

        self.embed_metadata_check = QCheckBox(tr("Embed metadata (title/uploader/etc.)", "OptionsPanel"))
        grid.addWidget(self.embed_metadata_check, row, 2)

        self.embed_chapters_check = QCheckBox(tr("Embed chapters", "OptionsPanel"))
        grid.addWidget(self.embed_chapters_check, row, 3)
        row += 1

        self.avoid_overwrite_check = QCheckBox(tr("Don't overwrite existing files (auto-number instead)", "OptionsPanel"))
        self.avoid_overwrite_check.setChecked(True)
        grid.addWidget(self.avoid_overwrite_check, row, 0, 1, 2)

        self.embed_thumb_in_file_check = QCheckBox(tr("Embed thumbnail into file (not just save alongside)", "OptionsPanel"))
        grid.addWidget(self.embed_thumb_in_file_check, row, 2, 1, 2)
        row += 1

        # Item 19: thumbnail output format.
        grid.addWidget(QLabel(tr("Thumbnail format:", "OptionsPanel")), row, 0)
        self.thumbnail_format_combo = QComboBox()
        for _fmt in THUMBNAIL_FORMAT_OPTIONS:
            _label = (
                tr("Original (keep source)", "OptionsPanel")
                if _fmt == "Original" else _fmt
            )
            self.thumbnail_format_combo.addItem(_label, _fmt)
        self.thumbnail_format_combo.setToolTip(tr(
            "Format to save the downloaded thumbnail in. 'Original' keeps "
            "the source format (often .webp). JPG is required by many "
            "players and by embedded cover art for MP3/M4A. When audio "
            "thumbs are embedded, yt-dlp converts as needed regardless.",
            "OptionsPanel",
        ))
        grid.addWidget(self.thumbnail_format_combo, row, 1)
        row += 1

        # Item 22: sidecar files.
        self.save_infojson_check = QCheckBox(tr("Save info.json (metadata sidecar)", "OptionsPanel"))
        self.save_infojson_check.setToolTip(tr(
            "Save the full extractor output (title, description, formats, "
            "subtitles, chapters) as a .info.json file alongside the "
            "download.",
            "OptionsPanel",
        ))
        grid.addWidget(self.save_infojson_check, row, 0, 1, 2)

        self.save_description_check = QCheckBox(tr("Save description as .description file", "OptionsPanel"))
        self.save_description_check.setToolTip(tr(
            "Save just the video description text as a .description file.",
            "OptionsPanel",
        ))
        grid.addWidget(self.save_description_check, row, 2, 1, 2)
        row += 1

        # Item 21: comments.
        self.save_comments_check = QCheckBox(tr("Download comments (into info.json)", "OptionsPanel"))
        self.save_comments_check.setToolTip(tr(
            "Extract comments and include them in the .info.json sidecar. "
            "Automatically enables 'Save info.json'. Only works on sites "
            "that expose comments (YouTube, Reddit, etc.). Can be slow on "
            "videos with thousands of comments.",
            "OptionsPanel",
        ))
        grid.addWidget(self.save_comments_check, row, 0, 1, 4)
        row += 1

        # -- Filename template ------------------------------------------------
        add_category(tr("Files", "OptionsPanel"))
        grid.addWidget(QLabel(tr("Filename format:", "OptionsPanel")), row, 0)
        self.filename_format_combo = QComboBox()
        self.filename_format_combo.addItems(FILENAME_FORMAT_OPTIONS)
        self.filename_format_combo.currentTextChanged.connect(self._on_filename_format_changed)
        grid.addWidget(self.filename_format_combo, row, 1)

        self.custom_filename_edit = QLineEdit("%(title)s.%(ext)s")
        self.custom_filename_edit.setEnabled(False)
        grid.addWidget(self.custom_filename_edit, row, 2, 1, 2)
        row += 1

        # Live preview of the template on sample metadata, plus a menu that
        # inserts fields so nobody has to remember the %(...)s syntax.
        self.filename_insert_btn = QToolButton()
        self.filename_insert_btn.setText(tr("Insert field", "OptionsPanel"))
        self.filename_insert_btn.setPopupMode(QToolButton.InstantPopup)
        self.filename_insert_btn.setToolTip(tr(
            "Add a field such as the title or upload date to a custom template.", "OptionsPanel"))
        insert_menu = QMenu(self.filename_insert_btn)
        from core.utils import TOKENS, token_text
        for field, description in TOKENS:
            insert_menu.addAction(
                tr(description, "OptionsPanel"),
                lambda f=field: self._insert_filename_field(token_text(f)),
            )
        self.filename_insert_btn.setMenu(insert_menu)
        grid.addWidget(self.filename_insert_btn, row, 0)
        self.filename_preview_label = QLabel("")
        self.filename_preview_label.setWordWrap(True)
        self.filename_preview_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        grid.addWidget(self.filename_preview_label, row, 1, 1, 3)
        self.custom_filename_edit.textChanged.connect(self._update_filename_preview)
        row += 1

        # -- Auto-organize -------------------------------------------------
        grid.addWidget(QLabel(tr("Organize downloads:", "OptionsPanel")), row, 0)
        self.folder_structure_combo = QComboBox()
        self.folder_structure_combo.addItems(FOLDER_STRUCTURE_OPTIONS)
        grid.addWidget(self.folder_structure_combo, row, 1, 1, 2)
        row += 1

        self.subdirectory_extractor_check = QCheckBox(tr("Group into a per-site subfolder (e.g. YouTube/...)", "OptionsPanel"))
        grid.addWidget(self.subdirectory_extractor_check, row, 0, 1, 4)
        row += 1

        self.subdirectory_playlist_title_check = QCheckBox(tr("Give each playlist its own subfolder", "OptionsPanel"))
        self.subdirectory_playlist_title_check.setChecked(True)
        grid.addWidget(self.subdirectory_playlist_title_check, row, 0, 1, 4)
        row += 1

        grid.addWidget(_muted(tr(
            "(These two combine, e.g. YouTube/My Playlist/... when both are on. "
            "Standalone, non-playlist videos only use the per-site option above.)",
            "OptionsPanel",
        )), row, 0, 1, 4)
        row += 1

        # -- Automatic verification rules -----------------------------------
        self.auto_verify_check = QCheckBox(tr("Verify downloads automatically after they finish", "OptionsPanel"))
        self.auto_verify_check.setChecked(True)
        self.auto_verify_check.toggled.connect(self._on_auto_verify_toggled)
        grid.addWidget(self.auto_verify_check, row, 0, 1, 4)
        row += 1

        grid.addWidget(QLabel(tr("Verify:", "OptionsPanel")), row, 0)
        self.auto_verify_scope_combo = QComboBox()
        for scope in VERIFY_SCOPE_OPTIONS:
            self.auto_verify_scope_combo.addItem(tr(scope, "OptionsPanel"), scope)
        grid.addWidget(self.auto_verify_scope_combo, row, 1)
        grid.addWidget(QLabel(tr("Skip files larger than (MB):", "OptionsPanel")), row, 2)
        self.auto_verify_max_size_spin = QSpinBox()
        self.auto_verify_max_size_spin.setRange(0, 1_000_000)
        self.auto_verify_max_size_spin.setSpecialValueText(tr("No limit", "OptionsPanel"))
        grid.addWidget(self.auto_verify_max_size_spin, row, 3)
        row += 1

        grid.addWidget(_muted(tr(
            "Verification decodes the finished file with FFmpeg and records its SHA-256. "
            "Files skipped by these rules can still be verified later from History.",
            "OptionsPanel",
        )), row, 0, 1, 4)
        row += 1

        # -- Cookies ---------------------------------------------------------
        add_category(tr("Authentication", "OptionsPanel"))
        grid.addWidget(QLabel(tr("Saved cookie profile:", "OptionsPanel")), row, 0)
        self.cookie_profile_combo = QComboBox()
        grid.addWidget(self.cookie_profile_combo, row, 1)
        self.cookie_profiles_manage_btn = QPushButton(tr("Manage...", "OptionsPanel"))
        self.cookie_profiles_manage_btn.clicked.connect(self._open_cookie_profiles_dialog)
        grid.addWidget(self.cookie_profiles_manage_btn, row, 2)
        from dialogs import webengine_available
        if webengine_available():
            self.login_browser_btn = QPushButton(tr("Log in & save cookies...", "OptionsPanel"))
            self.login_browser_btn.setToolTip(
                tr(
                    "Log into a site inside the app (instead of exporting cookies "
                    "from an external browser) and save the session as a profile.",
                    "OptionsPanel",
                )
            )
            self.login_browser_btn.clicked.connect(self._open_login_browser)
            grid.addWidget(self.login_browser_btn, row, 3)
        else:
            grid.addWidget(_muted(tr("Saved profiles override the quick pick below.", "OptionsPanel")), row, 3)
        row += 1
        self._refresh_cookie_profile_combo()

        grid.addWidget(QLabel(tr("Site logins:", "OptionsPanel")), row, 0)
        self.site_logins_btn = QPushButton(tr("Manage site logins...", "OptionsPanel"))
        self.site_logins_btn.setToolTip(tr(
            "Usernames and passwords for sites that ask for one. Plain-file downloads use HTTP Basic sign-in; "
            "a login is sent only to the site it is saved for.", "OptionsPanel"))
        self.site_logins_btn.clicked.connect(self._open_site_logins)
        grid.addWidget(self.site_logins_btn, row, 1)
        row += 1

        grid.addWidget(QLabel(tr("Quick pick (for login-required content):", "OptionsPanel")), row, 0)
        self.cookie_source_combo = QComboBox()
        self.cookie_source_combo.addItems(COOKIE_SOURCE_OPTIONS)
        self.cookie_source_combo.currentTextChanged.connect(self._on_cookie_source_changed)
        grid.addWidget(self.cookie_source_combo, row, 1)

        self.cookie_file_edit = QLineEdit()
        self.cookie_file_edit.setEnabled(False)
        grid.addWidget(self.cookie_file_edit, row, 2)

        self.cookie_file_browse_btn = QPushButton(tr("Browse...", "OptionsPanel"))
        self.cookie_file_browse_btn.setEnabled(False)
        self.cookie_file_browse_btn.clicked.connect(self._browse_cookie_file)
        grid.addWidget(self.cookie_file_browse_btn, row, 3)
        row += 1

        # -- Proxy / user-agent / retries -------------------------------------
        add_category(tr("Network", "OptionsPanel"))
        grid.addWidget(QLabel(tr("Proxy (optional):", "OptionsPanel")), row, 0)
        self.proxy_edit = QLineEdit()
        grid.addWidget(self.proxy_edit, row, 1, 1, 2)
        grid.addWidget(_muted(tr("http://host:port or socks5://host:port", "OptionsPanel")), row, 3)
        row += 1

        grid.addWidget(QLabel(tr("User-Agent (optional):", "OptionsPanel")), row, 0)
        self.user_agent_edit = QLineEdit()
        grid.addWidget(self.user_agent_edit, row, 1, 1, 3)
        row += 1

        # Item 9: Referer header - many sites reject requests without a
        # plausible referer, and some content is only served when the
        # referer matches the embedding page.
        grid.addWidget(QLabel(tr("Referer (optional):", "OptionsPanel")), row, 0)
        self.referer_edit = QLineEdit()
        self.referer_edit.setPlaceholderText(
            tr("e.g. https://example.test/", "OptionsPanel"),
        )
        self.referer_edit.setToolTip(tr(
            "Sent as the HTTP Referer header. Some sites require it to "
            "serve media or bypass a hotlink block.",
            "OptionsPanel",
        ))
        grid.addWidget(self.referer_edit, row, 1, 1, 3)
        row += 1

        # Custom headers - multi-line, one "Header: value" per line.
        grid.addWidget(QLabel(tr("Custom headers (optional):", "OptionsPanel")), row, 0)
        self.custom_headers_edit = QPlainTextEdit()
        self.custom_headers_edit.setPlaceholderText(
            tr("One header per line:\n"
               "Accept-Language: en-US,en;q=0.9",
               "OptionsPanel"),
        )
        self.custom_headers_edit.setFixedHeight(56)
        self.custom_headers_edit.setToolTip(tr(
            "Extra HTTP headers to send with every request. "
            "One 'Name: value' pair per line.",
            "OptionsPanel",
        ))
        grid.addWidget(self.custom_headers_edit, row, 1, 1, 3)
        row += 1

        # IP force + source address.
        grid.addWidget(QLabel(tr("Force address family:", "OptionsPanel")), row, 0)
        self.force_ip_combo = QComboBox()
        self.force_ip_combo.addItem(tr("Auto", "OptionsPanel"), "auto")
        self.force_ip_combo.addItem(tr("IPv4 only", "OptionsPanel"), "ipv4")
        self.force_ip_combo.addItem(tr("IPv6 only", "OptionsPanel"), "ipv6")
        grid.addWidget(self.force_ip_combo, row, 1)
        grid.addWidget(QLabel(tr("Source address:", "OptionsPanel")), row, 2)
        self.source_address_edit = QLineEdit()
        self.source_address_edit.setPlaceholderText(
            tr("IP or interface", "OptionsPanel"),
        )
        self.source_address_edit.setToolTip(tr(
            "Optional local IP address or network interface name to bind "
            "the download socket to. Useful for VPN split-tunneling.",
            "OptionsPanel",
        ))
        grid.addWidget(self.source_address_edit, row, 3)
        row += 1

        # Item 9: proxy test button.
        self.proxy_test_btn = QPushButton(tr("Test proxy", "OptionsPanel"))
        self.proxy_test_btn.clicked.connect(self._test_proxy_connection)
        self.proxy_test_btn.setToolTip(tr(
            "Make a small test request through the configured proxy.",
            "OptionsPanel",
        ))
        grid.addWidget(self.proxy_test_btn, row, 0, 1, 2)
        row += 1

        grid.addWidget(QLabel(tr("Max retries per item:", "OptionsPanel")), row, 0)
        self.max_retries_spin = QSpinBox()
        self.max_retries_spin.setRange(0, 10)
        self.max_retries_spin.setValue(3)
        self.max_retries_spin.setToolTip(
            tr(
                "How many times transient errors (rate limits, network blips) are "
                "retried automatically, with increasing wait times.",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.max_retries_spin, row, 1)
        grid.addWidget(_muted(tr("0 = no retries", "OptionsPanel")), row, 2, 1, 2)
        row += 1

        # Item 8: stall timeout.
        grid.addWidget(QLabel(tr("Stall timeout:", "OptionsPanel")), row, 0)
        self.stall_timeout_spin = QSpinBox()
        self.stall_timeout_spin.setRange(30, 600)
        self.stall_timeout_spin.setValue(90)
        self.stall_timeout_spin.setSuffix(tr(" s", "OptionsPanel"))
        self.stall_timeout_spin.setToolTip(
            tr(
                "Cancel and retry a download that hasn't moved any bytes "
                "for this long. Separate from the yt-dlp socket timeout, "
                "which only fires on a stalled TCP read (a stalled segment "
                "server can leave a TCP socket open but silent indefinitely).",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.stall_timeout_spin, row, 1)
        grid.addWidget(_muted(tr("30-600 s", "OptionsPanel")), row, 2, 1, 2)
        row += 1

        self.retry_network_check = QCheckBox(tr("Network", "OptionsPanel"))
        self.retry_http_check = QCheckBox(tr("HTTP", "OptionsPanel"))
        self.retry_timeout_check = QCheckBox(tr("Timeouts", "OptionsPanel"))
        self.retry_extraction_check = QCheckBox(tr("Extraction", "OptionsPanel"))
        self.retry_fragments_check = QCheckBox(tr("Fragments", "OptionsPanel"))
        self.retry_postprocessing_check = QCheckBox(tr("Post-processing", "OptionsPanel"))
        # Item 8: separate stall retry toggle.
        self.retry_stalled_check = QCheckBox(tr("Stalled downloads", "OptionsPanel"))
        for checkbox in (
            self.retry_network_check, self.retry_http_check, self.retry_timeout_check,
            self.retry_extraction_check, self.retry_fragments_check,
            self.retry_stalled_check,
        ):
            checkbox.setChecked(True)
        self.retry_postprocessing_check.setChecked(False)
        for column, checkbox in enumerate((
            self.retry_network_check, self.retry_http_check, self.retry_timeout_check,
        )):
            grid.addWidget(checkbox, row, column)
        row += 1
        for column, checkbox in enumerate((
            self.retry_extraction_check, self.retry_fragments_check, self.retry_postprocessing_check,
        )):
            grid.addWidget(checkbox, row, column)
        row += 1
        grid.addWidget(self.retry_stalled_check, row, 0, 1, 4)
        row += 1

        grid.addWidget(QLabel(tr("Fixed retry delay:", "OptionsPanel")), row, 0)
        self.retry_delay_spin = QSpinBox()
        self.retry_delay_spin.setRange(1, 3600)
        self.retry_delay_spin.setValue(5)
        self.retry_delay_spin.setSuffix(tr(" s", "OptionsPanel"))
        grid.addWidget(self.retry_delay_spin, row, 1)
        grid.addWidget(QLabel(tr("Retry delay schedule:", "OptionsPanel")), row, 2)
        self.retry_schedule_edit = QLineEdit()
        self.retry_schedule_edit.setPlaceholderText(tr("e.g. 2, 5, 15 seconds", "OptionsPanel"))
        self.retry_schedule_edit.setToolTip(tr(
            "Optional comma-separated delay in seconds for each retry. Leave blank to use the fixed delay.",
            "OptionsPanel",
        ))
        grid.addWidget(self.retry_schedule_edit, row, 3)
        row += 1
        self.resume_partial_check = QCheckBox(tr("Resume partial downloads when retrying", "OptionsPanel"))
        self.resume_partial_check.setChecked(True)
        grid.addWidget(self.resume_partial_check, row, 0, 1, 4)
        row += 1

        # PART 2: per-site request pacing. Two knobs matching yt-dlp's
        # sleep_interval / max_sleep_interval. Leave at 0 to disable.
        grid.addWidget(QLabel(tr("Minimum delay between requests:", "OptionsPanel")), row, 0)
        self.min_request_interval_spin = QSpinBox()
        self.min_request_interval_spin.setRange(0, 60_000)
        self.min_request_interval_spin.setSingleStep(500)
        self.min_request_interval_spin.setSuffix(tr(" ms", "OptionsPanel"))
        self.min_request_interval_spin.setSpecialValueText(tr("No delay", "OptionsPanel"))
        self.min_request_interval_spin.setToolTip(tr(
            "Wait at least this long between individual HTTP requests "
            "to the same host. Useful on sites that rate-limit aggressive "
            "clients. Applied via yt-dlp's sleep_interval option; only "
            "affects the *next* download that starts.",
            "OptionsPanel",
        ))
        grid.addWidget(self.min_request_interval_spin, row, 1)
        grid.addWidget(QLabel(tr("Maximum delay:", "OptionsPanel")), row, 2)
        self.max_request_interval_spin = QSpinBox()
        self.max_request_interval_spin.setRange(0, 60_000)
        self.max_request_interval_spin.setSingleStep(500)
        self.max_request_interval_spin.setSuffix(tr(" ms", "OptionsPanel"))
        self.max_request_interval_spin.setSpecialValueText(tr("Same as minimum", "OptionsPanel"))
        self.max_request_interval_spin.setToolTip(tr(
            "Upper bound for the randomised delay. If 0, the minimum "
            "delay is used every time (no jitter).",
            "OptionsPanel",
        ))
        grid.addWidget(self.max_request_interval_spin, row, 3)
        row += 1

        retry_controls = (
            self.max_retries_spin, self.retry_network_check, self.retry_http_check,
            self.retry_timeout_check, self.retry_extraction_check, self.retry_fragments_check,
            self.retry_postprocessing_check, self.retry_stalled_check,
            self.retry_delay_spin, self.retry_schedule_edit,
            self.resume_partial_check,
        )
        for control in retry_controls:
            signal = control.valueChanged if isinstance(control, QSpinBox) else (
                control.textChanged if isinstance(control, QLineEdit) else control.toggled
            )
            signal.connect(lambda *_args: None if getattr(self, "_loading_settings", False)
                           else self.retry_policy_changed.emit(self.retry_policy()))

        # -- aria2c external downloader ---------------------------------
        add_category(tr("Extras", "OptionsPanel"))
        # -- Virus scan of finished downloads (works for every kind of file) -------------------
        from core.scanner import find_scanner
        grid.addWidget(QLabel(tr("Virus scan after download:", "OptionsPanel")), row, 0)
        self.virus_scan_combo = QComboBox()
        for mode, label in (("Risky files", "Programs, archives, disc images and documents"),
                            ("All files", "Every file"), ("Off", "Off")):
            self.virus_scan_combo.addItem(tr(label, "OptionsPanel"), mode)
        self.virus_scan_combo.setAccessibleName(tr("Virus scan after download", "OptionsPanel"))
        scanner = find_scanner()
        self.virus_scan_combo.setToolTip(
            tr("Scans each finished file with {scanner} (nothing is uploaded). A flagged file is marked failed and "
               "is not opened by after-download rules.", "OptionsPanel").format(scanner=scanner.label) if scanner else
            tr("No virus scanner was found. Windows has Microsoft Defender built in; on other systems install ClamAV.",
               "OptionsPanel"))
        grid.addWidget(self.virus_scan_combo, row, 1, 1, 2)
        row += 1
        self.virus_scan_delete_check = QCheckBox(tr("Delete a file the scan flags", "OptionsPanel"))
        grid.addWidget(self.virus_scan_delete_check, row, 0, 1, 3)
        row += 1
        grid.addWidget(QLabel(tr("Keep this much disk free (MB)", "OptionsPanel")), row, 0)
        self.min_free_space_spin = QSpinBox()
        self.min_free_space_spin.setRange(0, 10_000_000)
        self.min_free_space_spin.setSingleStep(100)
        self.min_free_space_spin.setSpecialValueText(tr("Off", "OptionsPanel"))
        self.min_free_space_spin.setAccessibleName(tr("Disk space to keep free in MB", "OptionsPanel"))
        self.min_free_space_spin.setToolTip(tr("Downloads and torrents are held or refused when they would leave less than this free. 0 turns the check off.", "OptionsPanel"))
        grid.addWidget(self.min_free_space_spin, row, 1, 1, 2)
        row += 1
        grid.addWidget(QLabel(tr("When a link is already known", "OptionsPanel")), row, 0)
        self.duplicate_action_combo = QComboBox()
        for label, value in (("Skip it and tell me", "Ask"), ("Skip it silently", "Skip"), ("Download it again", "Allow")):
            self.duplicate_action_combo.addItem(tr(label, "OptionsPanel"), value)
        self.duplicate_action_combo.setAccessibleName(tr("What to do with a link already in the queue or history", "OptionsPanel"))
        grid.addWidget(self.duplicate_action_combo, row, 1, 1, 2)
        row += 1
        self.aria2c_enabled_check = QCheckBox(tr("Use aria2c for faster downloads (direct files only)", "OptionsPanel"))
        self._aria2c_available = find_aria2c() is not None
        self.aria2c_enabled_check.setEnabled(self._aria2c_available)
        self.aria2c_enabled_check.toggled.connect(self._on_aria2c_toggled)
        grid.addWidget(self.aria2c_enabled_check, row, 0, 1, 2)

        self.aria2c_connections_spin = QSpinBox()
        self.aria2c_connections_spin.setRange(MIN_ARIA2C_CONNECTIONS, MAX_ARIA2C_CONNECTIONS)
        self.aria2c_connections_spin.setValue(DEFAULT_ARIA2C_CONNECTIONS)
        self.aria2c_connections_spin.setEnabled(False)
        self.aria2c_connections_spin.setToolTip(
            tr(
                "Number of parallel connections aria2c opens per file. Higher isn't "
                "always faster - it depends on the server and your connection.",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.aria2c_connections_spin, row, 2)
        grid.addWidget(_muted(tr("connections", "OptionsPanel")), row, 3)
        row += 1

        aria2c_hint = _muted(
            tr(
                "Only applies to plain/progressive downloads - fragmented streams "
                "(most YouTube videos) already download in parallel without it.",
                "OptionsPanel",
            )
            if self._aria2c_available else
            tr("aria2c not found (bundled or on PATH) - install it to enable this.", "OptionsPanel")
        )
        grid.addWidget(aria2c_hint, row, 0, 1, 4)
        row += 1

        # Item 10: fragmented-stream parallelism. Separate from the
        # aria2c connections above because they govern different
        # things: aria2c opens parallel ranged HTTP connections to a
        # single file; this controls how many DASH/HLS fragments
        # yt-dlp fetches in parallel.
        grid.addWidget(QLabel(tr("Parallel fragments:", "OptionsPanel")), row, 0)
        self.fragment_downloads_spin = QSpinBox()
        self.fragment_downloads_spin.setRange(1, 16)
        self.fragment_downloads_spin.setValue(4)
        self.fragment_downloads_spin.setToolTip(tr(
            "How many DASH/HLS segments yt-dlp downloads in parallel. "
            "Higher is usually faster on multi-segment streams, but "
            "increases server load and memory. Ignored by aria2c, "
            "which uses its own connections setting (above).",
            "OptionsPanel",
        ))
        grid.addWidget(self.fragment_downloads_spin, row, 1)
        grid.addWidget(_muted(tr(
            "yt-dlp native downloader (aria2c uses the setting above)",
            "OptionsPanel",
        )), row, 2, 1, 2)
        row += 1

        # Item 3: yt-dlp download archive - skip videos already recorded
        # as downloaded. Complements the existing per-item history check,
        # and unlike the history check it survives being moved to another
        # machine (the file is portable).
        self.download_archive_check = QCheckBox(tr(
            "Remember downloaded videos (skip on re-download)", "OptionsPanel",
        ))
        self.download_archive_check.setToolTip(tr(
            "Records each downloaded video ID to an archive file. A "
            "playlist re-run skips already-recorded videos without "
            "re-checking the history file. The path can be set per "
            "download profile.",
            "OptionsPanel",
        ))
        self.download_archive_check.toggled.connect(self._on_archive_toggled)
        grid.addWidget(self.download_archive_check, row, 0, 1, 2)
        row += 1

        self.download_archive_edit = QLineEdit()
        self.download_archive_edit.setPlaceholderText(tr(
            "Archive file path", "OptionsPanel",
        ))
        # Default to the shared archive path from constants; users who
        # want per-profile isolation can change this and save the
        # profile.
        from core.base import DEFAULT_DOWNLOAD_ARCHIVE_PATH as _archive_default
        self.download_archive_edit.setText(str(_archive_default))
        self.download_archive_edit.setEnabled(False)
        grid.addWidget(self.download_archive_edit, row, 0, 1, 3)

        self.download_archive_browse_btn = QPushButton(tr("...", "OptionsPanel"))
        self.download_archive_browse_btn.setFixedWidth(32)
        self.download_archive_browse_btn.setEnabled(False)
        self.download_archive_browse_btn.clicked.connect(self._browse_download_archive)
        grid.addWidget(self.download_archive_browse_btn, row, 3)
        row += 1

        self.sponsorblock_check = QCheckBox(tr("Skip sponsor segments (SponsorBlock)", "OptionsPanel"))
        self.sponsorblock_check.toggled.connect(self._on_sponsorblock_toggled)
        grid.addWidget(self.sponsorblock_check, row, 0, 1, 2)

        self.sponsorblock_combo = QComboBox()
        self.sponsorblock_combo.addItems(SPONSORBLOCK_PRESETS)
        self.sponsorblock_combo.setEnabled(False)
        self.sponsorblock_combo.setToolTip(
            tr(
                "Which SponsorBlock categories to skip: sponsor segments, intros, "
                "self-promotion and more.",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.sponsorblock_combo, row, 2, 1, 2)
        row += 1

        # -- Clip / trim -------------------------------------------------------
        add_category(tr("Processing", "OptionsPanel"), media_only=True)
        self.clip_enabled_check = QCheckBox(tr("Clip a time range only", "OptionsPanel"))
        self.clip_enabled_check.toggled.connect(self._on_clip_toggled)
        grid.addWidget(self.clip_enabled_check, row, 0)

        clip_row = QHBoxLayout()
        clip_row.addWidget(QLabel(tr("From", "OptionsPanel")))
        self.clip_start_edit = QLineEdit("00:00:00")
        self.clip_start_edit.setFixedWidth(80)
        self.clip_start_edit.setEnabled(False)
        self.clip_start_edit.setToolTip(tr("hh:mm:ss or plain seconds - where the clip starts.", "OptionsPanel"))
        clip_row.addWidget(self.clip_start_edit)
        clip_row.addWidget(QLabel(tr("to", "OptionsPanel")))
        self.clip_end_edit = QLineEdit()
        self.clip_end_edit.setFixedWidth(80)
        self.clip_end_edit.setEnabled(False)
        clip_row.addWidget(self.clip_end_edit)
        clip_row.addWidget(_muted(tr("hh:mm:ss or seconds \u2014 leave 'to' empty for end of video", "OptionsPanel")))
        clip_row.addStretch(1)
        clip_host = QWidget()
        clip_host.setLayout(clip_row)
        grid.addWidget(clip_host, row, 1, 1, 3)
        row += 1

        self.clip_keyframes_check = QCheckBox(tr("Force keyframes at cuts (exact, slower)", "OptionsPanel"))
        self.clip_keyframes_check.setChecked(True)
        self.clip_keyframes_check.setEnabled(False)
        grid.addWidget(self.clip_keyframes_check, row, 0, 1, 2)
        row += 1

        self.split_chapters_check = QCheckBox(tr("Split into separate files by chapter", "OptionsPanel"))
        self.split_chapters_check.setToolTip(
            tr(
                "Requires the video to have chapter markers. Produces one file per "
                "chapter instead of a single video file; works independently of "
                "the clip range above.",
                "OptionsPanel",
            )
        )
        grid.addWidget(self.split_chapters_check, row, 0, 1, 3)

        # -- Advanced-options toggle -----------------------------------------
        # Starts collapsed: "simple by default, powerful when requested" -
        # a first-time user sees media type + quick preset and nothing else.
        self.toggle_btn = QToolButton()
        self.toggle_btn.setText("\u25b8  " + tr("Advanced options", "OptionsPanel"))
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setChecked(False)
        self.toggle_btn.toggled.connect(self._on_toggle_collapsed)
        outer.insertWidget(1, self.toggle_btn)
        grid_host.setVisible(False)

        self._on_media_type_changed()
        self._on_audio_format_changed()
        self._on_filename_format_changed()

    def _on_toggle_collapsed(self, expanded: bool) -> None:
        self._collapsed_frame.setVisible(expanded)
        self.toggle_btn.setText(("\u25be  " + tr("Hide advanced options", "OptionsPanel")) if expanded else ("\u25b8  " + tr("Advanced options", "OptionsPanel")))

    # ------------------------------------------------------------------
    # Internal reactions
    # ------------------------------------------------------------------

    def _open_site_logins(self) -> None:
        from logins import SiteLoginsDialog
        dialog = SiteLoginsDialog(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def set_file_only(self, file_only: bool) -> None:
        """True while every link is a plain file: hides the video/audio choices and the tabs that only apply to media."""
        file_only = bool(file_only)
        self._file_only = file_only
        for widget in (self.video_radio, self.audio_radio, self.quality_preset_combo, self.quick_preset_label):
            widget.setVisible(not file_only)
        self.file_only_note.setVisible(file_only)
        tabs = self._collapsed_frame
        for page in self._media_only_pages:
            index = tabs.indexOf(page)
            if index >= 0:
                tabs.setTabVisible(index, not file_only)
        if file_only and not tabs.isTabVisible(tabs.currentIndex()):
            for index in range(tabs.count()):
                if tabs.isTabVisible(index):
                    tabs.setCurrentIndex(index)
                    break

    def is_file_only(self) -> bool:
        return bool(getattr(self, "_file_only", False))

    def _on_media_type_changed(self, *_args) -> None:
        is_video = self.video_radio.isChecked()
        self.preferred_quality_label.setVisible(is_video)
        self.preferred_quality_combo.setVisible(is_video)
        self.apply_preferred_quality_btn.setVisible(is_video)
        self.advanced_formats_check.setVisible(is_video)
        self.container_label.setVisible(is_video)
        self.container_combo.setVisible(is_video)
        # Item 1: the size cap only applies to video; audio-only
        # downloads are small enough that capping them is meaningless.
        self.max_size_label.setVisible(is_video)
        self.max_size_spin.setVisible(is_video)
        self.audio_format_label.setVisible(not is_video)
        self.audio_format_combo.setVisible(not is_video)
        self._on_audio_format_changed()
        self.quality_options_changed.emit()

    def _on_advanced_formats_toggled(self, _checked: bool) -> None:
        self.quality_options_changed.emit()

    @staticmethod
    def _select_data(combo: QComboBox, value: str) -> None:
        """Select the combo entry whose itemData is `value`, if present."""
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _on_audio_format_changed(self, *_args) -> None:
        # Bitrate only applies to lossy formats - FLAC/WAV are lossless
        # and "Auto" doesn't convert at all.
        show_bitrate = (not self.video_radio.isChecked()) and self.audio_format() in AUDIO_FORMATS_WITH_BITRATE
        self.mp3_quality_label.setVisible(show_bitrate)
        self.mp3_quality_combo.setVisible(show_bitrate)

    def _choose_sub_languages(self) -> None:
        from dialogs import SubtitleLanguagesDialog
        dlg = SubtitleLanguagesDialog(self.sub_langs(), self)
        if dlg.exec():
            chosen = dlg.selected_languages()
            self.sub_lang_edit.setText(format_language_list(chosen) if chosen else "en")

    def _on_subs_toggled(self, checked: bool) -> None:
        self.sub_lang_edit.setEnabled(checked)
        self.sub_lang_pick_btn.setEnabled(checked)
        self.sub_format_combo.setEnabled(checked)
        self.auto_captions_check.setEnabled(checked)
        # Item 20: enable the delivery mode selector alongside the rest
        # of the subtitle options.
        self.subtitle_delivery_combo.setEnabled(checked)

    def _on_filename_format_changed(self, *_args) -> None:
        is_custom = self.filename_format_combo.currentText() == "Custom"
        self.custom_filename_edit.setEnabled(is_custom)
        if hasattr(self, "filename_insert_btn"):
            self.filename_insert_btn.setEnabled(is_custom)
        self._update_filename_preview()

    def _insert_filename_field(self, text: str) -> None:
        self.custom_filename_edit.insert(text)
        self.custom_filename_edit.setFocus()

    def _update_filename_preview(self, *_args) -> None:
        if not hasattr(self, "filename_preview_label"):
            return
        from core.base import FILENAME_TEMPLATES
        from core.utils import preview_filename
        choice = self.filename_format_combo.currentText()
        template = FILENAME_TEMPLATES.get(choice) or self.custom_filename_edit.text()
        name, warnings = preview_filename(template)
        lines = []
        if name is not None:
            lines.append(tr("Example: {name}", "OptionsPanel").format(name=name))
        lines.extend(tr(w, "OptionsPanel") for w in warnings)
        self.filename_preview_label.setText("\n".join(lines))

    def _on_cookie_source_changed(self, *_args) -> None:
        is_file = self.cookie_source_combo.currentText() == "Cookies file..."
        self.cookie_file_edit.setEnabled(is_file)
        self.cookie_file_browse_btn.setEnabled(is_file)

    def _browse_cookie_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Choose cookies file", "OptionsPanel"), "", "Cookies (Netscape format) (*.txt);;All files (*)"
        )
        if path:
            self.cookie_file_edit.setText(path)

    def _test_proxy_connection(self) -> None:
        """Item 9: verify the configured proxy can reach the internet.

        Runs the test on a worker thread so a slow/dead proxy doesn't
        freeze the UI. For HTTP/HTTPS proxies, uses a plain urllib
        request through the same proxy-plumbing the app uses elsewhere.
        For SOCKS proxies, uses yt-dlp's own pipeline (which supports
        socks5:// via PySocks)."""
        from core.proxy_pool import mask_proxy, parse_proxy_list
        proxies = parse_proxy_list(self.proxy_edit.text())[0] or [self.proxy()]
        if not proxies[0]:
            QMessageBox.information(
                self,
                tr("Proxy Test", "OptionsPanel"),
                tr("No proxy is configured.", "OptionsPanel"),
            )
            return
        from tools import run_in_background
        self.proxy_test_btn.setEnabled(False)

        def test_one(proxy: str):
            try:
                if proxy.startswith(("socks4", "socks5", "socks")):
                    # urllib can't speak SOCKS; use yt-dlp's extractor
                    # pipeline which handles socks5:// natively.
                    import yt_dlp
                    with yt_dlp.YoutubeDL({
                        "proxy": proxy,
                        "quiet": True,
                        "no_warnings": True,
                        "socket_timeout": 8,
                    }) as ydl:
                        # The same neutral page as the HTTP test: a site's own rules (bot checks, region
                        # blocks) must not make a working proxy look broken.
                        response = ydl.urlopen("https://connectivitycheck.gstatic.com/generate_204")
                        status = getattr(response, "status", 200)
                        response.close()
                    return status < 500, f"SOCKS proxy reachable (HTTP {status})"
                # HTTP/HTTPS proxy - plain urllib, matching the app's
                # own proxy plumbing elsewhere.
                import urllib.request
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                )
                with opener.open(
                    "https://connectivitycheck.gstatic.com/generate_204",
                    timeout=8,
                ) as resp:
                    status = getattr(resp, "status", 200)
                    return status < 500, f"HTTP {status}"
            except Exception as e:  # noqa: BLE001
                return False, str(e)

        def worker():
            if len(proxies) == 1:
                return test_one(proxies[0])
            lines, working = [], 0
            for proxy in proxies:
                ok, detail = test_one(proxy)
                working += 1 if ok else 0
                lines.append(f"{'OK' if ok else 'FAILED'}  {mask_proxy(proxy)}  ({detail})")
            return working > 0, f"{working} of {len(proxies)} proxies work:\n" + "\n".join(lines)

        def on_done(result):
            self.proxy_test_btn.setEnabled(True)
            ok, detail = result
            if len(proxies) > 1:
                box = QMessageBox(QMessageBox.Information if ok else QMessageBox.Warning,
                                  tr("Proxy Test", "OptionsPanel"), detail, parent=self)
                box.setTextFormat(Qt.PlainText)          # the detail contains error text from the network
                box.exec()
            elif ok:
                QMessageBox.information(
                    self,
                    tr("Proxy Test", "OptionsPanel"),
                    tr("Proxy is reachable: {detail}", "OptionsPanel").format(detail=detail),
                )
            else:
                QMessageBox.warning(
                    self,
                    tr("Proxy Test", "OptionsPanel"),
                    tr("Proxy test failed: {detail}", "OptionsPanel").format(detail=detail),
                )

        def on_error(err):
            self.proxy_test_btn.setEnabled(True)
            QMessageBox.warning(
                self,
                tr("Proxy Test", "OptionsPanel"),
                tr("Proxy test failed: {err}", "OptionsPanel").format(err=err),
            )

        run_in_background(worker, on_done=on_done, on_error=on_error)

    def _on_archive_toggled(self, checked: bool) -> None:
        """Item 3: enabling the archive enables its path field and
        browse button; disabling just hides them (the path is kept so
        re-enabling doesn't lose the user's setting)."""
        self.download_archive_edit.setEnabled(checked)
        self.download_archive_browse_btn.setEnabled(checked)

    def _browse_download_archive(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Choose archive file", "OptionsPanel"),
            self.download_archive_edit.text() or str(Path.home()),
            tr("Text files (*.txt);;All files (*)", "OptionsPanel"),
        )
        if path:
            self.download_archive_edit.setText(path)

    def _on_clip_toggled(self, checked: bool) -> None:
        self.clip_start_edit.setEnabled(checked)
        self.clip_end_edit.setEnabled(checked)
        self.clip_keyframes_check.setEnabled(checked)

    def _on_auto_verify_toggled(self, checked: bool) -> None:
        self.auto_verify_scope_combo.setEnabled(checked)
        self.auto_verify_max_size_spin.setEnabled(checked)

    def _on_aria2c_toggled(self, checked: bool) -> None:
        self.aria2c_connections_spin.setEnabled(checked)

    def _refresh_cookie_profile_combo(self) -> None:
        current_id = self.cookie_profile_id()
        self.cookie_profile_combo.blockSignals(True)
        self.cookie_profile_combo.clear()
        self.cookie_profile_combo.addItem(tr("(None - use quick pick below)", "OptionsPanel"), "")
        for profile in load_cookie_profiles():
            self.cookie_profile_combo.addItem(profile.get("name", "Unnamed"), profile.get("id", ""))
        idx = self.cookie_profile_combo.findData(current_id)
        self.cookie_profile_combo.setCurrentIndex(idx if idx != -1 else 0)
        self.cookie_profile_combo.blockSignals(False)

    def _open_cookie_profiles_dialog(self) -> None:
        from dialogs import CookieProfilesDialog
        dlg = CookieProfilesDialog(parent=self)
        dlg.profiles_changed.connect(self._refresh_cookie_profile_combo)
        dlg.exec()
        self._refresh_cookie_profile_combo()

    def _open_login_browser(self) -> None:
        from dialogs import LoginBrowserDialog
        dlg = LoginBrowserDialog(parent=self)
        dlg.exec()
        # A saved profile from this session should show up immediately
        # in the picker without needing to reopen the Options panel.
        self._refresh_cookie_profile_combo()

    def _on_sponsorblock_toggled(self, checked: bool) -> None:
        self.sponsorblock_combo.setEnabled(checked)

    def _on_quality_preset_selected(self, preset_name: str) -> None:
        if not preset_name:
            return
        if preset_name == "Audio only":
            self.audio_radio.setChecked(True)  # triggers _on_media_type_changed -> quality_options_changed
            self.quality_preset_applied.emit(None)
            return
        selector = QUALITY_PRESET_MAP.get(preset_name)
        if not selector:
            return
        if not self.video_radio.isChecked():
            self.video_radio.setChecked(True)
        self.quality_preset_applied.emit(selector)

    # ------------------------------------------------------------------
    # Public getters
    # ------------------------------------------------------------------

    def media_type(self) -> str:
        return "video" if self.video_radio.isChecked() else "audio"

    def advanced_formats(self) -> bool:
        return self.advanced_formats_check.isChecked()

    def preferred_quality(self) -> str:
        return self.preferred_quality_combo.currentText()

    def container(self) -> str:
        return self.container_combo.currentText()

    def audio_format(self) -> str:
        return self.audio_format_combo.currentData() or "MP3"

    def mp3_quality(self) -> str:
        """Audio bitrate label (e.g. "192 kbps") or "Auto"."""
        return self.mp3_quality_combo.currentData() or "Auto"

    def download_subs(self) -> bool:
        return self.download_subs_check.isChecked()

    def sub_langs(self) -> list:
        return parse_language_list(self.sub_lang_edit.text()) or ["en"]

    def include_auto_captions(self) -> bool:
        return self.auto_captions_check.isChecked()

    def sub_format(self) -> str:
        return self.sub_format_combo.currentText()

    def subtitle_delivery_mode(self) -> str:
        """Item 20: "sidecar" | "embed" | "burn_in"."""
        return self.subtitle_delivery_combo.currentData() or "sidecar"

    def embed_subs(self) -> bool:
        """Backwards-compatible shim for code that used the old bool."""
        return self.subtitle_delivery_mode() == "embed"

    def thumbnail_format(self) -> str:
        """Item 19: "Original" | "JPG" | "PNG"."""
        return self.thumbnail_format_combo.currentData() or "Original"

    def save_infojson(self) -> bool:
        """Item 22: save .info.json sidecar."""
        return self.save_infojson_check.isChecked()

    def save_description(self) -> bool:
        """Item 22: save .description sidecar."""
        return self.save_description_check.isChecked()

    def save_comments(self) -> bool:
        """Item 21: extract comments into the info.json sidecar."""
        return self.save_comments_check.isChecked()

    def download_thumb(self) -> bool:
        return self.download_thumb_check.isChecked()

    def embed_metadata(self) -> bool:
        return self.embed_metadata_check.isChecked()

    def embed_chapters(self) -> bool:
        return self.embed_chapters_check.isChecked()

    def embed_thumb_in_file(self) -> bool:
        return self.embed_thumb_in_file_check.isChecked()

    def avoid_overwrite(self) -> bool:
        return self.avoid_overwrite_check.isChecked()

    def filename_format(self) -> str:
        return self.filename_format_combo.currentText()

    def custom_filename_template(self) -> str:
        return self.custom_filename_edit.text()

    def current_outtmpl(self) -> str:
        choice = self.filename_format()
        if choice == "Custom":
            custom = self.custom_filename_template().strip()
            if not custom:
                return FILENAME_TEMPLATES["Title"]
            custom = custom.replace("..", "").replace("/", "_").replace("\\", "_")
            # L5: a template like "%(title)s" produces a file with no
            # extension. Players, "Open File", and SAFE_TO_OPEN_EXTENSIONS
            # all rely on the extension — the last one then refuses to
            # open such a file and only reveals it. Append the yt-dlp
            # extension placeholder if the user didn't include one.
            if "%(ext)s" not in custom:
                custom = custom + ".%(ext)s"
            return custom
        return FILENAME_TEMPLATES.get(choice, FILENAME_TEMPLATES["Title"])

    def folder_structure(self) -> str:
        return self.folder_structure_combo.currentText()

    def subdirectory_extractor(self) -> bool:
        return self.subdirectory_extractor_check.isChecked()

    def subdirectory_playlist_title(self) -> bool:
        return self.subdirectory_playlist_title_check.isChecked()

    def cookie_profile_id(self) -> str:
        return self.cookie_profile_combo.currentData() or "" if hasattr(self, "cookie_profile_combo") else ""

    def cookie_source(self) -> str:
        """The quick-pick source currently selected (one of
        COOKIE_SOURCE_OPTIONS). Persisted as "cookie_source" (H14) so a
        Chrome/Firefox choice survives a restart even when no saved
        cookie profile is selected."""
        return self.cookie_source_combo.currentText()

    def cookie_file(self) -> str:
        """The path shown next to the 'Cookies file...' quick pick, if
        the user chose one. Persisted as "cookie_file" (H14) - it used
        to be lost on every restart, which is why 'Login Required'
        errors came back after relaunching with a profile-less file
        selection."""
        return self.cookie_file_edit.text().strip()

    def cookie_ydl_options(self) -> dict:
        profile_id = self.cookie_profile_id()
        if profile_id:
            profile = next((p for p in load_cookie_profiles() if p.get("id") == profile_id), None)
            if profile:
                return cookie_options_from_profile(profile)
        source = self.cookie_source_combo.currentText()
        if source == "None":
            return {}
        if source == "Cookies file...":
            path = self.cookie_file_edit.text().strip()
            return {"cookiefile": path} if path else {}
        browser_map = {"Chrome": "chrome", "Firefox": "firefox", "Edge": "edge",
                       "Brave": "brave", "Safari": "safari"}
        browser = browser_map.get(source)
        return {"cookiesfrombrowser": (browser,)} if browser else {}

    def proxy(self) -> str:
        """The proxy for code that takes one: the box's text, or the first entry when it holds a list."""
        text = self.proxy_edit.text().strip()
        tokens = text.replace(",", " ").replace(";", " ").split()
        if len(tokens) > 1:
            from core.proxy_pool import parse_proxy_list
            good = parse_proxy_list(text)[0]
            return good[0] if good else tokens[0]
        return text

    def proxy_list(self) -> list:
        """Every usable proxy in the box (see core.proxy_pool.parse_proxy_list)."""
        from core.proxy_pool import parse_proxy_list
        return parse_proxy_list(self.proxy_edit.text())[0]

    def user_agent(self) -> str:
        return self.user_agent_edit.text().strip()

    def referer(self) -> str:
        """Item 9: HTTP Referer header to send with every request."""
        return self.referer_edit.text().strip()

    def custom_headers(self) -> str:
        """Item 9: multi-line "Header: value" text."""
        return self.custom_headers_edit.toPlainText()

    def force_ip_mode(self) -> str:
        """Item 9: "auto" | "ipv4" | "ipv6"."""
        return self.force_ip_combo.currentData() or "auto"

    def source_address(self) -> str:
        """Item 9: local IP or interface name to bind sockets to."""
        return self.source_address_edit.text().strip()

    def stall_timeout_seconds(self) -> int:
        """Item 8: timeout in seconds for stall detection."""
        return self.stall_timeout_spin.value()

    # PART 2: per-site request pacing.
    def min_request_interval_ms(self) -> int:
        return self.min_request_interval_spin.value()

    def max_request_interval_ms(self) -> int:
        return self.max_request_interval_spin.value()

    def concurrent_fragment_downloads(self) -> int:
        """Item 10: parallelism for yt-dlp's native DASH/HLS downloader."""
        return self.fragment_downloads_spin.value()

    def max_retries(self) -> int:
        return self.max_retries_spin.value()

    def retry_policy(self) -> dict:
        return {
            "max_retries": self.max_retries(),
            "retry_network": self.retry_network_check.isChecked(),
            "retry_http": self.retry_http_check.isChecked(),
            "retry_timeout": self.retry_timeout_check.isChecked(),
            "retry_extraction": self.retry_extraction_check.isChecked(),
            "retry_fragments": self.retry_fragments_check.isChecked(),
            "retry_postprocessing": self.retry_postprocessing_check.isChecked(),
            # Item 8: stalled retries.
            "retry_stalled": self.retry_stalled_check.isChecked(),
            "retry_delay_seconds": self.retry_delay_spin.value(),
            "retry_delay_schedule": self.retry_schedule_edit.text().strip(),
            "resume_partial_downloads": self.resume_partial_check.isChecked(),
        }

    def aria2c_enabled(self) -> bool:
        return self._aria2c_available and self.aria2c_enabled_check.isChecked()

    def aria2c_requested(self) -> bool:
        """The box is ticked, whether or not the aria2c binary was found."""
        return self.aria2c_enabled_check.isChecked()

    def max_size_mb(self) -> int:
        """Item 1: user's max download size in MB, or 0 for no cap."""
        return self.max_size_spin.value()

    def max_size_bytes(self) -> Optional[int]:
        """Item 1: user's max download size in bytes, or None for no cap."""
        mb = self.max_size_spin.value()
        return mb * 1024 * 1024 if mb > 0 else None

    def download_archive_enabled(self) -> bool:
        """Item 3: whether the yt-dlp download archive is active."""
        return self.download_archive_check.isChecked()

    def download_archive_path(self) -> str:
        """Item 3: the archive file path, or "" when not configured."""
        return self.download_archive_edit.text().strip()

    def aria2c_connections(self) -> int:
        return self.aria2c_connections_spin.value()

    def clip_enabled(self) -> bool:
        return self.clip_enabled_check.isChecked()

    def clip_start(self) -> str:
        return self.clip_start_edit.text()

    def clip_end(self) -> str:
        return self.clip_end_edit.text()

    def clip_keyframes(self) -> bool:
        return self.clip_keyframes_check.isChecked()

    def split_chapters(self) -> bool:
        return self.split_chapters_check.isChecked()

    def force_mkv_merge(self) -> bool:
        return self.force_mkv_merge_check.isChecked()

    def sponsorblock_enabled(self) -> bool:
        return self.sponsorblock_check.isChecked()

    def sponsorblock_categories(self) -> list:
        return SPONSORBLOCK_PRESET_MAP.get(self.sponsorblock_combo.currentText(), ["sponsor"])

    # ------------------------------------------------------------------
    # Settings <-> panel
    # ------------------------------------------------------------------

    def apply_settings(self, s: dict) -> None:
        """Load a settings dict into the widgets. The retry controls each emit retry_policy_changed;
        that is held back while loading and sent once at the end."""
        self._loading_settings = True
        try:
            self._apply_settings_inner(s)
        finally:
            self._loading_settings = False
        self.retry_policy_changed.emit(self.retry_policy())

    def _apply_settings_inner(self, s: dict) -> None:
        def num(key: str, default: int) -> int:
            """An int from the settings dict; a snapshot read back from disk may hold text or null."""
            try:
                value = s.get(key, default)
                return default if value is None or isinstance(value, bool) else int(value)
            except (TypeError, ValueError, OverflowError):
                return default

        self.video_radio.setChecked(s.get("media_type", "video") == "video")
        self.audio_radio.setChecked(s.get("media_type", "video") == "audio")
        self.preferred_quality_combo.setCurrentText(s.get("preferred_quality", "Best"))
        self.container_combo.setCurrentText(s.get("container", "Auto"))
        self._select_data(self.audio_format_combo, s.get("audio_format", "MP3"))
        self._select_data(self.mp3_quality_combo, s.get("mp3_quality", "192 kbps"))
        self.download_subs_check.setChecked(s.get("download_subs", False))
        self.auto_captions_check.setChecked(s.get("include_auto_captions", True))
        self.download_thumb_check.setChecked(s.get("download_thumb", False))
        self.sub_lang_edit.setText(s.get("sub_lang", "en"))
        self.sub_format_combo.setCurrentText(s.get("sub_format", "SRT"))
        self.folder_structure_combo.setCurrentText(s.get("folder_structure", FOLDER_STRUCTURE_OPTIONS[0]))
        self.subdirectory_extractor_check.setChecked(s.get("subdirectory_extractor", False))
        self.subdirectory_playlist_title_check.setChecked(s.get("subdirectory_playlist_title", True))
        self.filename_format_combo.setCurrentText(s.get("filename_format", "Title"))
        self.custom_filename_edit.setText(s.get("custom_filename_template", "%(title)s.%(ext)s"))
        self.advanced_formats_check.setChecked(s.get("advanced_formats", False))
        self.avoid_overwrite_check.setChecked(s.get("avoid_overwrite", True))
        self.embed_metadata_check.setChecked(s.get("embed_metadata", False))
        self.embed_chapters_check.setChecked(s.get("embed_chapters", False))
        self.embed_thumb_in_file_check.setChecked(s.get("embed_thumb_in_file", False))
        scan_index = self.virus_scan_combo.findData(s.get("virus_scan", "Risky files"))
        self.virus_scan_combo.setCurrentIndex(scan_index if scan_index >= 0 else 0)
        self.virus_scan_delete_check.setChecked(bool(s.get("virus_scan_delete", False)))
        self.min_free_space_spin.setValue(num("min_free_space_mb", 500))
        dup_index = self.duplicate_action_combo.findData(s.get("duplicate_action", "Ask"))
        self.duplicate_action_combo.setCurrentIndex(dup_index if dup_index >= 0 else 0)
        self.auto_verify_check.setChecked(s.get("auto_verify_enabled", True))
        scope_index = self.auto_verify_scope_combo.findData(s.get("auto_verify_scope", VERIFY_SCOPE_OPTIONS[0]))
        self.auto_verify_scope_combo.setCurrentIndex(scope_index if scope_index >= 0 else 0)
        self.auto_verify_max_size_spin.setValue(num("auto_verify_max_size_mb", 0))
        # Item 20: restore the delivery mode. Falls back to translating
        # the old bool setting so an upgraded settings file loads
        # cleanly (which persistence.validate_settings also handles,
        # but this keeps the widget consistent if someone calls
        # apply_settings directly).
        _mode = s.get("subtitle_delivery_mode")
        if _mode not in SUBTITLE_DELIVERY_MODES:
            _mode = "embed" if s.get("embed_subs", False) else "sidecar"
        _idx = self.subtitle_delivery_combo.findData(_mode)
        self.subtitle_delivery_combo.setCurrentIndex(_idx if _idx >= 0 else 0)
        # Items 19/21/22.
        _fmt = s.get("thumbnail_format", "Original")
        _fmt_idx = self.thumbnail_format_combo.findData(_fmt)
        self.thumbnail_format_combo.setCurrentIndex(_fmt_idx if _fmt_idx >= 0 else 0)
        self.save_infojson_check.setChecked(s.get("write_infojson", False))
        self.save_description_check.setChecked(s.get("write_description", False))
        self.save_comments_check.setChecked(s.get("save_comments", False))
        self.clip_enabled_check.setChecked(s.get("clip_enabled", False))
        self.clip_start_edit.setText(s.get("clip_start", "00:00:00"))
        self.clip_end_edit.setText(s.get("clip_end", ""))
        self.clip_keyframes_check.setChecked(s.get("clip_keyframes", True))
        self.split_chapters_check.setChecked(s.get("split_chapters", False))
        self.force_mkv_merge_check.setChecked(s.get("force_mkv_merge", False))
        self.sponsorblock_check.setChecked(s.get("sponsorblock", False))
        self.sponsorblock_combo.setCurrentText(s.get("sponsorblock_cats", SPONSORBLOCK_PRESETS[0]))
        self.proxy_edit.setText(s.get("proxy", ""))
        self.user_agent_edit.setText(s.get("user_agent", ""))
        # Item 9: advanced network controls.
        self.referer_edit.setText(s.get("referer", ""))
        self.custom_headers_edit.setPlainText(s.get("custom_headers", ""))
        ip_idx = self.force_ip_combo.findData(s.get("force_ip_mode", "auto"))
        self.force_ip_combo.setCurrentIndex(ip_idx if ip_idx >= 0 else 0)
        self.source_address_edit.setText(s.get("source_address", ""))
        self.max_retries_spin.setValue(num("max_retries", 3))
        self.retry_network_check.setChecked(s.get("retry_network", True))
        self.retry_http_check.setChecked(s.get("retry_http", True))
        self.retry_timeout_check.setChecked(s.get("retry_timeout", True))
        self.retry_extraction_check.setChecked(s.get("retry_extraction", True))
        self.retry_fragments_check.setChecked(s.get("retry_fragments", True))
        self.retry_postprocessing_check.setChecked(s.get("retry_postprocessing", False))
        self.retry_stalled_check.setChecked(s.get("retry_stalled", True))
        self.retry_delay_spin.setValue(num("retry_delay_seconds", 5))
        self.stall_timeout_spin.setValue(num("stall_timeout_seconds", 90) or 90)
        self.min_request_interval_spin.setValue(num("min_request_interval_ms", 0))
        self.max_request_interval_spin.setValue(num("max_request_interval_ms", 0))
        self.retry_schedule_edit.setText(s.get("retry_delay_schedule", ""))
        self.resume_partial_check.setChecked(s.get("resume_partial_downloads", True))
        # setChecked no-ops if aria2c isn't available since the checkbox
        # itself is disabled in __init__, so a saved "on" from a machine
        # that had aria2c won't silently misfire here on one that doesn't.
        self.aria2c_enabled_check.setChecked(s.get("aria2c_enabled", False))
        self.aria2c_connections_spin.setValue(num("aria2c_connections", DEFAULT_ARIA2C_CONNECTIONS))
        self.fragment_downloads_spin.setValue(num("concurrent_fragment_downloads", 4) or 4)
        self.max_size_spin.setValue(num("max_size_mb", 0))
        self.download_archive_check.setChecked(s.get("download_archive_enabled", False))
        if s.get("download_archive_path"):
            self.download_archive_edit.setText(s.get("download_archive_path"))
        # _on_archive_toggled is wired via the checkbox's toggled
        # signal, but setChecked may not fire it when the value
        # didn't change - call it explicitly so the enablement is
        # always consistent.
        self._on_archive_toggled(self.download_archive_check.isChecked())

        self._refresh_cookie_profile_combo()
        saved_profile_id = s.get("cookie_profile_id", "")
        idx = self.cookie_profile_combo.findData(saved_profile_id)
        if saved_profile_id and idx == -1:
            # M24.5: the profile was saved earlier but is no longer in
            # the cookie-profile list — most often because the user
            # deleted it from the Cookie Profiles dialog. Silently
            # falling back to "(None)" made downloads appear to
            # authenticate with a profile the user thought was still
            # active; the cookie jar came up empty and the only clue
            # was a login-required error on the next link.
            import logging
            logging.getLogger("MediaDownloader").warning(
                "Saved cookie profile %r is no longer present; "
                "falling back to the quick-pick source.",
                saved_profile_id,
            )
            self.cookie_profile_combo.setCurrentIndex(0)
        else:
            self.cookie_profile_combo.setCurrentIndex(idx if idx != -1 else 0)

        # H14: restore the quick-pick source and its companion cookie
        # file. setCurrentText fires _on_cookie_source_changed, which
        # enables/disables the file-edit and browse-button based on the
        # restored source, so the file text below is set afterwards.
        self.cookie_source_combo.setCurrentText(
            s.get("cookie_source", COOKIE_SOURCE_OPTIONS[0])
        )
        self.cookie_file_edit.setText(s.get("cookie_file", ""))

    def current_settings_dict(self) -> dict:
        return {
            "media_type": self.media_type(),
            "preferred_quality": self.preferred_quality(),
            "container": self.container(),
            "audio_format": self.audio_format(),
            "mp3_quality": self.mp3_quality(),
            "download_subs": self.download_subs(),
            "include_auto_captions": self.include_auto_captions(),
            "download_thumb": self.download_thumb(),
            "sub_lang": self.sub_lang_edit.text(),
            "sub_format": self.sub_format(),
            "folder_structure": self.folder_structure(),
            "subdirectory_extractor": self.subdirectory_extractor(),
            "subdirectory_playlist_title": self.subdirectory_playlist_title(),            "filename_format": self.filename_format(),
            "custom_filename_template": self.custom_filename_template(),
            "advanced_formats": self.advanced_formats(),
            "avoid_overwrite": self.avoid_overwrite(),
            "virus_scan": self.virus_scan_combo.currentData() or "Risky files",
            "virus_scan_delete": self.virus_scan_delete_check.isChecked(),
            "min_free_space_mb": self.min_free_space_spin.value(),
            "duplicate_action": self.duplicate_action_combo.currentData() or "Ask",
            "auto_verify_enabled": self.auto_verify_check.isChecked(),
            "auto_verify_scope": self.auto_verify_scope_combo.currentData() or VERIFY_SCOPE_OPTIONS[0],
            "auto_verify_max_size_mb": self.auto_verify_max_size_spin.value(),
            "embed_metadata": self.embed_metadata(),
            "embed_chapters": self.embed_chapters(),
            "embed_thumb_in_file": self.embed_thumb_in_file(),
            "subtitle_delivery_mode": self.subtitle_delivery_mode(),
            "thumbnail_format": self.thumbnail_format(),
            "write_infojson": self.save_infojson(),
            "write_description": self.save_description(),
            "save_comments": self.save_comments(),
            "clip_enabled": self.clip_enabled(),
            "clip_start": self.clip_start(),
            "clip_end": self.clip_end(),
            "clip_keyframes": self.clip_keyframes(),
            "split_chapters": self.split_chapters(),
            "force_mkv_merge": self.force_mkv_merge(),
            "sponsorblock": self.sponsorblock_enabled(),
            "sponsorblock_cats": self.sponsorblock_combo.currentText(),
            "proxy": self.proxy(),
            "user_agent": self.user_agent(),
            "referer": self.referer(),
            "custom_headers": self.custom_headers(),
            "force_ip_mode": self.force_ip_mode(),
            "source_address": self.source_address(),
            "max_retries": self.max_retries(),
            "stall_timeout_seconds": self.stall_timeout_seconds(),
            "min_request_interval_ms": self.min_request_interval_ms(),
            "max_request_interval_ms": self.max_request_interval_ms(),
            **self.retry_policy(),
            "aria2c_enabled": self.aria2c_enabled_check.isChecked(),
            "aria2c_connections": self.aria2c_connections(),
            "concurrent_fragment_downloads": self.concurrent_fragment_downloads(),
            "max_size_mb": self.max_size_mb(),
            "download_archive_enabled": self.download_archive_enabled(),
            "download_archive_path": self.download_archive_path(),
            "cookie_profile_id": self.cookie_profile_id(),
            # H14: the profile-less quick-pick selections need to survive
            # a restart too, not just saved profiles.
            "cookie_source": self.cookie_source(),
            "cookie_file": self.cookie_file(),
        }

    # ------------------------------------------------------------------
    # Media-options builder (ported from _build_media_options)
    # ------------------------------------------------------------------

    def sub_langs_entered(self) -> bool:
        """True when the user typed at least one subtitle language."""
        return bool(self.sub_lang_edit.text().strip())

    def build_media_options(self, quality_value: str, audio_formats: Optional[list] = None,
                             audio_format_id: Optional[str] = None,
                             video_format_info: Optional[dict] = None,
                             format_selector_override: Optional[str] = None,
                             fps: Optional[int] = None, vcodec: Optional[str] = None,
                             acodec: Optional[str] = None,
                             max_vbr: Optional[int] = None) -> dict:
        # Logic lives in core.services so the Qt Quick UI shares it.
        from core.services import build_media_options
        return build_media_options(
            self, quality_value, audio_formats, audio_format_id, video_format_info,
            format_selector_override=format_selector_override, fps=fps, vcodec=vcodec,
            acodec=acodec, max_vbr=max_vbr,
        )

# ============================================================================
# playlist_page - Playlist picker (Part 4).
# ============================================================================

ROLE_ENTRY = Qt.UserRole + 1
ROLE_INDEX = Qt.UserRole + 2
ROLE_HAYSTACK = Qt.UserRole + 3
ROLE_THUMB = Qt.UserRole + 4


def _tr_dialogs(text: str) -> str:
    return tr(text, "Dialogs")


def _run_background(fn, *args, on_done=None, on_error=None):
    """Indirection so tests can run work synchronously."""
    # Must be the same module object main.py initialised ("tools"),
    # not the flat "qt_bridge" import, or the scheduler looks uninitialised.
    try:
        from tools import run_in_background
        return run_in_background(fn, *args, on_done=on_done, on_error=on_error)
    except RuntimeError as error:
        if on_error is not None:
            on_error(str(error))


def _check_link(url, cookie_opts):
    from core.utils import check_link_status
    return check_link_status(url, cookie_opts)


# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------

class ThumbnailCache(QObject):
    """Small LRU of decoded thumbnails. `request(url)` never blocks: it returns
    the pixmap when cached, otherwise starts (at most MAX_ACTIVE) background
    fetches and emits `updated(url)` when one arrives."""

    updated = Signal(str)
    MAX_ITEMS = 240
    MAX_ACTIVE = 4

    def __init__(self, proxy: str = "", parent: Optional[QObject] = None,
                 runner: Optional[Callable] = None, fetch: Optional[Callable] = None):
        super().__init__(parent)
        self._proxy = proxy
        self._items: "OrderedDict[str, QPixmap]" = OrderedDict()
        self._failed: dict = {}                      # url -> when it failed; retried after a minute
        self._scaled: dict = {}
        self._active = set()
        self._queue: List[str] = []
        self._runner = runner or _run_background
        self._fetch = fetch or ps.fetch_thumbnail_bytes
        self._closed = False

    def close(self) -> None:
        self._closed = True
        self._queue.clear()

    def get(self, url: str) -> Optional[QPixmap]:
        pixmap = self._items.get(url)
        if pixmap is not None:
            self._items.move_to_end(url)
        return pixmap

    def scaled(self, url: Optional[str], width: int, height: int) -> Optional[QPixmap]:
        """The cached picture scaled to fill width x height, scaled once and reused on every repaint."""
        pixmap = self._items.get(url) if url else None
        if pixmap is None or pixmap.isNull():
            return None
        key = (url, width, height)
        result = self._scaled.get(key)
        if result is None:
            result = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._scaled[key] = result
            while len(self._scaled) > self.MAX_ITEMS:
                self._scaled.pop(next(iter(self._scaled)))
        return result

    def request(self, url: Optional[str]) -> Optional[QPixmap]:
        if not url or self._closed:
            return None
        pixmap = self.get(url)
        if pixmap is not None:
            return pixmap
        failed_at = self._failed.get(url)
        if failed_at is not None:
            if time.monotonic() - failed_at < 60.0:
                return None
            del self._failed[url]
        if url in self._active or url in self._queue:
            return None
        self._queue.append(url)
        # Newest request first: the rows on screen matter more than rows scrolled past.
        self._pump()
        return None

    def _pump(self) -> None:
        while self._queue and len(self._active) < self.MAX_ACTIVE and not self._closed:
            url = self._queue.pop()
            self._active.add(url)
            self._runner(
                self._fetch, url, self._proxy,
                on_done=lambda data, u=url: self._arrived(u, data),
                on_error=lambda _m, u=url: self._arrived(u, None),
            )

    def _arrived(self, url: str, data) -> None:
        self._active.discard(url)
        if self._closed:
            return
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self._items[url] = pixmap
            for key in [k for k in self._scaled if k[0] == url]:
                del self._scaled[key]                 # a new picture for this address
            while len(self._items) > self.MAX_ITEMS:
                self._items.popitem(last=False)
            self.updated.emit(url)
        else:
            self._failed[url] = time.monotonic()
        self._pump()


# ---------------------------------------------------------------------------
# Model / proxy / view
# ---------------------------------------------------------------------------

class EntryModel(QAbstractListModel):
    selectionChanged = Signal()

    def __init__(self, entries: Optional[list] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._entries: list = []
        self._haystacks: List[str] = []
        self._checked = set()
        self.set_entries(entries or [])

    def set_entries(self, entries: list) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self._haystacks = [ps.search_haystack(e, i + 1).lower() for i, e in enumerate(self._entries)]
        self._checked = set()
        self.endResetModel()
        self.selectionChanged.emit()

    @property
    def entries(self) -> list:
        return self._entries

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._entries)):
            return None
        row = index.row()
        entry = self._entries[row]
        if role == Qt.DisplayRole:
            return ps.entry_title(entry, row + 1)
        if role == Qt.CheckStateRole:
            return Qt.Checked if row in self._checked else Qt.Unchecked
        if role == ROLE_ENTRY:
            return entry
        if role == ROLE_INDEX:
            return row + 1
        if role == ROLE_HAYSTACK:
            return self._haystacks[row]
        return None

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemIsUserCheckable if index.isValid() else base

    def setData(self, index, value, role=Qt.EditRole) -> bool:  # noqa: N802
        if role != Qt.CheckStateRole or not index.isValid():
            return False
        self._set_rows([index.row()], Qt.CheckState(value) == Qt.Checked)
        return True

    def _set_rows(self, rows, checked: bool) -> None:
        changed = [r for r in rows if (r in self._checked) != checked]
        if not changed:
            return
        for r in changed:
            (self._checked.add if checked else self._checked.discard)(r)
        lo, hi = min(changed), max(changed)
        self.dataChanged.emit(self.index(lo), self.index(hi), [Qt.CheckStateRole])
        self.selectionChanged.emit()

    def set_checked(self, rows, checked: bool) -> None:
        self._set_rows(list(rows), checked)

    def invert(self, rows) -> None:
        rows = list(rows)
        on = [r for r in rows if r in self._checked]
        off = [r for r in rows if r not in self._checked]
        self._set_rows(on, False)
        self._set_rows(off, True)

    def is_checked(self, row: int) -> bool:
        return row in self._checked

    def checked_rows(self) -> List[int]:
        return sorted(self._checked)

    def checked_entries(self) -> list:
        return [self._entries[r] for r in self.checked_rows()]

    def checked_keys(self) -> List[str]:
        return [ps.entry_key(self._entries[r], r + 1) for r in self.checked_rows()]

    def check_keys(self, keys) -> None:
        keys = set(keys)
        rows = [r for r, e in enumerate(self._entries) if ps.entry_key(e, r + 1) in keys]
        self.beginResetModel()
        self._checked = set(rows)
        self.endResetModel()
        self.selectionChanged.emit()


class SearchProxy(QSortFilterProxyModel):
    """Title search plus an optional allow-list of source rows (the filters)."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._needle = ""
        self._allowed: Optional[set] = None

    def set_needle(self, text: str) -> None:
        self._needle = (text or "").strip().lower()
        self._refilter()

    def set_allowed(self, rows) -> None:
        self._allowed = None if rows is None else set(rows)
        self._refilter()

    def _refilter(self) -> None:
        # Qt 6.10 deprecates invalidateFilter() in favour of begin/endFilterChange().
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:  # noqa: N802
        if self._allowed is not None and row not in self._allowed:
            return False
        if not self._needle:
            return True
        return self._needle in self.sourceModel().index(row).data(ROLE_HAYSTACK)

    def source_rows(self) -> List[int]:
        return [self.mapToSource(self.index(i, 0)).row() for i in range(self.rowCount())]


class EntryDelegate(QStyledItemDelegate):
    ROW_H = 76
    THUMB_W, THUMB_H = 112, 63
    BOX = 20

    def __init__(self, cache: Optional[ThumbnailCache] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.cache = cache

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        palette = pal()
        entry = index.data(ROLE_ENTRY) or {}
        number = index.data(ROLE_INDEX) or 0
        checked = index.data(Qt.CheckStateRole) == Qt.Checked
        hover = bool(option.state & QStyle.State_MouseOver)
        current = bool(option.state & QStyle.State_HasFocus) and bool(option.state & QStyle.State_Selected)
        failed = ps.entry_failed(entry)

        thumb_url = None
        try:
            thumb_url = ps.entry_thumbnail_url(entry)
            pixmap = self.cache.request(thumb_url) if self.cache is not None else None
        except Exception:
            pixmap = None

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        row = QRectF(option.rect).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(row, 14, 14)
        if checked:
            painter.fillPath(path, color(palette["secondary_container"], 0.85))
        elif hover:
            painter.fillPath(path, color(palette["fg"], 0.06))
        if current:
            painter.setPen(QPen(QColor(palette["accent"]), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        # check box
        box = QRectF(row.left() + 12, row.center().y() - self.BOX / 2, self.BOX, self.BOX)
        painter.setPen(Qt.NoPen)
        if checked:
            painter.setBrush(QColor(palette["accent"]))
            painter.drawRoundedRect(box, 6, 6)
            tick = QPainterPath()
            tick.moveTo(box.left() + 5, box.center().y() + 0.5)
            tick.lineTo(box.left() + 8.6, box.bottom() - 5.5)
            tick.lineTo(box.right() - 4.5, box.top() + 5.5)
            painter.setPen(QPen(QColor(palette["accent_fg"]), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(tick)
        else:
            painter.setPen(QPen(QColor(palette["outline"]), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 5, 5)

        # thumbnail
        thumb = QRectF(box.right() + 12, row.center().y() - self.THUMB_H / 2, self.THUMB_W, self.THUMB_H)
        clip = QPainterPath()
        clip.addRoundedRect(thumb, 8, 8)
        painter.fillPath(clip, QColor(palette["surface_container_high"]))
        if pixmap is not None and not pixmap.isNull():
            painter.save()
            painter.setClipPath(clip)
            scaled = self.cache.scaled(thumb_url, int(thumb.width()), int(thumb.height())) or pixmap
            painter.drawPixmap(
                int(thumb.left() + (thumb.width() - scaled.width()) / 2),
                int(thumb.top() + (thumb.height() - scaled.height()) / 2), scaled,
            )
            painter.restore()
        # duration chip
        seconds = ps.entry_duration(entry)
        if seconds:
            text = ps.duration_text(seconds)
            font = QFont(option.font)
            font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(text) + 10
            chip = QRectF(thumb.right() - width - 4, thumb.bottom() - 20, width, 16)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawRoundedRect(chip, 5, 5)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(chip, Qt.AlignCenter, text)

        # text
        left = thumb.right() + 14
        width = max(0.0, row.right() - left - 12)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(palette["fg"]))
        title = painter.fontMetrics().elidedText(
            ps.entry_title(entry, number), Qt.ElideRight, int(width))
        painter.drawText(QRectF(left, row.top() + 12, width, 22), Qt.AlignVCenter | Qt.AlignLeft, title)
        meta_font = QFont(option.font)
        meta_font.setPointSizeF(max(8.0, meta_font.pointSizeF() - 1))
        painter.setFont(meta_font)
        if failed:
            painter.setPen(QColor(palette["on_error_container"]))
            meta = _tr_dialogs("Unavailable")
        else:
            painter.setPen(QColor(palette["muted"]))
            parts = [f"#{number}"]
            date = ps.date_display(ps.entry_date(entry))
            if date:
                parts.append(date)
            meta = "  ·  ".join(parts)
        painter.drawText(QRectF(left, row.top() + 36, width, 20), Qt.AlignVCenter | Qt.AlignLeft, meta)
        painter.restore()


class EntryView(QListView):
    """Click toggles; Shift+click extends from the last toggled row; Space toggles."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QListView.SingleSelection)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setEditTriggers(QListView.NoEditTriggers)
        self.setFrameShape(QListView.NoFrame)
        self.setProperty("role", "entries")
        self._anchor = -1

    def _source_row(self, index) -> int:
        model = self.model()
        return model.mapToSource(index).row() if isinstance(model, QSortFilterProxyModel) else index.row()

    def _view_row(self, source_row: int) -> int:
        """Row of `source_row` in the (possibly filtered) view, or -1 when hidden."""
        model = self.model()
        if not isinstance(model, QSortFilterProxyModel):
            return source_row
        mapped = model.mapFromSource(model.sourceModel().index(source_row, 0))
        return mapped.row() if mapped.isValid() else -1

    def toggle_index(self, index, extend: bool = False) -> None:
        model = self.model()
        source = model.sourceModel() if isinstance(model, QSortFilterProxyModel) else model
        row = self._source_row(index)
        target = not source.is_checked(row)
        # The anchor is a *source* row, so filtering or re-sorting the list
        # between two clicks cannot move it onto a different entry.
        anchor_view = self._view_row(self._anchor) if self._anchor >= 0 else -1
        if extend and anchor_view >= 0:
            a, b = sorted((anchor_view, index.row()))
            rows = [self._source_row(model.index(i, 0)) for i in range(a, b + 1)]
            target = source.is_checked(self._anchor)
            source.set_checked(rows, target)
        else:
            source.set_checked([row], target)
            self._anchor = row

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.button() == Qt.LeftButton:
            self.toggle_index(index, bool(event.modifiers() & Qt.ShiftModifier))
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Space and self.currentIndex().isValid():
            self.toggle_index(self.currentIndex(), bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# The picker
# ---------------------------------------------------------------------------

class PlaylistPicker(ExpressiveDialog):
    MODES = ("video", "selected", "range", "all")

    def __init__(self, title: str, total_entries: int, selected_title: str = "",
                 entries: Optional[list] = None, parent: Optional[QWidget] = None,
                 is_channel: bool = False, url: str = "", cookie_opts: Optional[dict] = None,
                 proxy: str = "", thumbnail_cache: Optional[ThumbnailCache] = None,
                 known_ids=(), known_urls=()):
        super().__init__(parent, tr("Download from playlist", "Dialogs"), width=780, icon="list-video")
        # Ids and normalised URLs already in the download history, so
        # "Select new only" can leave out what you've got.
        self._known_ids = set(known_ids or ())
        self._known_urls = set(known_urls or ())
        self.playlist_title = title
        self.total_entries = total_entries
        self._selected_title = selected_title or ""
        self._is_channel = is_channel
        self._channel_url = url
        self._cookie_opts = cookie_opts or {}
        self._current_tab = "videos"
        self._previous_tab = "videos"
        self._choice: dict = {}
        self._filters_ok = True
        self._finished = False                # set once the dialog is accepted or rejected

        self._owns_cache = thumbnail_cache is None            # a cache handed in is shared; only close our own
        self.cache = thumbnail_cache or ThumbnailCache(proxy, self)
        self.cache.updated.connect(lambda _u: self.list_view.viewport().update())
        self.model = EntryModel(entries or [], self)
        self.proxy = SearchProxy(self)
        self.proxy.setSourceModel(self.model)
        self.model.selectionChanged.connect(self._refresh_summary)

        body = self.body_layout
        self.subtitle = QLabel(f"{title}  ·  " + tr("{n} videos", "Dialogs").format(n=len(self.model.entries)))
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setProperty("role", "muted")
        self.subtitle.setWordWrap(True)
        body.addWidget(self.subtitle)

        self.channel_tabs: Optional[Segmented] = None
        if is_channel:
            self.channel_tabs = Segmented([
                ("videos", _tr_dialogs("Videos")), ("shorts", _tr_dialogs("Shorts")), ("streams", _tr_dialogs("Live")),
            ], value="videos")
            self.channel_tabs.valueChanged.connect(self._switch_channel_tab)
            body.addWidget(self.channel_tabs, 0, Qt.AlignLeft)

        self.scope = Segmented([
            ("video", _tr_dialogs("This video")), ("selected", _tr_dialogs("Pick videos")),
            ("range", _tr_dialogs("Range")), ("all", _tr_dialogs("Everything")),
        ], value="selected")
        self.scope.valueChanged.connect(self._on_scope)
        body.addWidget(self.scope, 0, Qt.AlignLeft)

        self.stack = FadeStack()
        body.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_video_page())
        self.stack.addWidget(self._build_selected_page())
        self.stack.addWidget(self._build_range_page())
        self.stack.addWidget(self._build_all_page())

        self.options_row = QHBoxLayout()
        self.options_row.setSpacing(12)
        self.template_field = TextField(_tr_dialogs("Filename template (optional)"), icon="pencil", clearable=True)
        self.options_row.addWidget(self.template_field, 1)
        self.reverse_label = QLabel(_tr_dialogs("Newest last"))
        self.reverse_label.setProperty("role", "muted")
        self.reverse_switch = Switch(False)
        self.reverse_switch.setToolTip(_tr_dialogs(
            "Download in reverse order. Useful for channels where the newest videos appear last."))
        self.options_row.addWidget(self.reverse_label)
        self.options_row.addWidget(self.reverse_switch)
        body.addLayout(self.options_row)

        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setProperty("role", "muted")
        body.addWidget(self.summary)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setProperty("role", "error")
        self.error_label.setVisible(False)
        body.addWidget(self.error_label)

        self.save_button = ui_kit.IconPushButton(_tr_dialogs("Save…"), "save", "text")
        self.save_button.clicked.connect(self._save_configuration)
        self.load_button = ui_kit.IconPushButton(_tr_dialogs("Load…"), "folder-open", "text")
        self.load_button.clicked.connect(self._load_configuration)
        self.footer_layout.insertWidget(0, self.save_button)
        self.footer_layout.insertWidget(1, self.load_button)
        self.cancel_button = self.add_button(_tr_dialogs("Cancel"), "text", role="reject")
        self.continue_button = self.add_button(_tr_dialogs("Download"), "accent", default=True)
        self.continue_button.clicked.connect(self._accept_choice)

        self._initial_mode()
        self._refresh_summary()

    # -- pages --------------------------------------------------------------------

    def _build_video_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        self.video_label = QLabel(
            _tr_dialogs("Download only: {title}").format(
                title=self._selected_title or _tr_dialogs("not identified in playlist")))
        self.video_label.setWordWrap(True)
        self.video_label.setTextFormat(Qt.PlainText)
        lay.addWidget(self.video_label)
        hint = QLabel(_tr_dialogs("The rest of the playlist is left alone."))
        hint.setProperty("role", "muted")
        lay.addWidget(hint)
        lay.addStretch(1)
        return page

    def _build_selected_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.search = TextField(_tr_dialogs("Search titles"), icon="search", clearable=True)
        self.search.textChanged.connect(self._on_filters_changed)
        top.addWidget(self.search, 1)
        self.filters_button = ui_kit.IconPushButton(_tr_dialogs("Filters"), "filter", "tonal")
        self.filters_button.setCheckable(True)
        self.filters_button.toggled.connect(self._toggle_filters)
        top.addWidget(self.filters_button)
        lay.addLayout(top)

        self.filters_panel = QWidget()
        grid = QHBoxLayout(self.filters_panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self.date_from = TextField(_tr_dialogs("From date"))
        self.date_to = TextField(_tr_dialogs("To date"))
        self.duration_min = TextField(_tr_dialogs("Min seconds"))
        self.duration_max = TextField(_tr_dialogs("Max seconds"))
        self.index_from = TextField(_tr_dialogs("From #"))
        self.index_to = TextField(_tr_dialogs("To #"))
        for field in (self.date_from, self.date_to, self.duration_min,
                      self.duration_max, self.index_from, self.index_to):
            field.textChanged.connect(self._on_filters_changed)
            grid.addWidget(field)
        for field, tip in ((self.date_from, "YYYY-MM-DD"), (self.date_to, "YYYY-MM-DD")):
            field.setToolTip(_tr_dialogs("Format: {f}").format(f=tip))
        self.filters_panel.setVisible(False)
        lay.addWidget(self.filters_panel)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.select_visible_button = QPushButton(_tr_dialogs("Select shown"))
        self.select_visible_button.setProperty("variant", "tonal")
        self.select_visible_button.clicked.connect(lambda: self.model.set_checked(self.proxy.source_rows(), True))
        self.clear_button = QPushButton(_tr_dialogs("Clear"))
        self.clear_button.setProperty("variant", "text")
        self.clear_button.clicked.connect(lambda: self.model.set_checked(self.model.checked_rows(), False))
        self.invert_button = QPushButton(_tr_dialogs("Invert"))
        self.invert_button.setProperty("variant", "text")
        self.invert_button.clicked.connect(lambda: self.model.invert(self.proxy.source_rows()))
        self.failed_button = QPushButton(_tr_dialogs("Select unavailable"))
        self.failed_button.setProperty("variant", "text")
        self.failed_button.clicked.connect(
            lambda: self.model.set_checked(ps.failed_indexes(self.model.entries), True))
        self.new_only_button = QPushButton(_tr_dialogs("Select new only"))
        self.new_only_button.setProperty("variant", "text")
        self.new_only_button.clicked.connect(self._select_new_only)
        for b in (self.select_visible_button, self.clear_button, self.invert_button,
                  self.failed_button, self.new_only_button):
            actions.addWidget(b)
        actions.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setProperty("role", "muted")
        actions.addWidget(self.count_label)
        lay.addLayout(actions)

        self.list_view = EntryView()
        self.list_view.setModel(self.proxy)
        self.list_view.setItemDelegate(EntryDelegate(self.cache, self.list_view))
        self.list_view.setMinimumHeight(250)
        lay.addWidget(self.list_view, 1)
        self.model.modelReset.connect(self._refresh_new_only_button)
        self._refresh_new_only_button()
        return page

    def _downloaded_rows(self) -> List[int]:
        return ps.downloaded_indexes(self.model.entries, self._known_ids, self._known_urls)

    def _select_new_only(self) -> None:
        """Tick every shown entry that is not already in the history."""
        have = set(self._downloaded_rows())
        rows = [r for r in self.proxy.source_rows() if r not in have]
        self.model.set_checked(self.model.checked_rows(), False)
        self.model.set_checked(rows, True)

    def _refresh_new_only_button(self) -> None:
        have = len(self._downloaded_rows())
        self.new_only_button.setEnabled(have > 0)
        self.new_only_button.setToolTip(
            _tr_dialogs("{n} of these are already in your download history.").format(n=have)
            if have else _tr_dialogs("Nothing here is in your download history yet.")
        )

    def _build_range_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 12, 0, 0)
        lay = QHBoxLayout()
        total = max(1, self.total_entries)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, total)
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, total)
        self.end_spin.setValue(total)
        self.start_spin.valueChanged.connect(self._refresh_summary)
        self.end_spin.valueChanged.connect(self._refresh_summary)
        lay.addWidget(QLabel(_tr_dialogs("From video")))
        lay.addWidget(self.start_spin)
        lay.addWidget(QLabel(_tr_dialogs("to")))
        lay.addWidget(self.end_spin)
        lay.addStretch(1)
        outer.addLayout(lay)
        outer.addStretch(1)
        return page

    def _build_all_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        self.all_label = QLabel("")
        self.all_label.setTextFormat(Qt.PlainText)
        self.all_label.setWordWrap(True)
        lay.addWidget(self.all_label)
        lay.addStretch(1)
        return page

    # -- mode ---------------------------------------------------------------------

    def _initial_mode(self) -> None:
        has_video = bool(self._selected_title)
        self.scope.setValueEnabled("video", has_video)
        self._set_mode("video" if has_video else "selected")

    def mode(self) -> str:
        return self.scope.value()

    def _set_mode(self, mode: str) -> None:
        self.scope.setValue(mode, emit=False)
        self._on_scope(mode)

    def _on_scope(self, mode) -> None:
        self.stack.setCurrentIndex(self.MODES.index(mode))
        reversible = mode in ("all", "range")
        self.reverse_switch.setEnabled(reversible)
        self.reverse_label.setEnabled(reversible)
        self.error_label.setVisible(False)
        self._refresh_summary()

    # -- filters ------------------------------------------------------------------

    def _toggle_filters(self, shown: bool) -> None:
        self.filters_panel.setVisible(shown)

    def current_filters(self) -> "ps.PlaylistFilters":
        return ps.PlaylistFilters(
            title=self.search.text(), date_from=self.date_from.text(), date_to=self.date_to.text(),
            duration_min=self.duration_min.text(), duration_max=self.duration_max.text(),
            index_from=self.index_from.text(), index_to=self.index_to.text(),
        )

    def _on_filters_changed(self, *_args) -> None:
        filters = self.current_filters()
        try:
            ps.validate_filters(filters, len(self.model.entries))
        except ValueError as error:
            self._filters_ok = False
            self.error_label.setText(str(error))
            self.error_label.setVisible(True)
            return
        self._filters_ok = True
        self.error_label.setVisible(False)
        self.proxy.set_needle("")
        if filters.is_empty():
            self.proxy.set_allowed(None)
        else:
            self.proxy.set_allowed(ps.matching_indexes(self.model.entries, filters))
        self._refresh_summary()

    # -- summary ------------------------------------------------------------------

    def _refresh_summary(self, *_args) -> None:
        mode = self.scope.value()
        entries = self.model.entries
        total = len(entries)
        if mode == "video":
            self.summary.setText(self._selected_title or _tr_dialogs("not identified in playlist"))
        elif mode == "selected":
            rows = self.model.checked_rows()
            info = ps.summarize(entries, rows)
            text = tr("{n} of {total} selected", "Dialogs").format(n=len(rows), total=total)
            if rows and info["selected_seconds"]:
                text += "  ·  " + ps.long_duration_text(info["selected_seconds"])
            self.summary.setText(text)
            self.count_label.setText(tr("{shown} shown", "Dialogs").format(shown=self.proxy.rowCount()))
        elif mode == "range":
            start, end = self.start_spin.value(), self.end_spin.value()
            if end < start:
                self.summary.setText(_tr_dialogs("The first index must not exceed the last index."))
            else:
                sub = entries[start - 1:end]
                info = ps.summarize(sub, [])
                text = tr("{n} videos", "Dialogs").format(n=end - start + 1)
                if info["total_seconds"]:
                    text += "  ·  " + ps.long_duration_text(info["total_seconds"])
                self.summary.setText(text)
        else:
            info = ps.summarize(entries, [])
            text = tr("{n} videos", "Dialogs").format(n=total)
            if info["total_seconds"]:
                text += "  ·  " + ps.long_duration_text(info["total_seconds"])
            self.summary.setText(text)
            self.all_label.setText(_tr_dialogs("Download the whole list: ") + text)
        self.continue_button.setEnabled(self._has_valid_choice())

    def _has_valid_choice(self) -> bool:
        mode = self.scope.value()
        if mode == "selected":
            return bool(self.model.checked_rows())
        if mode == "range":
            return self.end_spin.value() >= self.start_spin.value()
        if mode == "video":
            return bool(self._selected_title)
        return self.total_entries > 0 or bool(self.model.entries)

    # -- result -------------------------------------------------------------------

    def choice(self) -> dict:
        return dict(self._choice)

    def _accept_choice(self) -> None:
        try:
            self._choice = ps.build_choice(
                self.scope.value(), total=self.total_entries or len(self.model.entries),
                selected_entries=self.model.checked_entries(),
                start=self.start_spin.value(), end=self.end_spin.value(),
                naming_template=self.template_field.text(),
                reverse_order=self.reverse_switch.isChecked(),
            )
        except ValueError as error:
            self.error_label.setText(str(error))
            self.error_label.setVisible(True)
            return
        self._finished = True
        if self._owns_cache:
            self.cache.close()
        self.accept()

    def reject(self) -> None:  # noqa: D401
        self._finished = True
        if self._owns_cache:
            self.cache.close()
        super().reject()

    # -- channel tabs -------------------------------------------------------------

    def _switch_channel_tab(self, tab_id: str) -> None:
        if tab_id == self._current_tab or not self._channel_url:
            return
        self._previous_tab = self._current_tab
        self._current_tab = tab_id
        self._set_loading(True)
        from core.utils import build_channel_tab_url
        tab_url = build_channel_tab_url(self._channel_url, tab_id)

        def revert(message: str) -> None:
            if self._finished:
                return
            self._set_loading(False)
            QMessageBox.warning(self, _tr_dialogs("Channel tab load failed"), message or _tr_dialogs("Unknown error"))
            self._current_tab = self._previous_tab
            if self.channel_tabs is not None:
                self.channel_tabs.setValue(self._previous_tab, emit=False)

        def on_done(result) -> None:
            if self._finished:
                return
            if not result.get("valid"):
                revert(result.get("error") or "")
                return
            self._set_loading(False)
            self._apply_new_entries(result.get("entries") or [])

        _run_background(_check_link, tab_url, self._cookie_opts, on_done=on_done, on_error=revert)

    def _set_loading(self, loading: bool) -> None:
        if self.channel_tabs is not None:
            self.channel_tabs.setEnabled(not loading)
        self.list_view.setEnabled(not loading)
        if loading:
            self.summary.setText(_tr_dialogs("Loading..."))
            self.continue_button.setEnabled(False)
        else:
            self._refresh_summary()

    def _apply_new_entries(self, entries: list) -> None:
        self.model.set_entries(entries)
        self.list_view._anchor = -1             # the old anchor row is a different video now
        self._on_filters_changed()
        self.subtitle.setText(f"{self.playlist_title}  ·  " + tr("{n} videos", "Dialogs").format(n=len(entries)))
        self.total_entries = len(entries)
        self.start_spin.setRange(1, max(1, len(entries)))
        self.end_spin.setRange(1, max(1, len(entries)))
        self.end_spin.setValue(max(1, len(entries)))
        in_tab = any((e.get("title") or e.get("id") or "") == self._selected_title for e in entries)
        if self._selected_title and not in_tab:
            self.scope.setValueEnabled("video", False)
            if self.scope.value() == "video":
                self._set_mode("all")
        self._refresh_summary()

    # -- saved configurations -----------------------------------------------------

    def configuration_data(self) -> dict:
        return ps.build_config(
            playlist_title=self.playlist_title, mode=self.scope.value(),
            range_start=self.start_spin.value(), range_end=self.end_spin.value(),
            selected_keys=self.model.checked_keys(),
            texts={
                "title_filter": self.search.text(), "date_from": self.date_from.text(),
                "date_to": self.date_to.text(), "duration_min": self.duration_min.text(),
                "duration_max": self.duration_max.text(), "index_from": self.index_from.text(),
                "index_to": self.index_to.text(), "naming_template": self.template_field.text(),
            },
            reverse_order=self.reverse_switch.isChecked(),
        )

    def apply_configuration(self, config) -> None:
        parsed = ps.parse_config(config, self.total_entries)
        texts = parsed["texts"]
        for key, field in (
            ("title_filter", self.search), ("date_from", self.date_from), ("date_to", self.date_to),
            ("duration_min", self.duration_min), ("duration_max", self.duration_max),
            ("index_from", self.index_from), ("index_to", self.index_to),
            ("naming_template", self.template_field),
        ):
            field.setText(texts[key])
        self.reverse_switch.setChecked(parsed["reverse_order"])
        self.model.check_keys(parsed["selected_keys"])
        self.start_spin.setValue(parsed["range_start"])
        self.end_spin.setValue(parsed["range_end"])
        mode = parsed["mode"]
        if mode and not (mode == "video" and not self._selected_title):
            self._set_mode(mode)
        self._on_filters_changed()

    def _save_configuration(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, _tr_dialogs("Save playlist configuration"), "", _tr_dialogs("Playlist configuration (*.json)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(self.configuration_data(), handle, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(self, _tr_dialogs("Save playlist configuration"), str(error))

    def _load_configuration(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, _tr_dialogs("Load playlist configuration"), "", _tr_dialogs("Playlist configuration (*.json)"))
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                config = json.load(handle)
            saved = config.get("playlist_title", "") if isinstance(config, dict) else ""
            if isinstance(saved, str) and saved and saved != self.playlist_title:
                reply = QMessageBox.question(
                    self, _tr_dialogs("Different playlist"),
                    tr("This configuration was saved for '{saved}', but the current playlist is "
                       "'{current}'. Apply its filters and filename template anyway?", "Dialogs"
                       ).format(saved=saved, current=self.playlist_title),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if reply != QMessageBox.Yes:
                    return
            self.apply_configuration(config)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(self, _tr_dialogs("Load playlist configuration"), str(error))

# ============================================================================
# video_tab - One tab in the per-URL QTabWidget: shows the link-check result, lets
# ============================================================================


class VideoTabWidget(QWidget):
    # Emitted whenever the user changes the quality/format selection,
    # so the owner can refresh the size estimate (mirrors the old
    # quality_combo <<ComboboxSelected>> binding).
    quality_selected = Signal()

    def __init__(self, url: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.url = url
        self.label_prefix = "Video"
        self.check_result: Optional[dict] = None
        self.video_format_map: dict = {}
        self.audio_format_map: dict = {}
        self.preset_format_selector: Optional[str] = None
        self.video_bitrate_limit: Optional[int] = None
        # Logical (not rendered) state: True iff the Simple-mode FPS/codec
        # filter row should contribute to the format selector. Tracked
        # explicitly because isVisible() is False for any widget that
        # isn't on screen - and as of Phase 3, the row is never shown
        # inline at all, so it must be tracked as pure state.
        self._filters_active: bool = False

        layout = QVBoxLayout(self)

        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setFixedHeight(150)
        layout.addWidget(self.info_text)

        controls = QHBoxLayout()
        self.quality_label = QLabel(tr("Quality:", "VideoTab"))
        controls.addWidget(self.quality_label)
        self.quality_combo = QComboBox()
        self.quality_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        controls.addWidget(self.quality_combo, 1)
        layout.addLayout(controls)

        # Friendly Simple-mode filters (FPS/video-codec/audio-codec).
        # Phase 3: this row is NOT shown inline anymore (FormatDialog is
        # the one place to set these); the combos are still populated so
        # FormatDialog's own copies have the current video's available
        # values to offer, and friendly_filters() still reads them so a
        # value set via FormatDialog still reaches the yt-dlp selector.
        filter_row = QHBoxLayout()
        self.fps_label = QLabel(tr("FPS:", "VideoTab"))
        filter_row.addWidget(self.fps_label)
        self.fps_combo = QComboBox()
        self.fps_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.fps_combo)
        self.vcodec_label = QLabel(tr("Video codec:", "VideoTab"))
        filter_row.addWidget(self.vcodec_label)
        self.vcodec_combo = QComboBox()
        self.vcodec_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.vcodec_combo)
        self.acodec_label = QLabel(tr("Audio codec:", "VideoTab"))
        filter_row.addWidget(self.acodec_label)
        self.acodec_combo = QComboBox()
        self.acodec_combo.currentTextChanged.connect(lambda *_: self.quality_selected.emit())
        filter_row.addWidget(self.acodec_combo)
        filter_row.addStretch(1)
        self.filter_row_widget = QWidget()
        self.filter_row_widget.setLayout(filter_row)
        self.filter_row_widget.setVisible(False)
        layout.addWidget(self.filter_row_widget)

        self.size_label = _muted(tr("Estimated size: -", "VideoTab"))
        layout.addWidget(self.size_label)

        # Advanced-mode power-user row: a real Format Explorer and a
        # free-text yt-dlp format selector. Both write into the same
        # self.preset_format_selector a Quick Preset already uses
        # (apply_preset_format_selector), so main.py's enqueue code
        # needs no changes to support either. Hidden now that this
        # widget has no visible surface, but kept for state round-trip.
        advanced_row = QHBoxLayout()
        self.explore_formats_btn = QPushButton(tr("Explore Formats...", "VideoTab"))
        self.explore_formats_btn.setVisible(False)
        self.explore_formats_btn.clicked.connect(self._open_format_explorer)
        advanced_row.addWidget(self.explore_formats_btn)
        self.custom_selector_label = QLabel(tr("Custom selector:", "VideoTab"))
        self.custom_selector_label.setVisible(False)
        advanced_row.addWidget(self.custom_selector_label)
        self.custom_selector_edit = QLineEdit()
        self.custom_selector_edit.setPlaceholderText(tr("e.g. bestvideo+bestaudio/best", "VideoTab"))
        self.custom_selector_edit.setToolTip(tr(
            "A raw yt-dlp format selector, applied instead of everything else above. "
            "Leave blank to go back to the normal quality controls.", "VideoTab",
        ))
        self.custom_selector_edit.setVisible(False)
        self.custom_selector_edit.editingFinished.connect(self._on_custom_selector_edited)
        advanced_row.addWidget(self.custom_selector_edit, 1)
        self.advanced_row_widget = QWidget()
        self.advanced_row_widget.setLayout(advanced_row)
        self.advanced_row_widget.setVisible(False)
        layout.addWidget(self.advanced_row_widget)

        self.playlist_scope_label = _muted("")
        self.playlist_scope_label.setVisible(False)
        layout.addWidget(self.playlist_scope_label)

        layout.addStretch(1)

    # ------------------------------------------------------------------
    # Check lifecycle
    # ------------------------------------------------------------------

    def set_checking(self) -> None:
        self.info_text.setPlainText(tr("Checking link...", "VideoTab"))

    def set_result(self, result: dict) -> None:
        self.check_result = result
        if not result.get("valid"):
            error_message = result.get("error", "")
            title, suggestion = translated_error_text(categorize_error(error_message))
            self.info_text.setPlainText(
                f"{tr('Could not read this link', 'VideoTab')}\n\n"
                f"{title}\n{suggestion}\n\n"
                f"{tr('Details:', 'VideoTab')}\n{error_message}"
            )
            self.playlist_scope_label.setVisible(False)
            return

        # Every key accessed below is always present on a real
        # check_link_status result. `.get()` defaults keep a partial
        # result (tests, a hand-built dict, a check that aborts before
        # the sample extract) from crashing the entire Download page,
        # and render identically for real results because the keys
        # exist with real values in that path.
        info = result.get("info") or {}
        lines = []
        lines.append(f"Type: {result.get('url_type', 'video')}")
        if result.get("is_playlist"):
            lines.append(f"Playlist: {info.get('title', 'Unknown')}")
            lines.append(f"Uploader: {info.get('uploader', 'Unknown')}")
            lines.append(f"Playlist ID: {result.get('playlist_id') or 'Unknown'}")
            lines.append(f"Website: {result.get('website') or 'Unknown'}")
            lines.append(f"Videos in playlist: {result.get('playlist_count', 0)}")
            if result.get("total_duration"):
                lines.append(f"Total duration: {format_duration(result['total_duration'])}")
            if result.get("first_titles"):
                lines.append("First videos:")
                for title in result["first_titles"]:
                    lines.append(f"  \u2022 {title}")
            self.playlist_scope_label.setText(tr(
                "Choose the selected video, a range, or the entire playlist when you add it to Queue.",
                "VideoTab",
            ))
            self.playlist_scope_label.setVisible(True)
        else:
            lines.append(f"Title: {info.get('title', 'Unknown')}")
            lines.append(f"Uploader: {info.get('uploader', 'Unknown')}")
            lines.append(f"Duration: {info.get('duration_string') or format_duration(info.get('duration'))}")
            lines.append(f"Views: {format_count(info.get('view_count'))}")
            # M-follow-up: `check_link_status` always sets these keys,
            # but a synthetic result dict (tests, a future caller that
            # builds a result by hand, a check that aborts before the
            # sample extract) doesn't have to. Direct `[...]` access
            # here used to crash the entire Download page on a minimal
            # dict; `.get()` degrades gracefully - format_count(None)
            # and format_upload_date(None) both return "Unknown", so
            # the display is identical for real results.
            lines.append(f"Likes: {format_count(result.get('like_count'))}")
            lines.append(f"Upload date: {format_upload_date(result.get('upload_date'))}")
            lines.append(f"Video ID: {result.get('video_id') or 'Unknown'}")
            lines.append(f"Website: {result.get('website') or 'Unknown'}")
            # Item 18: hint the chapter count if present so the user
            # knows to look at the Chapters tab in Link Info.
            _chapters = info.get("chapters") or []
            if _chapters:
                lines.append(f"Chapters: {len(_chapters)}")
            self.playlist_scope_label.setVisible(False)

        if result.get("resolutions"):
            lines.append(f"Available resolutions: {', '.join(f'{r}p' for r in result['resolutions'])}")
        if result.get("audio_formats"):
            lines.append(
                "Available audio qualities: "
                + ", ".join(audio_label(f) for f in result["audio_formats"])
            )

        self.info_text.setPlainText("\n".join(lines))

    def relabel(self, tab_widget, index: int) -> None:
        """Update this tab's label in the owning QTabWidget to
        "Video N" or "Video N: <short title>" once a title is known."""
        self.label_prefix = f"Video {index}"
        suffix = ""
        if self.check_result and self.check_result.get("valid"):
            title = (self.check_result.get("info") or {}).get("title") or ""
            if title:
                suffix = f": {title[:18]}" + ("..." if len(title) > 18 else "")
        idx = tab_widget.indexOf(self)
        if idx != -1:
            tab_widget.setTabText(idx, f"{self.label_prefix}{suffix}")

    # ------------------------------------------------------------------
    # Quality options
    # ------------------------------------------------------------------

    def has_friendly_filters(self) -> bool:
        """True when the FPS/codec combos hold this video's format data.

        Phase 3: used by FormatDialog to decide whether to show its own
        copies of those controls. Independent of the inline row's
        visibility - that row is now never shown (FormatDialog is the
        one place to set them), but the combos are still populated so
        the dialog has values to display."""
        return self._filters_active

    def refresh_quality_options(self, media_type: str, advanced_formats: bool, preferred_quality: str) -> None:
        if not self.check_result or not self.check_result.get("valid"):
            return
        result = self.check_result
        combo = self.quality_combo
        current = combo.currentText()

        # Phase 3: the advanced row is not shown inline either - it's the
        # state holder for preset_format_selector / custom_selector_edit,
        # which FormatDialog and the Format Explorer write to.
        self.advanced_row_widget.setVisible(False)

        # Whether the FPS/codec combos should contribute to the format
        # selector, and whether FormatDialog should show its own copies.
        # This is a logical flag, not a visibility flag, so it stays
        # meaningful even though the row itself is never painted.
        show_filters = media_type == "video" and not advanced_formats
        self._filters_active = show_filters
        self.filter_row_widget.setVisible(False)
        if show_filters:
            self._populate_friendly_filters(result.get("formats") or [])

        combo.blockSignals(True)
        try:
            if media_type == "video":
                if advanced_formats:
                    self.quality_label.setText(tr("Format:", "VideoTab"))
                    self.video_format_map = build_video_format_map(result.get("formats") or [])
                    values = list(self.video_format_map.keys()) or ["Best"]
                    combo.clear()
                    combo.addItems(values)
                    if current not in values:
                        combo.setCurrentIndex(0)
                    else:
                        combo.setCurrentText(current)
                else:
                    self.quality_label.setText(tr("Resolution:", "VideoTab"))
                    values = ["Best"] + [
                        f"{r}p" for r in (result.get("resolutions") or [])
                    ]
                    combo.clear()
                    combo.addItems(values)
                    if current not in values:
                        combo.setCurrentText(pick_quality_for_target(values, preferred_quality))
                    else:
                        combo.setCurrentText(current)
                    self.video_format_map = {}
                self.audio_format_map = {}
            else:
                self.quality_label.setText(tr("Audio quality:", "VideoTab"))
                self.audio_format_map = build_audio_format_map(
                    result.get("audio_formats") or []
                )
                self.video_format_map = {}
                values = list(self.audio_format_map.keys()) or ["Best available"]
                combo.clear()
                combo.addItems(values)
                if current not in values:
                    combo.setCurrentIndex(0)
                else:
                    combo.setCurrentText(current)
        finally:
            combo.blockSignals(False)

        self.update_size_estimate(media_type, advanced_formats)

    def apply_preferred_quality(self, media_type: str, advanced_formats: bool, target: str) -> bool:
        """Returns True if applied (mirrors the "applied N videos" count
        the old _apply_preferred_quality_to_all logged)."""
        if advanced_formats or media_type != "video":
            return False
        if not self.check_result or not self.check_result.get("valid"):
            return False
        values = ["Best"] + [
            f"{r}p" for r in (self.check_result.get("resolutions") or [])
        ]
        self.quality_combo.blockSignals(True)
        self.quality_combo.setCurrentText(pick_quality_for_target(values, target))
        self.quality_combo.blockSignals(False)
        self.update_size_estimate(media_type, advanced_formats)
        return True

    def apply_preset_format_selector(self, selector: Optional[str]) -> bool:
        """Store a raw format-selector override for this tab (from a
        Quick Preset, the Format Explorer, or the custom-selector box),
        used in place of whatever the dropdown says when options are
        built for the queue. Returns True if this tab had a valid check
        result to apply to."""
        self._sync_custom_selector_text(selector)
        if not self.check_result or not self.check_result.get("valid"):
            self.preset_format_selector = selector  # applies once the check finishes
            return False
        self.preset_format_selector = selector
        return True

    def _sync_custom_selector_text(self, selector: Optional[str]) -> None:
        """Keeps the visible text box in sync when preset_format_selector
        is set some other way (a Quick Preset, the Format Explorer) -
        otherwise picking a preset from the menu would silently leave
        the text box showing something stale or blank while a different
        selector is actually active underneath it."""
        self.custom_selector_edit.blockSignals(True)
        self.custom_selector_edit.setText(selector or "")
        self.custom_selector_edit.blockSignals(False)

    def _on_custom_selector_edited(self) -> None:
        text = self.custom_selector_edit.text().strip()
        self.preset_format_selector = text or None

    def _populate_friendly_filters(self, formats: list) -> None:
        """Fills the FPS/video-codec/audio-codec combos with only the
        values actually present in this video's formats (plus "Any"),
        preserving each combo's current selection if it's still valid
        after a re-check (e.g. the person re-analyzed the same URL)."""
        any_label = tr("Any", "VideoTab")
        for combo, values in (
            (self.fps_combo, [str(v) for v in available_fps_values(formats)]),
            (self.vcodec_combo, available_vcodec_labels(formats)),
            (self.acodec_combo, available_acodec_labels(formats)),
        ):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(any_label)
            combo.addItems(values)
            combo.setCurrentText(current if current in values else any_label)
            combo.blockSignals(False)

    def friendly_filters(self) -> tuple:
        """(fps, vcodec_label, acodec_label) from the friendly filter
        combos, each None when left at "Any" - fed into
        utils.video_format_selector() to build the actual yt-dlp format
        string. Returns all-None when the row isn't active for this tab
        (audio downloads, or Advanced mode active) so a stale filter
        picked earlier in a different mode can't leak into the selector.

        Uses self._filters_active (logical state set by
        refresh_quality_options) rather than isVisible(), because
        isVisible() is False now that the row is never shown inline -
        which would silently drop every FPS/codec filter set via
        FormatDialog."""
        if not self._filters_active:
            return None, None, None
        any_label = tr("Any", "VideoTab")

        def value(combo: QComboBox):
            text = combo.currentText()
            return None if text == any_label or not text else text

        fps_text = value(self.fps_combo)
        return (int(fps_text) if fps_text else None), value(self.vcodec_combo), value(self.acodec_combo)

    def _open_format_explorer(self) -> None:
        if not self.check_result or not self.check_result.get("valid"):
            return
        from dialogs import FormatExplorerDialog
        dlg = FormatExplorerDialog(self.check_result.get("formats") or [], self)
        if dlg.exec() and dlg.chosen_selector():
            self.apply_preset_format_selector(dlg.chosen_selector())

    def estimate_size_bytes(self, media_type: str, advanced_formats: bool) -> Optional[int]:
        """Raw byte estimate matching what update_size_estimate renders.

        Single source of truth for the estimate: the size label and the
        queue item's estimated_size_bytes (used by the queue-wide
        "N GB left" total) both read from here. Before this, the
        branch logic was written twice and could drift apart - a change
        to one call site would have made the label disagree with the
        queue figure."""
        if not self.check_result or not self.check_result.get("valid"):
            return None
        result = self.check_result
        formats = result.get("formats") or []

        if media_type == "video":
            if advanced_formats and self.video_format_map:
                info = self.video_format_map.get(self.quality_combo.currentText())
                if info is None:
                    return None
                size = info.get("filesize") or info.get("filesize_approx") or 0
                if info.get("needs_audio"):
                    best_audio = max(
                        (f.get("filesize") or f.get("filesize_approx") or 0
                         for f in result.get("audio_formats") or []),
                        default=0,
                    )
                    size += best_audio
                return size or None
            return estimate_video_size(formats, self.quality_combo.currentText())

        fmt_id = self.audio_format_map.get(self.quality_combo.currentText())
        chosen = next(
            (f for f in (result.get("audio_formats") or [])
             if f.get("format_id") == fmt_id),
            None,
        )
        return (chosen.get("filesize") or chosen.get("filesize_approx")) if chosen else None

    def update_size_estimate(self, media_type: str, advanced_formats: bool) -> None:
        """Render the byte estimate returned by estimate_size_bytes
        into size_label. Kept as a separate method because it's called
        on every combo change and has no useful return value - the
        enqueue paths call estimate_size_bytes directly."""
        if not self.check_result or not self.check_result.get("valid"):
            return
        size = self.estimate_size_bytes(media_type, advanced_formats)
        self.size_label.setText(tr("Estimated size: {size}", "VideoTab").format(size=format_size(size)))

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

    def __init__(self, url: str, result: dict, parent: Optional[QWidget] = None):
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
                self._build_chapters_tab(), tr("Chapters", "LinkInfoDialog"),
            )

        layout.addWidget(self.tabs, 1)

    def _build_formats_tab(self) -> QWidget:
        table = QTableWidget(len(self._rows), 9)
        table.setHorizontalHeaderLabels([
            tr("ID", "LinkInfoDialog"),
            tr("Type", "LinkInfoDialog"),
            tr("Resolution", "LinkInfoDialog"),
            tr("FPS", "LinkInfoDialog"),
            tr("Video codec", "LinkInfoDialog"),
            tr("Audio codec", "LinkInfoDialog"),
            tr("Bitrate", "LinkInfoDialog"),
            tr("Size", "LinkInfoDialog"),
            tr("Container", "LinkInfoDialog"),
        ])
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
                row["container"] + ("  ·  HDR" if row.get("hdr") else ""),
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
        host_layout.addWidget(_muted(tr(
            "Every format yt-dlp reported for this link. Hover a row for "
            "the raw codec string.", "LinkInfoDialog",
        )))
        host_layout.addWidget(table, 1)
        return host

    def _build_audio_tab(self) -> QWidget:
        audio_formats = self.result.get("audio_formats") or []
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)

        if not audio_formats:
            host_layout.addWidget(_muted(tr(
                "This extractor didn't report any standalone audio streams.",
                "LinkInfoDialog",
            )))
            return host

        host_layout.addWidget(_muted(tr(
            "The standalone audio streams the site offers. In a "
            "video+audio download the app picks the best available one "
            "automatically.", "LinkInfoDialog",
        )))

        table = QTableWidget(len(audio_formats), 6)
        table.setHorizontalHeaderLabels([
            tr("Format ID", "LinkInfoDialog"),
            tr("Codec", "LinkInfoDialog"),
            tr("Bitrate", "LinkInfoDialog"),
            tr("Sample rate", "LinkInfoDialog"),
            tr("Channels", "LinkInfoDialog"),
            tr("Size", "LinkInfoDialog"),
        ])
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
                "aac": "AAC", "opus": "Opus", "vorbis": "Vorbis",
                "mp3": "MP3", "flac": "FLAC", "wav": "WAV",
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
            host_layout.addWidget(_muted(tr(
                "No subtitle tracks reported for this link.",
                "LinkInfoDialog",
            )))
            return host

        host_layout.addWidget(_muted(tr(
            "Subtitle languages the extractor offers, including "
            "auto-generated captions. Pick the ones you want in Advanced "
            "options.", "LinkInfoDialog",
        )))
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
            host_layout.addWidget(_muted(tr(
                "This link has no chapter markers.",
                "LinkInfoDialog",
            )))
            return host

        host_layout.addWidget(_muted(tr(
            "Chapter markers reported by the extractor. Enable "
            "\u201cSplit into separate files by chapter\u201d in "
            "Advanced options to produce one file per chapter.",
            "LinkInfoDialog",
        )))

        table = QTableWidget(len(chapters), 4)
        table.setHorizontalHeaderLabels([
            tr("#", "LinkInfoDialog"),
            tr("Title", "LinkInfoDialog"),
            tr("Start", "LinkInfoDialog"),
            tr("Duration", "LinkInfoDialog"),
        ])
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
                "(untitled)", "LinkInfoDialog",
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
        copy_btn.setToolTip(tr(
            "Copy every format as a plain-text table for pasting elsewhere.",
            "LinkInfoDialog",
        ))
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
            header = ["ID", "Type", "Resolution", "FPS", "Vcodec",
                      "Acodec", "Bitrate", "Size", "Container"]
            cell_rows = []
            for row in self._rows:
                cell_rows.append([
                    row["format_id"],
                    {"video_audio": "V+A", "video": "V", "audio": "A"}.get(row["type"], str(row["type"])),
                    row["resolution"], row["fps_label"], row["vcodec"],
                    row["acodec"], row["bitrate_label"], row["size"],
                    row["container"],
                ])
            widths = [
                max(len(header[i]), *(len(str(r[i])) for r in cell_rows))
                for i in range(len(header))
            ]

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
                lines.append(
                    f"  {fmt.get('format_id','')}  {fmt.get('acodec','')}  {abr_text}"
                )

        langs = self.result.get("subtitle_langs") or []
        if langs:
            lines.append("")
            lines.append("Subtitle languages: " + ", ".join(langs))

        QApplication.clipboard().setText("\n".join(lines))

# ============================================================================
# simple_panel - Simple download screen widgets (Part 5).
# ============================================================================

def _tr(text: str) -> str:
    return tr(text, "MainWindow")


def make_level_switch(level: str = fc.DEFAULT_UI_LEVEL) -> Segmented:
    switch = Segmented([("simple", _tr("Simple")), ("advanced", _tr("Advanced"))],
                       value=fc.normalize_ui_level(level))
    switch.setAccessibleName(_tr("Interface level"))
    switch.setToolTip(_tr("Simple shows resolution and container only. Advanced shows everything."))
    return switch


class SimpleFormatPicker(ui_kit.Card):
    qualityChanged = Signal(str)     # "1080p" or "Best"
    containerChanged = Signal(str)   # "Auto" / "MP4" / "MKV" / "WebM"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(False, parent)
        self._formats: list = []
        self._quality = "Best"
        self._container = "Auto"
        self._busy = False

        self.empty_label = QLabel(_tr("Add a link to choose its quality"))
        self.empty_label.setProperty("role", "muted")
        self.body.addWidget(self.empty_label)

        self.content = QWidget()
        col = QVBoxLayout(self.content)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        self.quality_title = QLabel(_tr("Resolution"))
        self.quality_title.setProperty("role", "subtitle")
        col.addWidget(self.quality_title)
        self.chips = ChipGroup(exclusive=True)
        self.chips.valueChanged.connect(self._on_chip)
        col.addWidget(self.chips)

        self.container_title = QLabel(_tr("Container"))
        self.container_title.setProperty("role", "subtitle")
        col.addWidget(self.container_title)
        self.container_switch = Segmented([(c, c) for c in fc.CONTAINERS], value="Auto")
        self.container_switch.valueChanged.connect(self._on_container)
        col.addWidget(self.container_switch)

        self.note = QLabel("")
        self.note.setProperty("role", "muted")
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        self.body.addWidget(self.content)
        self.content.setVisible(False)

    # -- public ---------------------------------------------------------------------

    def clear(self) -> None:
        self._formats = []
        self.content.setVisible(False)
        self.empty_label.setVisible(True)
        self.empty_label.setText(_tr("Add a link to choose its quality"))

    def set_unavailable(self, text: str) -> None:
        """Audio-only downloads, custom selectors, playlists: explain instead of offering chips."""
        self._formats = []
        self.content.setVisible(False)
        self.empty_label.setText(text)
        self.empty_label.setVisible(True)

    def set_state(self, formats: Optional[Sequence[dict]], quality: str = "Best",
                  container: str = "Auto") -> None:
        self._formats = list(formats or [])
        heights = fc.available_heights(self._formats)
        if not heights:
            self.set_unavailable(_tr("This link does not offer a choice of resolution."))
            return
        self._busy = True
        try:
            current = fc.parse_height(quality)
            if current is not None and current not in heights:
                current = next((h for h in heights if h <= current), heights[-1])
            self._quality = fc.height_label(current) if current else "Best"
            self.chips.clear()
            self._add_chip("Best", _tr("Best"), self._size_caption(None))
            for h in heights:
                caption = fc.height_caption(h)
                size = self._size_caption(h)
                self.chips.addChip(fc.height_label(h), fc.height_label(h),
                                   " · ".join(x for x in (caption, size) if x))
            self.chips.setValue(self._quality)
            self._container = container if container in fc.CONTAINERS else "Auto"
            self._refresh_containers()
        finally:
            self._busy = False
        self.empty_label.setVisible(False)
        self.content.setVisible(True)

    def quality(self) -> str:
        return self._quality

    def container(self) -> str:
        return self._container

    # -- internals ------------------------------------------------------------------

    def _add_chip(self, value: str, text: str, caption: str) -> None:
        self.chips.addChip(value, text, caption)

    def _size_caption(self, height: Optional[int]) -> str:
        try:
            return fc.size_text(fc.estimate_size(self._formats, height))
        except Exception:
            return ""

    def _refresh_containers(self) -> None:
        height = fc.parse_height(self._quality)
        choices = {c.value: c for c in fc.container_choices(self._formats, height)}
        for name, choice in choices.items():
            self.container_switch.setValueEnabled(name, choice.available)
        if not choices[self._container].available:
            self._container = "Auto"
        self.container_switch.setValue(self._container, emit=False)
        self.note.setText(choices[self._container].note)

    def _on_chip(self, value) -> None:
        if self._busy:
            return
        self._quality = str(value)
        before = self._container
        self._busy = True
        try:
            self._refresh_containers()
        finally:
            self._busy = False
        self.qualityChanged.emit(self._quality)
        if self._container != before:
            self.containerChanged.emit(self._container)

    def _on_container(self, value) -> None:
        if self._busy:
            return
        self._container = str(value)
        self.note.setText(next(
            (c.note for c in fc.container_choices(self._formats, fc.parse_height(self._quality))
             if c.value == self._container), ""))
        self.containerChanged.emit(self._container)

# ============================================================================
# command_palette - Power-user tools (Part 6).
# ============================================================================

ROLE_COMMAND = Qt.UserRole + 1



class _CommandDelegate(QStyledItemDelegate):
    ROW_H = 48

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        palette = pal()
        command: cs.Command = index.data(ROLE_COMMAND)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        row = QRectF(option.rect).adjusted(4, 2, -4, -2)
        path = QPainterPath()
        path.addRoundedRect(row, 14, 14)
        if selected:
            painter.fillPath(path, QColor(palette["container"]))
        elif hover:
            painter.fillPath(path, color(palette["fg"], 0.06))
        fg = palette["on_container"] if selected else palette["fg"]
        left = row.left() + 14
        if command.icon and icons.has_symbol(command.icon):
            pixmap = icons.pixmap(command.icon, palette["accent"] if selected else palette["muted"], 20, 2)
            painter.drawPixmap(int(left), int(row.center().y() - 10), pixmap)
        left += 34
        right = row.right() - 14
        if command.shortcut:
            font = QFont(option.font)
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(command.shortcut) + 16
            chip = QRectF(right - width, row.center().y() - 11, width, 22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["surface_container_high"]))
            painter.drawRoundedRect(chip, 8, 8)
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(chip, Qt.AlignCenter, command.shortcut)
            right = chip.left() - 12
        if command.group:
            font = QFont(option.font)
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(command.group)
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(QRectF(right - width, row.top(), width, row.height()),
                             Qt.AlignVCenter | Qt.AlignRight, command.group)
            right -= width + 16
        font = QFont(option.font)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        title = painter.fontMetrics().elidedText(command.title, Qt.ElideRight, int(max(0, right - left)))
        painter.drawText(QRectF(left, row.top(), max(0.0, right - left), row.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, title)
        painter.restore()


class CommandPalette(ExpressiveDialog):
    def __init__(self, commands: Sequence[cs.Command], recent: Sequence[str] = (),
                 parent: Optional[QWidget] = None):
        super().__init__(parent, _tr("Command palette"), width=560, closable=False)
        self._commands = list(commands)
        self._recent = list(recent)
        self._chosen: Optional[cs.Command] = None
        self.header.setVisible(False)
        self.footer.setVisible(False)
        self.body_layout.setContentsMargins(16, 16, 16, 12)

        self.search = TextField(_tr("Type a command"), icon="search", clearable=True)
        self.search.textChanged.connect(self._refilter)
        self.search.edit.installEventFilter(self)
        self.body_layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setItemDelegate(_CommandDelegate(self.list))
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setMinimumHeight(8 * _CommandDelegate.ROW_H)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda _item: self._accept_current())
        self.body_layout.addWidget(self.list, 1)

        self.empty = None
        self._refilter()
        self.search.setFocus()

    # -- public ---------------------------------------------------------------------

    def chosen(self) -> Optional[cs.Command]:
        return self._chosen

    def visible_ids(self) -> List[str]:
        return [self.list.item(i).data(ROLE_COMMAND).id for i in range(self.list.count())]

    # -- internals ------------------------------------------------------------------

    def _refilter(self, *_args) -> None:
        self.list.clear()
        for command in cs.rank(self._commands, self.search.text(), self._recent):
            item = QListWidgetItem()
            item.setData(ROLE_COMMAND, command)
            item.setData(Qt.AccessibleTextRole, f"{command.group} {command.title}")
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _move(self, delta: int) -> None:
        count = self.list.count()
        if count:
            self.list.setCurrentRow(max(0, min(count - 1, self.list.currentRow() + delta)))

    def _accept_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self._chosen = item.data(ROLE_COMMAND)
        self.accept()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.search.edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                self._move(1)
                return True
            if key == Qt.Key_Up:
                self._move(-1)
                return True
            if key in (Qt.Key_PageDown, Qt.Key_PageUp):
                self._move(6 if key == Qt.Key_PageDown else -6)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._accept_current()
                return True
        return super().eventFilter(obj, event)


def run_palette(parent: QWidget, commands: Sequence[cs.Command], recent: List[str]) -> Optional[str]:
    """Open the palette; run the chosen command after it has closed (so a command
    may open its own dialog). Returns the command id, and moves it to the front
    of `recent`."""
    palette_dialog = CommandPalette(commands, recent, parent)
    if not palette_dialog.exec():
        return None
    command = palette_dialog.chosen()
    if command is None:
        return None
    if command.id in recent:
        recent.remove(command.id)
    recent.insert(0, command.id)
    del recent[12:]
    if command.run is not None:
        QTimer.singleShot(0, command.run)
    return command.id


# ---------------------------------------------------------------------------
# Raw yt-dlp options
# ---------------------------------------------------------------------------

class RawOptionsDialog(ExpressiveDialog):
    EXAMPLE = (
        "# One or more yt-dlp flags per line. Lines starting with # are notes.\n"
        "--limit-rate 2M\n"
        "--sleep-interval 3\n"
        '-S "res:720,codec:h264"\n'
    )

    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent, _tr("Raw yt-dlp options"), width=640, icon="terminal")
        self.set_message(_tr(
            "Advanced. These flags are added to every download. The app keeps control of "
            "file names, folders and updates."))
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(self.EXAMPLE)
        self.editor.setPlainText(text)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setMinimumHeight(180)
        self.editor.setTabChangesFocus(True)
        self.editor.setAccessibleName(_tr("Raw yt-dlp options"))
        self.body_layout.addWidget(self.editor, 1)
        self.status = self.set_message("")
        self.status.setProperty("role", "muted")
        self.clear_button = self.add_button(_tr("Clear"), "text", on_click=lambda: self.editor.setPlainText(""))
        self.footer_layout.addStretch(0)
        self.add_button(_tr("Cancel"), "text", role="reject")
        self.save_button = self.add_button(_tr("Save"), "accent", role="accept", default=True)
        self.editor.textChanged.connect(self._validate)
        self._validate()
        self.editor.setFocus()

    def text(self) -> str:
        return self.editor.toPlainText()

    def result_options(self) -> "raw_options.RawOptions":
        return raw_options.parse(self.text())

    def _validate(self) -> None:
        result = raw_options.parse(self.text())
        self.save_button.setEnabled(result.ok)
        if not result.ok:
            self.status.setStyleSheet(f"color: {pal()['danger']};")
            self.status.setText("\n".join(result.errors[:4]))
        else:
            self.status.setStyleSheet("")
            if not self.text().strip():
                message = _tr("No extra options.")
            else:
                message = tr("{n} option(s) will be applied.", "MainWindow").format(n=result.count)
            if result.warnings:
                message += "\n" + "\n".join(result.warnings[:4])
            self.status.setText(message)
