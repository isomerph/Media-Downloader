"""
Download-options panel: media type, quality, container, subtitles,
embedding, filename template, folder-structure, cookies, proxy,
retries, clip/trim, SponsorBlock.

In the Tk app all of this lived as ~40 instance attributes directly on
DownloaderApp (self.media_type_var, self.container_var, ...) built by
_build_options_frame(). Here it's its own QWidget so it can be tested,
reasoned about, and reused independently of the main window. The main
window talks to it entirely through the public getters/signals below -
it should never need to reach into this widget's internal controls.

Signals fire when a change here means every open per-URL tab needs to
re-derive its quality dropdown (mirrors the old
_refresh_all_quality_options() call sites).
"""

from typing import Optional
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QHBoxLayout, QGroupBox, QLabel,
    QComboBox, QCheckBox, QRadioButton, QButtonGroup, QLineEdit, QSpinBox,
    QPushButton, QFileDialog, QToolButton, QTabWidget, QPlainTextEdit, QMessageBox, QMenu,
)

from core.constants import (
    VIDEO_QUALITY_PRESETS, AUDIO_BITRATES, AUDIO_FORMAT_OPTIONS, AUDIO_FORMATS_WITH_BITRATE,
    CONTAINER_OPTIONS, QUALITY_PRESETS,
    QUALITY_PRESET_MAP, FOLDER_STRUCTURE_OPTIONS, SUBTITLE_FORMAT_OPTIONS,
    FILENAME_FORMAT_OPTIONS, FILENAME_TEMPLATES,
    COOKIE_SOURCE_OPTIONS, SPONSORBLOCK_PRESETS, SPONSORBLOCK_PRESET_MAP,
    MIN_ARIA2C_CONNECTIONS, MAX_ARIA2C_CONNECTIONS, DEFAULT_ARIA2C_CONNECTIONS,
    VERIFY_SCOPE_OPTIONS, THUMBNAIL_FORMAT_OPTIONS, SUBTITLE_DELIVERY_MODES,
)
from core.utils import (
    video_format_selector, find_aria2c, cookie_options_from_profile,
    parse_language_list, format_language_list, build_audio_postprocessor,
)
from core.persistence import load_cookie_profiles
from core.i18n import tr
from core import raw_options


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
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
            'proxy_edit': tr('Route downloads through a proxy, for example http://host:port or socks5://host:port. Leave empty for none.', "OptionsPanel"),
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
        basic_row.addWidget(QLabel(tr("Quick preset:", "OptionsPanel")))
        self.quality_preset_combo = QComboBox()
        self.quality_preset_combo.addItem("")  # no preset selected
        self.quality_preset_combo.addItems(QUALITY_PRESETS)
        self.quality_preset_combo.currentTextChanged.connect(self._on_quality_preset_selected)
        basic_row.addWidget(self.quality_preset_combo, 1)
        outer.addLayout(basic_row)

        grid_host = QTabWidget()
        self._collapsed_frame = grid_host
        outer.addWidget(grid_host)

        grid = None
        row = 0
        def add_category(name: str) -> None:
            nonlocal grid, row
            page = QWidget()
            grid = QGridLayout(page)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(6)
            grid_host.addTab(page, name)
            row = 0

        add_category(tr("Format", "OptionsPanel"))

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

        add_category(tr("Audio", "OptionsPanel"))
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
        add_category(tr("Subtitles", "OptionsPanel"))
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
        add_category(tr("Metadata", "OptionsPanel"))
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
        from core.filename_preview import TOKENS, token_text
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
        from browser_login import webengine_available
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
        grid.addWidget(_muted(tr("60-600 s", "OptionsPanel")), row, 2, 1, 2)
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
            signal.connect(lambda *_args: self.retry_policy_changed.emit(self.retry_policy()))

        # -- aria2c external downloader ---------------------------------
        add_category(tr("Extras", "OptionsPanel"))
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
        from core.constants import DEFAULT_DOWNLOAD_ARCHIVE_PATH as _archive_default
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
        add_category(tr("Processing", "OptionsPanel"))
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
        from core.constants import FILENAME_TEMPLATES
        from core.filename_preview import preview_filename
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
            self, "Choose cookies file", "", "Cookies (Netscape format) (*.txt);;All files (*)"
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
        proxy = self.proxy_edit.text().strip()
        if not proxy:
            QMessageBox.information(
                self,
                tr("Proxy Test", "OptionsPanel"),
                tr("No proxy is configured.", "OptionsPanel"),
            )
            return
        from ui.qt_bridge import run_in_background
        self.proxy_test_btn.setEnabled(False)

        def worker():
            try:
                if proxy.startswith(("socks4", "socks5", "socks")):
                    # urllib can't speak SOCKS; use yt-dlp's extractor
                    # pipeline which handles socks5:// natively.
                    import yt_dlp
                    with yt_dlp.YoutubeDL({
                        "proxy": proxy,
                        "quiet": True,
                        "no_warnings": True,
                        "skip_download": True,
                        "extract_flat": True,
                    }) as ydl:
                        ydl.extract_info(
                            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
                            download=False,
                        )
                    return True, "SOCKS proxy reachable"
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

        def on_done(result):
            self.proxy_test_btn.setEnabled(True)
            ok, detail = result
            if ok:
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
        self.cookie_profile_combo.addItem("(None - use quick pick below)", "")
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
        from browser_login import LoginBrowserDialog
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
        return self.proxy_edit.text().strip()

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
        self.auto_verify_check.setChecked(s.get("auto_verify_enabled", True))
        scope_index = self.auto_verify_scope_combo.findData(s.get("auto_verify_scope", VERIFY_SCOPE_OPTIONS[0]))
        self.auto_verify_scope_combo.setCurrentIndex(scope_index if scope_index >= 0 else 0)
        self.auto_verify_max_size_spin.setValue(int(s.get("auto_verify_max_size_mb", 0) or 0))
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
        self.max_retries_spin.setValue(s.get("max_retries", 3))
        self.retry_network_check.setChecked(s.get("retry_network", True))
        self.retry_http_check.setChecked(s.get("retry_http", True))
        self.retry_timeout_check.setChecked(s.get("retry_timeout", True))
        self.retry_extraction_check.setChecked(s.get("retry_extraction", True))
        self.retry_fragments_check.setChecked(s.get("retry_fragments", True))
        self.retry_postprocessing_check.setChecked(s.get("retry_postprocessing", False))
        self.retry_stalled_check.setChecked(s.get("retry_stalled", True))
        self.retry_delay_spin.setValue(s.get("retry_delay_seconds", 5))
        self.stall_timeout_spin.setValue(int(s.get("stall_timeout_seconds", 90) or 90))
        self.min_request_interval_spin.setValue(
            int(s.get("min_request_interval_ms", 0) or 0)
        )
        self.max_request_interval_spin.setValue(
            int(s.get("max_request_interval_ms", 0) or 0)
        )
        # PART 2: per-site request pacing.
        self.min_request_interval_spin.setValue(
            int(s.get("min_request_interval_ms", 0) or 0)
        )
        self.max_request_interval_spin.setValue(
            int(s.get("max_request_interval_ms", 0) or 0)
        )
        self.retry_schedule_edit.setText(s.get("retry_delay_schedule", ""))
        self.resume_partial_check.setChecked(s.get("resume_partial_downloads", True))
        # setChecked no-ops if aria2c isn't available since the checkbox
        # itself is disabled in __init__, so a saved "on" from a machine
        # that had aria2c won't silently misfire here on one that doesn't.
        self.aria2c_enabled_check.setChecked(s.get("aria2c_enabled", False))
        self.aria2c_connections_spin.setValue(s.get("aria2c_connections", DEFAULT_ARIA2C_CONNECTIONS))
        self.fragment_downloads_spin.setValue(
            int(s.get("concurrent_fragment_downloads", 4) or 4)
        )
        self.max_size_spin.setValue(int(s.get("max_size_mb", 0) or 0))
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

    def build_media_options(self, quality_value: str, audio_formats: Optional[list] = None,
                             audio_format_id: Optional[str] = None,
                             video_format_info: Optional[dict] = None,
                             format_selector_override: Optional[str] = None,
                             fps: Optional[int] = None, vcodec: Optional[str] = None,
                             acodec: Optional[str] = None,
                             max_vbr: Optional[int] = None) -> dict:
        options: dict = {}
        if self.media_type() == "video":
            if format_selector_override:
                options["format"] = format_selector_override
            elif video_format_info:
                fmt_id = video_format_info["format_id"]
                options["format"] = f"{fmt_id}+bestaudio/best" if video_format_info["needs_audio"] else fmt_id
            else:
                # fps/vcodec/acodec are the friendly Simple-mode filter
                # dropdowns (video_tab.py) - "Any" unless the person
                # narrowed things down, in which case they just add
                # another yt-dlp format-selector clause (see
                # utils.video_format_selector's docstring for why this
                # is filter clauses rather than an enumerated format_id).
                options["format"] = video_format_selector(
                    quality_value, fps=fps, vcodec_label=vcodec,
                    acodec_label=acodec, max_vbr=max_vbr,
                    max_size_bytes=self.max_size_bytes(),
                )
            container = self.container()
            if container != "Auto":
                ext = container.lower()
                options["merge_output_format"] = ext
                options.setdefault("postprocessors", []).append(
                    {"key": "FFmpegVideoRemuxer", "preferedformat": ext}
                )
            elif self.force_mkv_merge():
                # Only sets the merge container for multi-stream downloads;
                # doesn't add a remux postprocessor, so single-stream files
                # are left in their original container untouched.
                options["merge_output_format"] = "mkv"
        else:
            chosen_fmt = None
            if audio_formats:
                chosen_fmt = next(
                    (f for f in audio_formats if f.get("format_id") == audio_format_id), None
                ) or audio_formats[0]
            options["format"] = chosen_fmt["format_id"] if chosen_fmt else "bestaudio/best"

            # None for "Auto" (keep the source audio untouched); otherwise
            # the FFmpegExtractAudio step, with a bitrate only when it makes
            # sense (see utils.build_audio_postprocessor).
            audio_pp = build_audio_postprocessor(self.audio_format(), self.mp3_quality(), chosen_fmt)
            if audio_pp:
                options["postprocessors"] = [audio_pp]

        if self.download_subs() and self.sub_lang_edit.text().strip():
            langs = self.sub_langs()
            options["writesubtitles"] = True
            options["subtitleslangs"] = langs
            if self.include_auto_captions():
                options["writeautomaticsub"] = True
            sub_format = self.sub_format()
            if sub_format:
                options["subtitlesformat"] = sub_format.lower()
                options.setdefault("postprocessors", []).append(
                    {"key": "FFmpegSubtitlesConvertor", "format": sub_format.lower()}
                )
            # Item 20: three delivery modes.
            #
            #   sidecar  - .srt/.vtt lands next to the media file, no
            #              embed step, no burn-in. What "Download
            #              subtitles" alone used to do.
            #
            #   embed    - soft track inside the video container. Only
            #              works for video (audio containers don't have
            #              a subtitle track). "already_have_subtitle"
            #              keeps the sidecar file (M13 fix, preserved).
            #
            #   burn_in  - permanently visible, re-encoded. Falls back
            #              to embed for audio (subs can't be burned
            #              into an audio-only file) and for multi-language
            #              selections (each language would otherwise need
            #              its own output file). The log message is added
            #              at enqueue time (see main._add_all_to_queue).
            mode = self.subtitle_delivery_mode()
            if mode in ("embed", "burn_in") and self.media_type() == "video":
                if mode == "embed" or len(langs) != 1:
                    options["embedsubtitles"] = True
                    options.setdefault("postprocessors", []).append(
                        {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True}
                    )
                else:
                    # Single-language burn-in. Requires the
                    # BurnSubtitles PP to have been registered (the
                    # worker does this at run() time; see workers.py).
                    options.setdefault("postprocessors", []).append({
                        "key": "BurnSubtitles",
                        "lang": langs[0],
                        "sub_format": sub_format.lower() if sub_format else "srt",
                    })

        if self.download_thumb():
            options["writethumbnail"] = True
            # Item 19: convert to the chosen format if not "Original".
            # For audio embeds, yt-dlp's EmbedThumbnail PP will still
            # convert to JPG for MP3/M4A internally regardless of this
            # setting - this only affects the sidecar image file.
            fmt = self.thumbnail_format()
            if fmt in ("JPG", "PNG"):
                options.setdefault("postprocessors", []).append({
                    "key": "FFmpegThumbnailsConvertor",
                    "format": fmt.lower(),
                })

        if self.embed_metadata() or self.embed_chapters():
            # FFmpegMetadata is the *one* postprocessor that both
            # --add-metadata and --embed-chapters resolve to in the
            # yt-dlp CLI; there is no "chapters" PP and no "metadata"
            # PP. So the two checkboxes have to share a single entry
            # in the postprocessors list, with each sub-flag set to
            # match its own checkbox.
            #
            # The old code hard-coded add_chapters=True on the
            # metadata-only path (so "Embed metadata" always pulled
            # chapters in too), then wrote two keys - options[
            # "addmetadata"] and options["addchapters"] - that are
            # only CLI flag names, not Python-API option keys. They
            # were silently ignored, which is why "Embed chapters"
            # alone did nothing. Both top-level writes are gone.
            #
            # Pass add_metadata=False explicitly when the metadata
            # checkbox is off: the PP's own default for add_metadata
            # is True, so omitting the key would re-introduce the
            # "chapters-only drags metadata along" bug.
            options.setdefault("postprocessors", []).append({
                "key": "FFmpegMetadata",
                "add_metadata": self.embed_metadata(),
                "add_chapters": self.embed_chapters(),
            })
        if self.embed_thumb_in_file():
            # Let EmbedThumbnail run its own pipeline end-to-end:
            # fetch the thumbnail, convert webp → jpg (or png for mkv)
            # as required by the output container, then attach it as
            # the cover image.
            #
            # Do NOT add FFmpegThumbnailsConvertor manually, and do NOT
            # set already_have_thumbnail=True. Both of those tell
            # EmbedThumbnail to skip its internal conversion, and
            # because YouTube serves .webp files that mp4/mkv can't
            # accept as an attached picture, the embed silently no-ops:
            # the side file gets written, the cover is not. Letting the
            # PP do its own thing is what makes --write-thumbnail
            # --embed-thumbnail work from the CLI.
            options["writethumbnail"] = True
            options.setdefault("postprocessors", []).append({
                "key": "EmbedThumbnail",
            })

        if self.sponsorblock_enabled():
            categories = self.sponsorblock_categories()
            options["sponsorblock_remove"] = set(categories)
            options.setdefault("postprocessors", []).extend([
                {"key": "SponsorBlock", "categories": set(categories), "when": "after_filter"},
                {"key": "ModifyChapters", "remove_sponsor_segments": set(categories)},
            ])

        if self.clip_enabled():
            from core.utils import parse_clip_time
            # M14: parse_clip_time is now strict - "1e3" and "1:60:00"
            # both return None. If the *start* is non-blank but invalid
            # we don't silently coerce to 0 (the old `or 0.0`), which
            # used to turn a typo into a "download the whole video"
            # fallback. The user-facing error is raised before enqueue
            # by main._add_all_to_queue via utils.validate_clip; this
            # branch's job is only to not half-apply a broken range.
            start_text = self.clip_start().strip()
            end_text = self.clip_end().strip()
            start = parse_clip_time(start_text) if start_text else 0.0
            end = parse_clip_time(end_text) if end_text else None
            if start is not None and (end is None or end > start):
                span = {"start_time": start, "end_time": end if end is not None else float("inf")}
                options["download_ranges"] = lambda info, ydl, _s=span: [dict(_s)]
                options["force_keyframes_at_cuts"] = self.clip_keyframes()

        if self.split_chapters():
            options["split_chapters"] = True
            options.setdefault("postprocessors", []).append(
                {"key": "FFmpegSplitChapters", "force_keyframes": self.clip_keyframes()}
            )

        # Items 21 + 22: sidecar files. getcomments (item 21) needs
        # writeinfojson to be useful, so enabling comments auto-enables
        # the info.json sidecar - the tooltip says so.
        if self.save_infojson() or self.save_comments():
            options["writeinfojson"] = True
            if self.save_comments():
                options["getcomments"] = True
        if self.save_description():
            options["writedescription"] = True

        return raw_options.apply(options)