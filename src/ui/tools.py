"""Tools: video_processing_dialog, audio_processing_dialog, media_tools_dialog, stats_dashboard, stats_charts, ui_gallery, appearance, qt_bridge, job_builder, api_bridge, i18n_qt, ui_screenshot.

Merged from separate modules; each section keeps its original name in the banner."""

import copy
import json
import kit as ui_kit
import kit as icons
import kit as theme
import kit as motion
import glass
from core import presets
import math
import os
import sys
import threading
import time
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from kit import _animate, ChipGroup, CountUpLabel, ExpressiveDialog, Segmented, Switch, TextField
from pathlib import Path
from shiboken6 import isValid as _alive
from typing import Any, Callable, Dict, List, Optional, Tuple
from core import base as _core_i18n, dynamic_color as dc, services as core_workers
from core.base import __version__, API_TOKEN_PATH, load_stats, Scheduler, THEMES, tr
from core.integration import ApiBackend, ApiServer, ApiService, load_or_create_token
from core.media import (
    _suggest_keeper,
    AUDIO_PROCESSING_PROFILES,
    AudioProcessingOptions,
    build_media_inspector_sections,
    can_stream_copy,
    CODEC_DISPLAY,
    COMPRESSION_PRESETS,
    DEINTERLACE_FILTERS,
    detect_hardware_encoders,
    estimate_output_size_mb,
    export_media_report,
    export_probe_json,
    extract_standard_metadata,
    ffprobe_version,
    find_duplicate_files,
    INTERPOLATE_TARGETS,
    METADATA_FIELDS,
    probe_media_file,
    probe_video_info,
    render_metadata_template,
    ROTATE_OPTIONS,
    run_audio_processing,
    run_video_processing,
    summarize_probe,
    TONEMAP_METHODS,
    VideoProcessingOptions,
    write_metadata_copies,
    write_metadata_copy,
)
from core.queue_manager import QueueManager
from core.services import (
    auto_series,
    by_format,
    by_website,
    by_website_bytes,
    entries_in_range,
    format_bytes_short,
    format_duration_short,
    format_speed_short,
    heavy_pool,
    kpis,
    website_stats,
)


# ============================================================================
# video_processing_dialog - VideoProcessingDialog: Qt widget layer for core.media.
# ============================================================================

class _DialogSignals(QObject):
    """Cross-thread signal carrier. Qt auto-queues emissions from the
    worker thread onto the GUI thread because this QObject lives
    there."""
    progress = Signal(int)
    done = Signal(dict)
# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

class VideoProcessingDialog(QDialog):
    """Tools-page dialog for video post-processing.

    Layout mirrors AudioProcessingDialog but with more option groups:
    re-encode, resolution/fps, geometry, advanced filters, split.
    Files are processed sequentially; cancel is honoured within ~250 ms
    via the same abort_event pattern audio uses.
    """

    # Cross-thread signals - see the identical block in
    # audio_processing.AudioProcessingDialog for the QTimer.singleShot
    # vs Signal rationale.

    def __init__(self, parent=None, default_folder: str = ""):
        super().__init__(parent)
        self._signals = _DialogSignals()
        self.setWindowTitle(tr("Video Processing", "VideoProcessing"))
        self.resize(820, 840)
        self._default_folder = default_folder
        self._files: list = []
        self._abort_event: Optional[threading.Event] = None
        self._running = False
        self._available_encoders: dict = {}
        # ffprobe results by (path, mtime, size): probing is slow for big or
        # network files, so each file is read once, off the UI thread.
        self._probe_cache: dict = {}
        self._probe_pending: set = set()
        self._build()
        self._signals.progress.connect(self.progress.setValue)
        self._signals.done.connect(self._on_file_done)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        # -- Files -------------------------------------------------------
        files_box = QGroupBox(tr("Files", "VideoProcessing"))
        files_layout = QVBoxLayout(files_box)
        row = QHBoxLayout()
        self.files_label = QLabel(tr("No files selected", "VideoProcessing"))
        row.addWidget(self.files_label, 1)
        add_btn = QPushButton(tr("Add files...", "VideoProcessing"))
        add_btn.clicked.connect(self._add_files)
        row.addWidget(add_btn)
        clear_btn = QPushButton(tr("Clear", "VideoProcessing"))
        clear_btn.clicked.connect(self._clear_files)
        row.addWidget(clear_btn)
        files_layout.addLayout(row)
        out_row = QHBoxLayout()
        out_row.addWidget(QLabel(tr("Output:", "VideoProcessing")))
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(
            tr("Same folder as each input (default)", "VideoProcessing"),
        )
        out_row.addWidget(self.output_edit, 1)
        browse_out = QPushButton(tr("Browse...", "VideoProcessing"))
        browse_out.clicked.connect(self._browse_output)
        out_row.addWidget(browse_out)
        files_layout.addLayout(out_row)
        layout.addWidget(files_box)

        # -- Processing options (scroll) --------------------------------
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        inner = QWidget()
        inner_layout = QVBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)

        # ---- Preset ----
        preset_box = QGroupBox(tr("Compression preset", "VideoProcessing"))
        preset_layout = QHBoxLayout(preset_box)
        self.preset_combo = QComboBox()
        self.preset_combo.addItem(tr("(custom)", "VideoProcessing"), None)
        for name in COMPRESSION_PRESETS:
            self.preset_combo.addItem(name, name)
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        preset_layout.addWidget(self.preset_combo, 1)
        inner_layout.addWidget(preset_box)

        # ---- Re-encode ----
        recode_box = QGroupBox(tr("Re-encode", "VideoProcessing"))
        recode_form = QGridLayout(recode_box)
        r = 0

        recode_form.addWidget(QLabel(tr("Codec:", "VideoProcessing")), r, 0)
        self.codec_combo = QComboBox()
        for key in ("copy", "h264", "h265", "vp9", "av1"):
            self.codec_combo.addItem(
                tr(CODEC_DISPLAY[key], "VideoProcessing"), key,
            )
        self.codec_combo.setCurrentIndex(0)  # copy
        recode_form.addWidget(self.codec_combo, r, 1)
        r += 1

        self.hw_check = QCheckBox(
            tr("Use hardware encoder when available", "VideoProcessing"),
        )
        self.hw_check.setToolTip(tr(
            "Automatically picks NVENC / QSV / AMF / VideoToolbox if "
            "the ffmpeg binary supports it. Falls back to software on "
            "a machine without hardware encoders.",
            "VideoProcessing",
        ))
        recode_form.addWidget(self.hw_check, r, 0, 1, 2)
        r += 1

        recode_form.addWidget(
            QLabel(tr("Quality mode:", "VideoProcessing")), r, 0,
        )
        mode_row = QHBoxLayout()
        self.crf_radio = QRadioButton(tr("CRF", "VideoProcessing"))
        self.bitrate_radio = QRadioButton(tr("Bitrate", "VideoProcessing"))
        self.size_radio = QRadioButton(tr("Target size", "VideoProcessing"))
        self.crf_radio.setChecked(True)
        for radio in (self.crf_radio, self.bitrate_radio, self.size_radio):
            radio.toggled.connect(self._refresh_quality_fields)
            radio.toggled.connect(self._refresh_estimate)
            mode_row.addWidget(radio)
        mode_row.addStretch(1)
        recode_form.addLayout(mode_row, r, 1)
        r += 1

        self.crf_spin = QSpinBox()
        self.crf_spin.setRange(0, 51)
        self.crf_spin.setValue(23)
        self.crf_spin.valueChanged.connect(self._refresh_estimate)
        recode_form.addWidget(QLabel(tr("CRF:", "VideoProcessing")), r, 0)
        recode_form.addWidget(self.crf_spin, r, 1)
        r += 1

        self.bitrate_spin = QSpinBox()
        self.bitrate_spin.setRange(50, 200_000)
        self.bitrate_spin.setValue(4000)
        self.bitrate_spin.setSuffix(" kbps")
        self.bitrate_spin.valueChanged.connect(self._refresh_estimate)
        recode_form.addWidget(
            QLabel(tr("Bitrate:", "VideoProcessing")), r, 0,
        )
        recode_form.addWidget(self.bitrate_spin, r, 1)
        r += 1

        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(1.0, 100_000.0)
        self.size_spin.setValue(100.0)
        self.size_spin.setSuffix(" MB")
        self.size_spin.valueChanged.connect(self._refresh_estimate)
        recode_form.addWidget(
            QLabel(tr("Target file size:", "VideoProcessing")), r, 0,
        )
        recode_form.addWidget(self.size_spin, r, 1)
        r += 1

        self.estimate_label = QLabel("")
        self.estimate_label.setProperty("role", "muted")
        recode_form.addWidget(self.estimate_label, r, 0, 1, 2)
        r += 1

        inner_layout.addWidget(recode_box)

        # ---- Resolution & frame rate ----
        res_box = QGroupBox(
            tr("Resolution & frame rate", "VideoProcessing"),
        )
        res_form = QGridLayout(res_box)
        rr = 0

        res_form.addWidget(QLabel(tr("Width:", "VideoProcessing")), rr, 0)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(0, 16384)
        self.width_spin.setSpecialValueText(tr("Keep", "VideoProcessing"))
        self.width_spin.valueChanged.connect(self._refresh_estimate)
        res_form.addWidget(self.width_spin, rr, 1)
        rr += 1

        res_form.addWidget(QLabel(tr("Height:", "VideoProcessing")), rr, 0)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(0, 16384)
        self.height_spin.setSpecialValueText(tr("Keep", "VideoProcessing"))
        self.height_spin.valueChanged.connect(self._refresh_estimate)
        res_form.addWidget(self.height_spin, rr, 1)
        rr += 1

        res_form.addWidget(
            QLabel(tr("Scaling mode:", "VideoProcessing")), rr, 0,
        )
        self.scale_mode_combo = QComboBox()
        self.scale_mode_combo.addItem(
            tr("Fit inside (preserve aspect ratio)", "VideoProcessing"),
            "fit",
        )
        self.scale_mode_combo.addItem(
            tr("Exact dimensions (may distort)", "VideoProcessing"),
            "exact",
        )
        res_form.addWidget(self.scale_mode_combo, rr, 1)
        rr += 1

        res_form.addWidget(QLabel(tr("FPS:", "VideoProcessing")), rr, 0)
        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(0.0, 240.0)
        self.fps_spin.setSpecialValueText(tr("Keep", "VideoProcessing"))
        self.fps_spin.setSingleStep(1.0)
        self.fps_spin.valueChanged.connect(self._refresh_estimate)
        res_form.addWidget(self.fps_spin, rr, 1)
        rr += 1

        inner_layout.addWidget(res_box)

        # ---- Geometry ----
        geom_box = QGroupBox(tr("Geometry", "VideoProcessing"))
        geom_form = QGridLayout(geom_box)
        gr = 0

        geom_form.addWidget(QLabel(tr("Rotate:", "VideoProcessing")), gr, 0)
        self.rotate_combo = QComboBox()
        for deg in ROTATE_OPTIONS:
            self.rotate_combo.addItem(f"{deg}°", deg)
        geom_form.addWidget(self.rotate_combo, gr, 1)
        gr += 1

        flip_row = QHBoxLayout()
        self.flip_h_check = QCheckBox(tr("Flip horizontal", "VideoProcessing"))
        self.flip_v_check = QCheckBox(tr("Flip vertical", "VideoProcessing"))
        flip_row.addWidget(self.flip_h_check)
        flip_row.addWidget(self.flip_v_check)
        flip_row.addStretch(1)
        geom_form.addLayout(flip_row, gr, 0, 1, 2)
        gr += 1

        geom_form.addWidget(QLabel(tr("Crop:", "VideoProcessing")), gr, 0)
        crop_row = QHBoxLayout()
        self.crop_width_spin = QSpinBox()
        self.crop_width_spin.setRange(0, 16384)
        self.crop_width_spin.setSpecialValueText(tr("Off", "VideoProcessing"))
        crop_row.addWidget(QLabel("W"))
        crop_row.addWidget(self.crop_width_spin)
        self.crop_height_spin = QSpinBox()
        self.crop_height_spin.setRange(0, 16384)
        self.crop_height_spin.setSpecialValueText(tr("Off", "VideoProcessing"))
        crop_row.addWidget(QLabel("H"))
        crop_row.addWidget(self.crop_height_spin)
        self.crop_x_spin = QSpinBox()
        self.crop_x_spin.setRange(0, 16384)
        crop_row.addWidget(QLabel("X"))
        crop_row.addWidget(self.crop_x_spin)
        self.crop_y_spin = QSpinBox()
        self.crop_y_spin.setRange(0, 16384)
        crop_row.addWidget(QLabel("Y"))
        crop_row.addWidget(self.crop_y_spin)
        crop_row.addStretch(1)
        geom_form.addLayout(crop_row, gr, 1)
        gr += 1

        inner_layout.addWidget(geom_box)

        # ---- Advanced filters ----
        filt_box = QGroupBox(tr("Advanced filters", "VideoProcessing"))
        filt_form = QGridLayout(filt_box)
        fr = 0

        filt_form.addWidget(
            QLabel(tr("Deinterlace:", "VideoProcessing")), fr, 0,
        )
        self.deint_combo = QComboBox()
        self.deint_combo.addItem(tr("Off", "VideoProcessing"), "")
        for name in DEINTERLACE_FILTERS:
            self.deint_combo.addItem(name, name)
        filt_form.addWidget(self.deint_combo, fr, 1)
        fr += 1

        filt_form.addWidget(
            QLabel(tr("HDR→SDR tone-map:", "VideoProcessing")), fr, 0,
        )
        self.tonemap_combo = QComboBox()
        self.tonemap_combo.addItem(tr("Off", "VideoProcessing"), "")
        for name in TONEMAP_METHODS:
            self.tonemap_combo.addItem(name, name)
        filt_form.addWidget(self.tonemap_combo, fr, 1)
        fr += 1

        filt_form.addWidget(
            QLabel(tr("Frame interpolation:", "VideoProcessing")), fr, 0,
        )
        self.interp_combo = QComboBox()
        self.interp_combo.addItem(tr("Off", "VideoProcessing"), None)
        for fps in INTERPOLATE_TARGETS:
            self.interp_combo.addItem(f"{fps} fps", fps)
        self.interp_combo.setToolTip(tr(
            "minterpolate synthesizes new frames. Very slow: expect "
            "10-100× the source duration even on modern hardware. "
            "Not recommended unless you specifically need smooth "
            "motion at a higher frame rate.",
            "VideoProcessing",
        ))
        filt_form.addWidget(self.interp_combo, fr, 1)
        fr += 1

        inner_layout.addWidget(filt_box)

        # ---- Split ----
        split_box = QGroupBox(tr("Split output", "VideoProcessing"))
        split_form = QGridLayout(split_box)
        sr = 0

        split_form.addWidget(
            QLabel(tr("Split mode:", "VideoProcessing")), sr, 0,
        )
        self.split_combo = QComboBox()
        self.split_combo.addItem(tr("Do not split", "VideoProcessing"), "none")
        self.split_combo.addItem(tr("By time", "VideoProcessing"), "time")
        self.split_combo.addItem(tr("By size", "VideoProcessing"), "size")
        self.split_combo.currentIndexChanged.connect(self._refresh_split_fields)
        split_form.addWidget(self.split_combo, sr, 1)
        sr += 1

        split_form.addWidget(QLabel(tr("Seconds per part:", "VideoProcessing")), sr, 0)
        self.split_seconds_spin = QSpinBox()
        self.split_seconds_spin.setRange(1, 86_400)
        self.split_seconds_spin.setValue(300)
        self.split_seconds_spin.setSuffix(" s")
        # V4: segment muxer cuts only at keyframes when the video
        # stream is copied. A 2-second target on a 4-second clip with
        # one keyframe produces one 4-second segment, not two 2-second
        # ones. Say so in the tooltip so the result isn't surprising.
        self.split_seconds_spin.setToolTip(tr(
            "Target length per part. With stream copy, cuts snap to the "
            "nearest keyframe, so actual part lengths may differ from "
            "the target. Re-encode the video to cut at exact times.",
            "VideoProcessing",
        ))
        split_form.addWidget(self.split_seconds_spin, sr, 1)
        sr += 1

        split_form.addWidget(QLabel(tr("Megabytes per part:", "VideoProcessing")), sr, 0)
        self.split_mb_spin = QSpinBox()
        self.split_mb_spin.setRange(1, 100_000)
        self.split_mb_spin.setValue(100)
        self.split_mb_spin.setSuffix(" MB")
        self.split_mb_spin.setToolTip(tr(
            "Target size per part. Cuts happen at keyframes with stream "
            "copy, so actual sizes may exceed the target - the next "
            "keyframe after the target is reached marks the cut.",
            "VideoProcessing",
        ))
        split_form.addWidget(self.split_mb_spin, sr, 1)
        sr += 1

        inner_layout.addWidget(split_box)
        inner_layout.addStretch(1)

        # -- Progress + log + buttons -----------------------------------
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        layout.addWidget(self.progress)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(120)
        layout.addWidget(self.log_view)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton(tr("Cancel", "VideoProcessing"))
        self.cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(self.cancel_btn)
        self.run_btn = QPushButton(tr("Process", "VideoProcessing"))
        self.run_btn.setProperty("variant", "accent")
        self.run_btn.clicked.connect(self._run)
        btn_row.addWidget(self.run_btn)
        close_btn = QPushButton(tr("Close", "VideoProcessing"))
        # A4: close() triggers closeEvent, which fires the "cancel the
        # current batch?" prompt when running. See the identical note
        # in audio_processing.py.
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._refresh_quality_fields()
        self._refresh_split_fields()
        # Hardware encoder detection happens on first open - the
        # subprocess call is ~50 ms but blocking it here avoids a
        # second worker thread.
        self._available_encoders = detect_hardware_encoders()
        self.hw_check.setEnabled(bool(self._available_encoders))
        if not self._available_encoders:
            self.hw_check.setToolTip(tr(
                "No hardware encoders found in this ffmpeg build.",
                "VideoProcessing",
            ))

    # ------------------------------------------------------------------
    # Reactive UI
    # ------------------------------------------------------------------

    def _refresh_quality_fields(self) -> None:
        self.crf_spin.setEnabled(self.crf_radio.isChecked())
        self.bitrate_spin.setEnabled(self.bitrate_radio.isChecked())
        self.size_spin.setEnabled(self.size_radio.isChecked())

    def _refresh_split_fields(self) -> None:
        mode = self.split_combo.currentData()
        self.split_seconds_spin.setEnabled(mode == "time")
        self.split_mb_spin.setEnabled(mode == "size")

    @staticmethod
    def _probe_key(path: str):
        try:
            stat = os.stat(path)
        except OSError:
            return None
        return (path, stat.st_mtime_ns, stat.st_size)

    def _cached_info(self, path: str) -> Optional[dict]:
        key = self._probe_key(path)
        return self._probe_cache.get(key) if key else None

    def _info_blocking(self, path: str) -> dict:
        """Probe info for `path`, from the cache when possible. Only used at
        the moment the user presses Start, never while they edit options."""
        info = self._cached_info(path)
        if info is None:
            info = probe_video_info(path, timeout=10)
            key = self._probe_key(path)
            if key:
                self._probe_cache[key] = info
        return info

    def _request_probe(self, path: str) -> None:
        """Probe `path` in the background, then refresh the estimate."""
        key = self._probe_key(path)
        if key is None or key in self._probe_cache or key in self._probe_pending:
            return
        self._probe_pending.add(key)

        def done(info) -> None:
            self._probe_pending.discard(key)
            self._probe_cache[key] = info or {}
            if _alive(self) and self._files and self._files[0] == path:
                self._refresh_estimate()

        def failed(_message) -> None:
            self._probe_pending.discard(key)
            self._probe_cache[key] = {}

        run_in_background(probe_video_info, path, 10, on_done=done, on_error=failed, pool=heavy_pool)

    def _refresh_estimate(self) -> None:
        """Update the "estimated output size" hint. Uses the first
        selected file's metadata for the source; in a batch the label
        says so. Never blocks: an unread file is probed in the background
        and the label refreshes when the answer arrives."""
        if not self._files:
            self.estimate_label.setText("")
            return
        first = self._files[0]
        info = self._cached_info(first)
        if info is None:
            self.estimate_label.setText(tr("Estimated output size: reading file...", "VideoProcessing"))
            self._request_probe(first)
            return
        if not info:
            self.estimate_label.setText("")
            return
        opts = self._read_options()
        size_mb = estimate_output_size_mb(opts, info)
        if size_mb is None:
            self.estimate_label.setText(
                tr("Estimated output size: unknown", "VideoProcessing"),
            )
        elif len(self._files) > 1:
            self.estimate_label.setText(
                tr("Estimated output size: ~{n:.1f} MB (based on the first file)",
                   "VideoProcessing").format(n=size_mb),
            )
        else:
            self.estimate_label.setText(
                tr("Estimated output size: ~{n:.1f} MB per file",
                   "VideoProcessing").format(n=size_mb),
            )

    # ------------------------------------------------------------------
    # Preset / file management
    # ------------------------------------------------------------------

    def _apply_preset(self, _index: int) -> None:
        name = self.preset_combo.currentData()
        if not name or name not in COMPRESSION_PRESETS:
            return
        preset = COMPRESSION_PRESETS[name]
        codec = preset.get("video_codec")
        if codec:
            idx = self.codec_combo.findData(codec)
            if idx >= 0:
                self.codec_combo.setCurrentIndex(idx)
        mode = preset.get("quality_mode", "crf")
        if mode == "crf":
            self.crf_radio.setChecked(True)
            self.crf_spin.setValue(int(preset.get("crf", 23)))
        if preset.get("force_yuv420p"):
            # Applied at run time via options.force_yuv420p; stored
            # on the preset dict, copied into the options below.
            pass

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Select video files", "VideoProcessing"),
            self._default_folder,
            tr("Video (*.mp4 *.mkv *.webm *.mov *.avi *.m4v *.ts *.wmv);;"
               "All files (*)", "VideoProcessing"),
        )
        if not paths:
            return
        for p in paths:
            if p not in self._files:
                self._files.append(p)
        self._refresh_files_label()
        self._refresh_estimate()

    def _clear_files(self) -> None:
        self._files = []
        self._refresh_files_label()
        self._refresh_estimate()

    def _refresh_files_label(self) -> None:
        n = len(self._files)
        if n == 0:
            self.files_label.setText(
                tr("No files selected", "VideoProcessing"),
            )
        elif n == 1:
            self.files_label.setText(Path(self._files[0]).name)
        else:
            self.files_label.setText(
                tr("{n} files selected", "VideoProcessing").format(n=n),
            )

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("Choose output folder", "VideoProcessing"),
            self.output_edit.text() or self._default_folder,
        )
        if folder:
            self.output_edit.setText(folder)

    # ------------------------------------------------------------------
    # Options snapshot
    # ------------------------------------------------------------------

    def _read_options(self) -> VideoProcessingOptions:
        mode = (
            "crf" if self.crf_radio.isChecked()
            else "bitrate" if self.bitrate_radio.isChecked()
            else "size"
        )
        preset_name = self.preset_combo.currentData()
        preset = COMPRESSION_PRESETS.get(preset_name or "", {}) if preset_name else {}
        return VideoProcessingOptions(
            video_codec=self.codec_combo.currentData() or "copy",
            quality_mode=mode,
            crf=int(self.crf_spin.value()),
            bitrate_kbps=(
                int(self.bitrate_spin.value())
                if self.bitrate_radio.isChecked() else None
            ),
            target_size_mb=(
                float(self.size_spin.value())
                if self.size_radio.isChecked() else None
            ),
            encoder_preset=preset.get("encoder_preset"),
            use_hardware_encoder=self.hw_check.isChecked()
                and self.hw_check.isEnabled(),
            target_width=self.width_spin.value() or None,
            target_height=self.height_spin.value() or None,
            scale_mode=self.scale_mode_combo.currentData() or "fit",
            target_fps=self.fps_spin.value() or None,
            rotate=int(self.rotate_combo.currentData() or 0),
            flip_horizontal=self.flip_h_check.isChecked(),
            flip_vertical=self.flip_v_check.isChecked(),
            crop_width=self.crop_width_spin.value() or None,
            crop_height=self.crop_height_spin.value() or None,
            crop_x=int(self.crop_x_spin.value()),
            crop_y=int(self.crop_y_spin.value()),
            split_mode=self.split_combo.currentData() or "none",
            split_seconds=(
                int(self.split_seconds_spin.value())
                if self.split_combo.currentData() == "time" else None
            ),
            split_size_mb=(
                int(self.split_mb_spin.value())
                if self.split_combo.currentData() == "size" else None
            ),
            tonemap_hdr=bool(self.tonemap_combo.currentData()),
            tonemap_method=self.tonemap_combo.currentData() or "zscale",
            deinterlace=bool(self.deint_combo.currentData()),
            deinterlace_filter=self.deint_combo.currentData() or "yadif",
            interpolate_to_fps=self.interp_combo.currentData(),
            force_yuv420p=bool(preset.get("force_yuv420p", False)),
            force_faststart=bool(preset.get("force_yuv420p", False)),
        )

    def _has_any_effect(self, opts: VideoProcessingOptions) -> bool:
        return any([
            opts.video_codec != "copy",
            opts.quality_mode == "size",
            opts.quality_mode == "bitrate" and opts.bitrate_kbps,
            opts.quality_mode == "crf" and opts.crf != 23 and opts.video_codec != "copy",
            bool(opts.target_width),
            bool(opts.target_height),
            bool(opts.target_fps),
            opts.rotate != 0,
            opts.flip_horizontal,
            opts.flip_vertical,
            bool(opts.crop_width),
            bool(opts.crop_height),
            opts.split_mode != "none",
            opts.tonemap_hdr,
            opts.deinterlace,
            bool(opts.interpolate_to_fps),
        ])

    # ------------------------------------------------------------------
    # Run / cancel
    # ------------------------------------------------------------------

    def _run(self) -> None:
        if self._running:
            return
        if not self._files:
            QMessageBox.information(
                self, tr("Video Processing", "VideoProcessing"),
                tr("Select at least one file first.", "VideoProcessing"),
            )
            return
        opts = self._read_options()
        if not self._has_any_effect(opts):
            QMessageBox.information(
                self, tr("Video Processing", "VideoProcessing"),
                tr(
                    "No processing options are enabled. Pick a preset, "
                    "adjust a setting, or change the codec.",
                    "VideoProcessing",
                ),
            )
            return

        # Item 40: warn about quality loss when a re-encode will occur.
        # Every file is checked: a batch can mix sources that could be copied
        # with ones that must be re-encoded, and the later ones lose quality
        # too. Probe results are cached, so this is quick after the estimate.
        needs_reencode = False
        for path in self._files:
            info = self._info_blocking(path)
            if info and not can_stream_copy(opts, info):
                needs_reencode = True
                break
        if needs_reencode and not self._confirm_quality_loss(opts):
            return

        # Item 41: hard confirmation for interpolation.
        if opts.interpolate_to_fps:
            if not self._confirm_interpolation(opts):
                return

        out_folder = self.output_edit.text().strip()
        if out_folder and not Path(out_folder).is_dir():
            QMessageBox.warning(
                self, tr("Video Processing", "VideoProcessing"),
                tr("Output folder does not exist: {p}", "VideoProcessing")
                    .format(p=out_folder),
            )
            return

        self._abort_event = threading.Event()
        self._running = True
        self.run_btn.setEnabled(False)
        self.cancel_btn.setText(tr("Cancel", "VideoProcessing"))
        self.log_view.clear()
        # Split mode is indeterminate.
        if opts.split_mode != "none":
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
        self._process_sequential(list(self._files), opts, out_folder)

    def _confirm_quality_loss(self, opts: VideoProcessingOptions) -> bool:
        reply = QMessageBox.question(
            self, tr("Re-encoding will lose some quality", "VideoProcessing"),
            tr(
                "The chosen settings require a full re-encode, which "
                "cannot preserve the source quality exactly.\n\n"
                "Use a low CRF value (18-20) for visually lossless "
                "output, or pick Copy as the codec and remove all "
                "filters for a no-loss remux.\n\nContinue?",
                "VideoProcessing",
            ),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _confirm_interpolation(self, opts: VideoProcessingOptions) -> bool:
        reply = QMessageBox.question(
            self, tr("Frame interpolation is slow", "VideoProcessing"),
            tr(
                "Frame interpolation (minterpolate) is very slow - often "
                "10-100× the source duration. A 10-minute video can take "
                "several hours.\n\nProceed?",
                "VideoProcessing",
            ),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _process_sequential(self, files: list, opts: VideoProcessingOptions,
                             out_folder: str) -> None:
        self._current_files = files
        self._current_index = 0
        self._current_opts = opts
        self._current_out = out_folder
        self._success_count = 0
        self._fail_count = 0
        # A4: dedupe output names for the batch (see the identical
        # note in audio_processing._process_sequential).
        self._used_output_names: set = set()
        self._next_file()

    def _unique_output_path(self, src: str) -> str:
        """Return a non-colliding output path for `src`.

        Two files named song.mp4 in different input folders would map
        to the same output path (song.mp4) when the output folder is
        set; de-duplicate here by appending _1, _2, ... until unique.
        Extracted as a method so the dedup can be unit-tested without
        starting a real ffmpeg subprocess."""
        if not self._current_out:
            return src
        from core.queue_manager import unique_output_path
        return str(unique_output_path(
            self._current_out, src, self._used_output_names,
        ))

    def _next_file(self) -> None:
        if self._abort_event is not None and self._abort_event.is_set():
            self._finish_batch(canceled=True)
            return
        if self._current_index >= len(self._current_files):
            self._finish_batch(canceled=False)
            return

        src = self._current_files[self._current_index]
        dst = self._unique_output_path(src)
        if self._current_opts.split_mode == "none":
            self.progress.setValue(0)
        self._append_log(
            tr("[{i}/{n}] Processing: {name}", "VideoProcessing").format(
                i=self._current_index + 1, n=len(self._current_files),
                name=Path(src).name,
            )
        )

        opts = self._current_opts
        abort_event = self._abort_event

        def progress_cb(pct: float) -> None:
            self._signals.progress.emit(int(pct))

        def worker():
            try:
                result = run_video_processing(
                    opts, src, dst, abort_event=abort_event,
                    on_progress=progress_cb,
                )
            except Exception as e:  # noqa: BLE001
                result = {
                    "ok": False, "aborted": False,
                    "error": f"Unexpected error: {e}",
                    "output_path": dst, "outputs": [],
                }
            self._signals.done.emit(result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_file_done(self, result: dict) -> None:
        # V1: surface any silent encoder substitutions before the
        # outcome line so the user understands why their "Copy"
        # request is actually an H.264 encode.
        for note in result.get("notes", []):
            self._append_log(f"  {note}")
        if result.get("aborted"):
            self._append_log(
                tr("Canceled: {name}", "VideoProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                )
            )
            self._finish_batch(canceled=True)
            return
        if result.get("ok"):
            self._success_count += 1
            outputs = result.get("outputs") or [result.get("output_path")]
            if len(outputs) == 1:
                self._append_log(
                    tr("Done: {path}", "VideoProcessing").format(
                        path=outputs[0],
                    )
                )
            else:
                self._append_log(
                    tr("Done: {n} files written to {folder}",
                       "VideoProcessing").format(
                        n=len(outputs),
                        folder=str(Path(outputs[0]).parent),
                    )
                )
        else:
            self._fail_count += 1
            self._append_log(
                tr("Failed: {name} - {error}", "VideoProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                    error=result.get("error") or "unknown error",
                )
            )
        self._current_index += 1
        self._next_file()

    def _finish_batch(self, canceled: bool) -> None:
        self._running = False
        self._abort_event = None
        self.run_btn.setEnabled(True)
        self.cancel_btn.setText(tr("Cancel", "VideoProcessing"))
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        if canceled:
            self._append_log(tr("Batch canceled.", "VideoProcessing"))
        else:
            self._append_log(
                tr("Batch complete: {ok} done, {fail} failed.",
                   "VideoProcessing").format(
                    ok=self._success_count, fail=self._fail_count,
                )
            )

    def _cancel(self) -> None:
        if self._running and self._abort_event is not None:
            self._abort_event.set()
            self.cancel_btn.setText(tr("Canceling...", "VideoProcessing"))

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    # ------------------------------------------------------------------
    # Close behaviour
    # ------------------------------------------------------------------

    def reject(self) -> None:
        """Escape, the window's X and Close all end up here (QDialog.closeEvent
        calls reject), so cancelling a running batch is handled in one place.
        Before, only the X button set the abort flag; Escape hid the dialog
        and left the FFmpeg worker running."""
        if self._running and self._abort_event is not None:
            reply = QMessageBox.question(
                self, tr("Processing in progress", "VideoProcessing"),
                tr("Cancel the current batch and close?", "VideoProcessing"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            self._abort_event.set()
        super().reject()

# ============================================================================
# audio_processing_dialog - AudioProcessingDialog: Qt widget layer for core.media.
# ============================================================================


class AudioProcessingDialog(QDialog):
    """Tools-page dialog: pick files, choose processing options, run.

    Processes files sequentially. Cancels via an abort_event that the
    runner checks every 250 ms, so a long re-encode is interrupted
    within a quarter second of the click.

    A profile combo at the top populates all option fields as a
    bundle (item 30); the individual fields stay editable afterward.
    """

    # Cross-thread signals: the worker thread and the ffmpeg pipe
    # reader both emit into these; Qt auto-queues them to the main
    # thread where the slots run. QTimer.singleShot was used before,
    # but it schedules on the *calling* thread's event loop - which
    # the worker thread doesn't have - so the callbacks never fired
    # and the dialog stayed "running" forever.


    def __init__(self, parent=None, default_folder: str = ""):
        super().__init__(parent)
        self._signals = _DialogSignals()
        self.setWindowTitle(tr("Audio Processing", "AudioProcessing"))
        self.resize(760, 780)
        self._default_folder = default_folder
        self._files: list = []
        self._abort_event: Optional[threading.Event] = None
        self._running = False
        # L1: profile-carried value for AudioProcessingOptions
        # .silence_min_duration, which the pipeline currently ignores.
        # Preserved so a future refine pass (e.g. "only trim silences
        # longer than N") can consume it without a format migration.
        self._silence_min_duration: float = 0.5
        self._build()
        self._signals.progress.connect(self.progress.setValue)
        self._signals.done.connect(self._on_file_done)
        self.finished.connect(self.deleteLater)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)

        # -- File picker + list -----------------------------------------
        files_box = QGroupBox(tr("Files", "AudioProcessing"))
        files_layout = QVBoxLayout(files_box)
        row = QHBoxLayout()
        self.files_label = QLabel(tr("No files selected", "AudioProcessing"))
        row.addWidget(self.files_label, 1)
        add_btn = QPushButton(tr("Add files...", "AudioProcessing"))
        add_btn.clicked.connect(self._add_files)
        row.addWidget(add_btn)
        clear_btn = QPushButton(tr("Clear", "AudioProcessing"))
        clear_btn.clicked.connect(self._clear_files)
        row.addWidget(clear_btn)
        files_layout.addLayout(row)

        out_row = QHBoxLayout()
        out_row.addWidget(QLabel(tr("Output:", "AudioProcessing")))
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(
            tr("Same folder as each input (default)", "AudioProcessing"),
        )
        out_row.addWidget(self.output_edit, 1)
        browse_out = QPushButton(tr("Browse...", "AudioProcessing"))
        browse_out.clicked.connect(self._browse_output)
        out_row.addWidget(browse_out)
        files_layout.addLayout(out_row)
        layout.addWidget(files_box)

        # -- Profiles + option controls ---------------------------------
        options_box = QGroupBox(tr("Processing", "AudioProcessing"))
        options_layout = QVBoxLayout(options_box)

        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel(tr("Profile:", "AudioProcessing")))
        self.profile_combo = QComboBox()
        self.profile_combo.addItem(tr("(custom)", "AudioProcessing"), None)
        for name in AUDIO_PROCESSING_PROFILES:
            self.profile_combo.addItem(name, name)
        self.profile_combo.currentIndexChanged.connect(self._apply_profile)
        profile_row.addWidget(self.profile_combo, 1)
        options_layout.addLayout(profile_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        inner = QWidget()
        form = QFormLayout(inner)
        scroll.setWidget(inner)
        options_layout.addWidget(scroll, 1)

        # Item 23: channels.
        self.channels_combo = QComboBox()
        self.channels_combo.addItem(tr("Keep", "AudioProcessing"), None)
        self.channels_combo.addItem(tr("Mono (1)", "AudioProcessing"), 1)
        self.channels_combo.addItem(tr("Stereo (2)", "AudioProcessing"), 2)
        form.addRow(tr("Channels:", "AudioProcessing"), self.channels_combo)

        self.channel_map_edit = QLineEdit()
        self.channel_map_edit.setPlaceholderText(
            tr("Optional FFmpeg pan expression", "AudioProcessing")
        )
        self.channel_map_edit.setToolTip(tr(
            "Advanced: a raw FFmpeg pan filter, e.g. "
            "\"stereo|c0=FL|c1=FR\" or \"mono|c0=0.5*FL+0.5*FR\". "
            "Overrides the Channels dropdown.",
            "AudioProcessing",
        ))
        form.addRow(tr("Channel map:", "AudioProcessing"), self.channel_map_edit)

        # Item 24: sample rate.
        self.sample_rate_combo = QComboBox()
        self.sample_rate_combo.addItem(tr("Keep", "AudioProcessing"), None)
        for rate in (8000, 22050, 44100, 48000, 96000):
            self.sample_rate_combo.addItem(f"{rate} Hz", rate)
        form.addRow(tr("Sample rate:", "AudioProcessing"), self.sample_rate_combo)

        # Item 25: volume.
        self.volume_spin = QDoubleSpinBox()
        self.volume_spin.setRange(-30.0, 30.0)
        self.volume_spin.setSingleStep(0.5)
        self.volume_spin.setSuffix(" dB")
        form.addRow(tr("Volume adjustment:", "AudioProcessing"), self.volume_spin)

        # Item 26: fades.
        self.fade_in_spin = QDoubleSpinBox()
        self.fade_in_spin.setRange(0.0, 60.0)
        self.fade_in_spin.setSuffix(" s")
        self.fade_in_spin.setSingleStep(0.1)
        form.addRow(tr("Fade in:", "AudioProcessing"), self.fade_in_spin)

        self.fade_out_spin = QDoubleSpinBox()
        self.fade_out_spin.setRange(0.0, 60.0)
        self.fade_out_spin.setSuffix(" s")
        self.fade_out_spin.setSingleStep(0.1)
        form.addRow(tr("Fade out:", "AudioProcessing"), self.fade_out_spin)

        # Item 27: silence trim.
        self.trim_silence_check = QCheckBox(
            tr("Trim leading and trailing silence", "AudioProcessing")
        )
        form.addRow(self.trim_silence_check)

        self.silence_threshold_spin = QDoubleSpinBox()
        self.silence_threshold_spin.setRange(-90.0, -10.0)
        self.silence_threshold_spin.setValue(-50.0)
        self.silence_threshold_spin.setSuffix(" dB")
        form.addRow(tr("Silence threshold:", "AudioProcessing"),
                    self.silence_threshold_spin)

        # L1: the "min silence duration" spin box has been removed.
        # silenceremove has no "only trim silences longer than N"
        # semantic that doesn't also eat N seconds of audio off each
        # edge (that was the A1 regression), and the double-reverse
        # pattern's start_duration is a lookahead, not a threshold.
        # Rather than leave a dead control, the value is tracked as a
        # non-UI attribute (_silence_min_duration) so loaded profiles
        # still round-trip. See _populate_from_options / _read_options.

        # Item 28: loudness.
        self.loudnorm_check = QCheckBox(
            tr("Normalize loudness (EBU R128)", "AudioProcessing")
        )
        self.loudnorm_check.setToolTip(tr(
            "Two-pass normalisation to a target loudness. Output volume "
            "is altered - distinct from ReplayGain, which only writes tags.",
            "AudioProcessing",
        ))
        form.addRow(self.loudnorm_check)

        self.loudnorm_target_spin = QDoubleSpinBox()
        self.loudnorm_target_spin.setRange(-30.0, -5.0)
        self.loudnorm_target_spin.setValue(-16.0)
        self.loudnorm_target_spin.setSuffix(" LUFS")
        form.addRow(tr("Target loudness:", "AudioProcessing"),
                    self.loudnorm_target_spin)

        self.loudnorm_tp_spin = QDoubleSpinBox()
        self.loudnorm_tp_spin.setRange(-10.0, 0.0)
        self.loudnorm_tp_spin.setValue(-1.5)
        self.loudnorm_tp_spin.setSuffix(" dBTP")
        form.addRow(tr("True peak limit:", "AudioProcessing"),
                    self.loudnorm_tp_spin)

        # Item 29: ReplayGain.
        self.rg_check = QCheckBox(
            tr("Write ReplayGain tags (non-destructive)", "AudioProcessing")
        )
        self.rg_check.setToolTip(tr(
            "Analyzes the final audio with EBU R128 and writes "
            "REPLAYGAIN_TRACK_GAIN / REPLAYGAIN_TRACK_PEAK tags. "
            "Volume is not altered - player support varies by format.",
            "AudioProcessing",
        ))
        form.addRow(self.rg_check)

        layout.addWidget(options_box)

        # -- Progress + log ---------------------------------------------
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        layout.addWidget(self.progress)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(120)
        layout.addWidget(self.log_view)

        # -- Buttons ----------------------------------------------------
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton(tr("Cancel", "AudioProcessing"))
        self.cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(self.cancel_btn)
        self.run_btn = QPushButton(tr("Process", "AudioProcessing"))
        self.run_btn.setProperty("variant", "accent")
        self.run_btn.clicked.connect(self._run)
        btn_row.addWidget(self.run_btn)
        close_btn = QPushButton(tr("Close", "AudioProcessing"))
        # A4: close() triggers closeEvent, which fires the "cancel the
        # current batch?" prompt when running. reject() skips closeEvent
        # entirely, so a click on Close during a long batch silently
        # discarded the in-progress work with no confirmation.
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    # ------------------------------------------------------------------
    # File management
    # ------------------------------------------------------------------

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Select audio files", "AudioProcessing"),
            self._default_folder,
            tr("Media (*.mp3 *.m4a *.aac *.opus *.ogg *.oga *.flac *.wav "
               "*.mp4 *.mkv *.webm);;All files (*)",
               "AudioProcessing"),
        )
        if not paths:
            return
        for p in paths:
            if p not in self._files:
                self._files.append(p)
        self._refresh_files_label()

    def _clear_files(self) -> None:
        self._files = []
        self._refresh_files_label()

    def _refresh_files_label(self) -> None:
        n = len(self._files)
        if n == 0:
            self.files_label.setText(tr("No files selected", "AudioProcessing"))
        elif n == 1:
            self.files_label.setText(Path(self._files[0]).name)
        else:
            self.files_label.setText(
                tr("{n} files selected", "AudioProcessing").format(n=n)
            )

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("Choose output folder", "AudioProcessing"),
            self.output_edit.text() or self._default_folder,
        )
        if folder:
            self.output_edit.setText(folder)

    # ------------------------------------------------------------------
    # Profile application
    # ------------------------------------------------------------------

    def _apply_profile(self, _index: int) -> None:
        name = self.profile_combo.currentData()
        if not name or name not in AUDIO_PROCESSING_PROFILES:
            return
        opts = AUDIO_PROCESSING_PROFILES[name]
        self._populate_from_options(opts)

    def _populate_from_options(self, opts: AudioProcessingOptions) -> None:
        # Channels
        idx = self.channels_combo.findData(opts.channels)
        self.channels_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_map_edit.setText(opts.channel_map or "")
        # Sample rate
        idx = self.sample_rate_combo.findData(opts.sample_rate)
        self.sample_rate_combo.setCurrentIndex(idx if idx >= 0 else 0)
        # Volume
        self.volume_spin.setValue(opts.volume_db)
        # Fades
        self.fade_in_spin.setValue(opts.fade_in_seconds)
        self.fade_out_spin.setValue(opts.fade_out_seconds)
        # Silence trim
        self.trim_silence_check.setChecked(opts.trim_silence)
        self.silence_threshold_spin.setValue(opts.silence_threshold_db)
        # L1: spin box removed; value preserved for profile round-trip.
        self._silence_min_duration = opts.silence_min_duration
        # Loudness
        self.loudnorm_check.setChecked(opts.loudnorm_target_lufs is not None)
        if opts.loudnorm_target_lufs is not None:
            self.loudnorm_target_spin.setValue(opts.loudnorm_target_lufs)
        self.loudnorm_tp_spin.setValue(opts.loudnorm_true_peak)
        # ReplayGain
        self.rg_check.setChecked(opts.write_replaygain)

    def _read_options(self) -> AudioProcessingOptions:
        return AudioProcessingOptions(
            channels=self.channels_combo.currentData(),
            channel_map=self.channel_map_edit.text().strip() or None,
            sample_rate=self.sample_rate_combo.currentData(),
            volume_db=float(self.volume_spin.value()),
            fade_in_seconds=float(self.fade_in_spin.value()),
            fade_out_seconds=float(self.fade_out_spin.value()),
            trim_silence=self.trim_silence_check.isChecked(),
            silence_threshold_db=float(self.silence_threshold_spin.value()),
            # L1: carried from the loaded profile (or the 0.5 default);
            # not exposed in the UI because the current trim filter
            # ignores it.
            silence_min_duration=self._silence_min_duration,
            loudnorm_target_lufs=(
                self.loudnorm_target_spin.value()
                if self.loudnorm_check.isChecked() else None
            ),
            loudnorm_true_peak=float(self.loudnorm_tp_spin.value()),
            write_replaygain=self.rg_check.isChecked(),
        )

    # ------------------------------------------------------------------
    # Run / cancel
    # ------------------------------------------------------------------

    def _run(self) -> None:
        if self._running:
            return
        if not self._files:
            QMessageBox.information(
                self, tr("Audio Processing", "AudioProcessing"),
                tr("Select at least one file first.", "AudioProcessing"),
            )
            return
        opts = self._read_options()
        if not self._has_any_effect(opts):
            QMessageBox.information(
                self, tr("Audio Processing", "AudioProcessing"),
                tr(
                    "No processing options are enabled. Pick a profile, "
                    "adjust a setting, or choose ReplayGain to write tags.",
                    "AudioProcessing",
                ),
            )
            return

        out_folder = self.output_edit.text().strip()
        if out_folder and not Path(out_folder).is_dir():
            QMessageBox.warning(
                self, tr("Audio Processing", "AudioProcessing"),
                tr("Output folder does not exist: {p}", "AudioProcessing")
                    .format(p=out_folder),
            )
            return

        self._abort_event = threading.Event()
        self._running = True
        self.run_btn.setEnabled(False)
        self.cancel_btn.setText(tr("Cancel", "AudioProcessing"))
        self.log_view.clear()
        self._process_sequential(list(self._files), opts, out_folder)

    def _has_any_effect(self, opts: AudioProcessingOptions) -> bool:
        return any([
            opts.channels is not None,
            bool(opts.channel_map),
            opts.sample_rate is not None,
            abs(opts.volume_db) > 0.01,
            opts.fade_in_seconds > 0.0,
            opts.fade_out_seconds > 0.0,
            opts.trim_silence,
            opts.loudnorm_target_lufs is not None,
            opts.write_replaygain,
        ])

    def _process_sequential(self, files: list, opts: AudioProcessingOptions,
                             out_folder: str) -> None:
        """Process one file at a time via a background thread so the
        dialog stays responsive. Each file completes or fails before
        the next begins; a failure does not stop the batch."""
        self._current_files = files
        self._current_index = 0
        self._current_opts = opts
        self._current_out = out_folder
        self._success_count = 0
        self._fail_count = 0
        # A4: track output names for the batch. Two inputs with the
        # same basename (e.g. /a/song.mp3 and /b/song.mp3) would both
        # map to <out>/song.mp3, so the second silently overwrote the
        # first. Deduplicate with _1, _2 suffixes on clash.
        self._used_output_names: set = set()
        self._next_file()

    def _next_file(self) -> None:
        if self._abort_event is not None and self._abort_event.is_set():
            self._finish_batch(canceled=True)
            return
        if self._current_index >= len(self._current_files):
            self._finish_batch(canceled=False)
            return

        src = self._current_files[self._current_index]
        out_folder = self._current_out
        if out_folder:
            from core.queue_manager import unique_output_path
            dst = str(unique_output_path(out_folder, src, self._used_output_names))
        else:
            dst = src  # in-place (temp file + atomic rename inside runner)
        self.progress.setValue(0)
        self._append_log(
            tr("[{i}/{n}] Processing: {name}", "AudioProcessing").format(
                i=self._current_index + 1, n=len(self._current_files),
                name=Path(src).name,
            )
        )

        opts = self._current_opts
        abort_event = self._abort_event

        def progress_cb(pct: float) -> None:
            # Called from the ffmpeg pipe-reader thread. Signal.emit
            # is thread-safe; Qt auto-queues to the main thread where
            # progress.setValue runs.
            self._signals.progress.emit(int(pct))

        def worker():
            try:
                result = run_audio_processing(
                    opts, src, dst, abort_event=abort_event,
                    on_progress=progress_cb,
                )
            except Exception as e:  # noqa: BLE001
                # An exception in run_audio_processing would otherwise
                # propagate into the (daemon) thread and vanish - the
                # dialog would hang forever waiting for _done_signal.
                result = {
                    "ok": False, "aborted": False,
                    "error": f"Unexpected error: {e}",
                    "output_path": dst,
                }
            self._signals.done.emit(result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_file_done(self, result: dict) -> None:
        if result.get("aborted"):
            self._append_log(
                tr("Canceled: {name}", "AudioProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                )
            )
            self._finish_batch(canceled=True)
            return
        if result.get("ok"):
            self._success_count += 1
            self._append_log(
                tr("Done: {path}", "AudioProcessing").format(
                    path=result.get("output_path", ""),
                )
            )
        else:
            self._fail_count += 1
            self._append_log(
                tr("Failed: {name} - {error}", "AudioProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                    error=result.get("error") or "unknown error",
                )
            )
        self._current_index += 1
        self._next_file()

    def _finish_batch(self, canceled: bool) -> None:
        self._running = False
        self._abort_event = None
        self.run_btn.setEnabled(True)
        self.cancel_btn.setText(tr("Cancel", "AudioProcessing"))
        self.progress.setValue(0)
        if canceled:
            self._append_log(tr("Batch canceled.", "AudioProcessing"))
        else:
            self._append_log(
                tr("Batch complete: {ok} done, {fail} failed.",
                   "AudioProcessing").format(
                    ok=self._success_count, fail=self._fail_count,
                )
            )

    def _cancel(self) -> None:
        if self._running and self._abort_event is not None:
            self._abort_event.set()
            self.cancel_btn.setText(tr("Canceling...", "AudioProcessing"))

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    # ------------------------------------------------------------------
    # Close behaviour
    # ------------------------------------------------------------------

    def reject(self) -> None:
        """Escape, the window's X and Close all end up here (QDialog.closeEvent
        calls reject), so cancelling a running batch is handled in one place.
        Before, only the X button set the abort flag; Escape hid the dialog
        and left the FFmpeg worker running."""
        if self._running and self._abort_event is not None:
            reply = QMessageBox.question(
                self, tr("Processing in progress", "AudioProcessing"),
                tr("Cancel the current batch and close?", "AudioProcessing"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            self._abort_event.set()
        super().reject()

# ============================================================================
# media_tools_dialog - media_tools dialogs: Qt UI layer over core.media,
# ============================================================================

class _MediaFileDialog(QDialog):
    def __init__(self, title: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 520)
        self.setMinimumSize(580, 400)

        layout = QVBoxLayout(self)
        file_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(tr("Choose a media file...", "MediaTools"))
        file_row.addWidget(self.path_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_input)
        file_row.addWidget(browse)
        layout.addLayout(file_row)

        self.run_button = QPushButton(tr("Inspect", "MediaTools"))
        self.run_button.setProperty("variant", "accent")
        self.run_button.clicked.connect(self._run)
        layout.addWidget(self.run_button, 0)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)
        # L10: defer-free on close. Subclasses (MediaInspectorDialog,
        # FFprobeDialog) and this base are all exec()'d from the Tools
        # page repeatedly; without this they accumulate as children of
        # the main window for the rest of the session. deleteLater is
        # deferred one event-loop tick, so callers that read state
        # immediately after exec() still work.
        self.finished.connect(self.deleteLater)
        # Every probe gets a number; editing the path invalidates the one in
        # flight so a late answer for the OLD file can never fill the dialog
        # (and the Export buttons) while a different path is showing.
        self._request_id = 0
        self.path_edit.textChanged.connect(self._path_changed)

    def _path_changed(self, _text: str) -> None:
        self._request_id += 1
        self.run_button.setEnabled(True)

    def _current(self, request_id: int, handler):
        """Wrap `handler` so it only runs if `request_id` is still the latest."""
        def call(value):
            if _alive(self) and request_id == self._request_id:
                handler(value)
        return call

    def _browse_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self.path_edit.setText(path)

    def _run(self) -> bool:
        """Dispatches a background probe. Returns True if a probe was
        actually started, False on validation failure.

        L12: the return value lets MediaInspectorDialog add its
        loading tab only after validation succeeds, instead of
        leaving a permanent fake loading tab on a bad path. Before
        this, the inspector added the tab unconditionally, then
        super()._run() showed the warning and returned without
        touching self.tabs - so the tab survived and there was no
        visible way to recover except typing a valid path."""
        path = self.path_edit.text().strip()
        if not path or not Path(path).is_file():
            QMessageBox.warning(self, tr("Media file required", "MediaTools"), tr("Choose an existing media file.", "MediaTools"))
            return False
        self.run_button.setEnabled(False)
        self.output.setPlainText(tr("Reading media streams...", "MediaTools"))
        self._request_id += 1
        run_in_background(
            probe_media_file, path,
            on_done=self._current(self._request_id, self._show_result),
            on_error=self._current(self._request_id, self._show_error),
            pool=heavy_pool,
        )
        return True
    
    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(self._format_result(data))

    def _show_error(self, message: str) -> None:
        self.run_button.setEnabled(True)
        self.output.setPlainText(tr("Inspection failed:\n{error}", "MediaTools").format(error=message))

    def _format_result(self, data: dict) -> str:
        raise NotImplementedError


class MediaInspectorDialog(_MediaFileDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("Media Inspector", "MediaTools"), parent)
        self.inspector_sections = {}
        layout = self.layout()
        layout.removeWidget(self.output)
        self.output.hide()

        self.tabs = QTabWidget()
        layout.insertWidget(2, self.tabs, 1)
        self.copy_button = QPushButton(tr("Copy technical information", "MediaTools"))
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_technical_information)
        self.export_button = QPushButton(tr("Export media report...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_media_report)
        action_row = QHBoxLayout()
        action_row.addWidget(self.copy_button)
        action_row.addWidget(self.export_button)
        action_row.addStretch(1)
        layout.insertLayout(3, action_row)
        self.path_edit.textChanged.connect(self._invalidate_report)

    def _invalidate_report(self, _text: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def _clear_inspector_tabs(self) -> None:
        while self.tabs.count():
            page = self.tabs.widget(0)
            self.tabs.removeTab(0)
            page.deleteLater()

    def _run(self) -> None:
        self._invalidate_report(self.path_edit.text())
        self._clear_inspector_tabs()
        # L12: only add the "Reading..." tab if validation actually
        # passed. super()._run() is where the file path is checked;
        # adding the tab before that check left a permanent fake
        # loading state on a missing file - the warning was shown,
        # super()._run() returned early without touching self.tabs,
        # and copy/export stayed disabled with no visible way to
        # recover except typing a valid path.
        if not super()._run():
            return
        loading = QTextEdit()
        loading.setReadOnly(True)
        loading.setPlainText(tr("Reading media streams...", "MediaTools"))
        self.tabs.addTab(loading, tr("Technical Summary", "MediaTools"))

    def _show_result(self, data: dict) -> None:
        self.run_button.setEnabled(True)
        self.inspector_sections = build_media_inspector_sections(data)
        self._clear_inspector_tabs()
        for title, content in self.inspector_sections.items():
            view = QTextEdit()
            view.setReadOnly(True)
            view.setLineWrapMode(QTextEdit.NoWrap)
            view.setPlainText(content)
            self.tabs.addTab(view, tr(title, "MediaTools"))
        self.copy_button.setEnabled(True)
        self.export_button.setEnabled(True)

    def _show_error(self, message: str) -> None:
        self.inspector_sections = {}
        self.copy_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.run_button.setEnabled(True)
        self._clear_inspector_tabs()
        error_view = QTextEdit()
        error_view.setReadOnly(True)
        error_view.setPlainText(
            tr("Inspection failed:\n{error}", "MediaTools").format(error=message)
        )
        self.tabs.addTab(error_view, tr("Technical Summary", "MediaTools"))

    def _copy_technical_information(self) -> None:
        summary = self.inspector_sections.get("Technical Summary")
        if summary:
            QApplication.clipboard().setText(summary)

    def _export_media_report(self) -> None:
        if not self.inspector_sections:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".media-report.txt"))
        destination, _ = QFileDialog.getSaveFileName(
            self, tr("Export media report", "MediaTools"), default_path,
            tr("Text files (*.txt);;All files (*)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_media_report(self.inspector_sections, destination)
        except OSError as error:
            QMessageBox.critical(self, tr("Export media report", "MediaTools"), str(error))
            return
        QMessageBox.information(
            self, tr("Export media report", "MediaTools"),
            tr("Media report exported to:\n{path}", "MediaTools").format(path=destination),
        )

    def _format_result(self, data: dict) -> str:
        return summarize_probe(data)


class FFprobeDialog(_MediaFileDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("FFprobe", "MediaTools"), parent)
        self.run_button.setText(tr("Read probe data", "MediaTools"))
        self.probe_data = None

        self.version_label = QLabel()
        self.version_label.setProperty("role", "muted")
        self.version_label.setWordWrap(True)
        self.version_label.setText(ffprobe_version())
        self.layout().insertWidget(1, self.version_label)

        self.export_button = QPushButton(tr("Export JSON...", "MediaTools"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_json)
        self.layout().insertWidget(3, self.export_button)
        self.path_edit.textChanged.connect(self._invalidate_probe_data)

    def _invalidate_probe_data(self, _text: str) -> None:
        self.probe_data = None
        self.export_button.setEnabled(False)

    def _run(self) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._run()

    def _show_result(self, data: dict) -> None:
        self.probe_data = data
        self.export_button.setEnabled(True)
        super()._show_result(data)

    def _show_error(self, message: str) -> None:
        self._invalidate_probe_data(self.path_edit.text())
        super()._show_error(message)

    def _export_json(self) -> None:
        if self.probe_data is None:
            return
        source = Path(self.path_edit.text().strip())
        default_path = str(source.with_suffix(".ffprobe.json"))
        destination, _ = QFileDialog.getSaveFileName(
            self, tr("Export FFprobe JSON", "MediaTools"), default_path,
            tr("JSON files (*.json)", "MediaTools"),
        )
        if not destination:
            return
        try:
            export_probe_json(self.probe_data, destination)
        except OSError as error:
            QMessageBox.critical(
                self, tr("Export FFprobe JSON", "MediaTools"), str(error),
            )
            return
        self.output.setPlainText(
            tr("FFprobe JSON exported to:\n{path}", "MediaTools").format(path=destination)
            + "\n\n" + self._format_result(self.probe_data)
        )

    def _format_result(self, data: dict) -> str:
        return json.dumps(data, indent=2, ensure_ascii=False)

class DuplicateFilesDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Duplicate File Finder", "MediaTools"))
        self.resize(700, 480)

        layout = QVBoxLayout(self)
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(tr("Choose a folder to scan...", "MediaTools"))
        folder_row.addWidget(self.folder_edit, 1)
        browse = QPushButton(tr("Browse...", "MediaTools"))
        browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        self.recursive_check = QCheckBox(tr("Include subfolders", "MediaTools"))
        self.recursive_check.setChecked(True)
        layout.addWidget(self.recursive_check)
        self.scan_button = QPushButton(tr("Find duplicates", "MediaTools"))
        self.scan_button.setProperty("variant", "accent")
        self.scan_button.clicked.connect(self._scan)
        layout.addWidget(self.scan_button)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText(tr("Duplicate groups will appear here. Nothing is deleted.", "MediaTools"))
        layout.addWidget(self.output, 1)
        self.finished.connect(self.deleteLater)
        # Changing the folder drops the scan in flight (its answer would
        # describe the old folder) and lets the user scan again.
        self._scan_id = 0
        self.folder_edit.textChanged.connect(self._folder_changed)

    def _folder_changed(self, _text: str) -> None:
        self._scan_id += 1
        self.scan_button.setEnabled(True)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Select folder to scan", "MediaTools"))
        if folder:
            self.folder_edit.setText(folder)

    def _scan(self) -> None:
        folder = self.folder_edit.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.warning(self, tr("Folder required", "MediaTools"), tr("Choose an existing folder to scan.", "MediaTools"))
            return
        self.scan_button.setEnabled(False)
        self.output.setPlainText(tr("Scanning filenames and file contents...", "MediaTools"))
        self._scan_id += 1
        scan_id = self._scan_id

        def only_latest(handler):
            return lambda value: handler(value) if _alive(self) and scan_id == self._scan_id else None

        # M40: a new scan (or closing the dialog) cancels the one still running.
        previous = getattr(self, "_scan_abort", None)
        if previous is not None:
            previous.set()
        self._scan_abort = threading.Event()
        self.finished.connect(self._scan_abort.set)
        run_in_background(
            find_duplicate_files, folder, self.recursive_check.isChecked(),
            abort_event=self._scan_abort,
            on_done=only_latest(self._show_results),
            on_error=only_latest(self._scan_failed), pool=heavy_pool,
        )

    def _show_results(self, result: dict) -> None:
        self.scan_button.setEnabled(True)
        lines = []
        for group in result["groups"]:
            label = (
                tr("Same filename (not necessarily same content)", "MediaTools")
                if group["kind"] == "filename"
                else tr("Byte-identical content (SHA-256)", "MediaTools")
            )
            lines.append(f"{label}:")
            if group.get("sha256"):
                lines.append(f"  SHA-256: {group['sha256']}")
            lines.extend(f"  {path}" for path in group["files"])
            # 2.2: a "keep best quality" suggestion per group. Advisory
            # only - the dialog never deletes anything, so the label
            # makes clear this is a starting point, not an action.
            suggestion = _suggest_keeper(group)
            if suggestion:
                lines.append(
                    tr("  Suggested keeper: {path}", "MediaTools").format(
                        path=suggestion)
                )
            lines.append("")
        if result["unreadable"]:
            lines.append(tr("Could not read {count} file(s):", "MediaTools").format(count=len(result["unreadable"])))
            lines.extend(f"  {item['path']}: {item['error']}" for item in result["unreadable"])
        if not lines:
            lines.append(tr("No duplicates found.", "MediaTools"))
        self.output.setPlainText("\n".join(lines))

    def _scan_failed(self, message: str) -> None:
        self.scan_button.setEnabled(True)
        self.output.setPlainText(tr("Duplicate scan failed: {error}", "MediaTools").format(error=message))


class MetadataEditorDialog(QDialog):
    """Metadata tag editor.

    _FIELDS is built on demand rather than as a class attribute: the
    tr() calls inside it run at class-definition time otherwise, and
    this module can be imported before a QTranslator has been
    installed. The list is short and this is called at most once per
    dialog construction, so the recompute is free."""

    @classmethod
    def _fields(cls) -> tuple:
        return tuple(
            (field, tr(label, "MediaTools"), tag)
            for field, tag, label in METADATA_FIELDS
        )

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Metadata Editor", "MediaTools"))
        self.resize(720, 790)
        self.setMinimumSize(600, 560)

        layout = QVBoxLayout(self)
        source_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(tr("Original media file", "MediaTools"))
        self.source_edit.textEdited.connect(self._clear_batch_selection)
        source_row.addWidget(self.source_edit, 1)
        source_browse = QPushButton(tr("Browse...", "MediaTools"))
        source_browse.clicked.connect(self._browse_source)
        source_row.addWidget(source_browse)
        batch_browse = QPushButton(tr("Add batch files...", "MediaTools"))
        batch_browse.clicked.connect(self._browse_batch_sources)
        source_row.addWidget(batch_browse)
        layout.addLayout(source_row)
        self._batch_sources = []
        self._source_tags = {}
        self.source_count_label = QLabel("")
        self.source_count_label.setProperty("role", "muted")
        layout.addWidget(self.source_count_label)
        self.source_edit.editingFinished.connect(self._source_path_edited)

        output_row = QHBoxLayout()
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText(tr("New file with edited metadata", "MediaTools"))
        output_row.addWidget(self.output_edit, 1)
        output_browse = QPushButton(tr("Save as...", "MediaTools"))
        output_browse.clicked.connect(self._browse_output)
        output_row.addWidget(output_browse)
        layout.addLayout(output_row)

        form_widget = QWidget()
        form = QGridLayout(form_widget)
        self.metadata_edits = {}
        for row, (key, label, _tag_name) in enumerate(self._fields()):
            form.addWidget(QLabel(label), row, 0)
            edit = QLineEdit()
            edit.textChanged.connect(self._refresh_metadata_preview)
            form.addWidget(edit, row, 1)
            self.metadata_edits[key] = edit
        metadata_scroll = QScrollArea()
        metadata_scroll.setWidgetResizable(True)
        metadata_scroll.setWidget(form_widget)
        metadata_scroll.setMinimumHeight(210)
        layout.addWidget(metadata_scroll, 1)

        self.preserve_metadata_check = QCheckBox(
            tr("Preserve metadata not listed above", "MediaTools")
        )
        self.preserve_metadata_check.setChecked(True)
        self.preserve_metadata_check.toggled.connect(self._refresh_metadata_preview)
        layout.addWidget(self.preserve_metadata_check)

        preview_label = QLabel(tr("Metadata preview", "MediaTools"))
        preview_label.setProperty("role", "title")
        layout.addWidget(preview_label)
        self.metadata_preview = QTextEdit()
        self.metadata_preview.setReadOnly(True)
        self.metadata_preview.setMaximumHeight(125)
        layout.addWidget(self.metadata_preview)

        edit_actions = QHBoxLayout()
        self.clear_metadata_button = QPushButton(tr("Clear metadata", "MediaTools"))
        self.clear_metadata_button.clicked.connect(self._clear_metadata)
        edit_actions.addWidget(self.clear_metadata_button)
        self.copy_metadata_button = QPushButton(tr("Copy metadata from another file...", "MediaTools"))
        self.copy_metadata_button.clicked.connect(self._copy_metadata_from_file)
        edit_actions.addWidget(self.copy_metadata_button)
        edit_actions.addStretch(1)
        layout.addLayout(edit_actions)

        self.template_hint = QLabel(tr(
            "Templates may use {stem}, {filename}, and {index}. Save/load templates to reuse tag sets.",
            "MediaTools",
        ))
        self.template_hint.setWordWrap(True)
        self.template_hint.setProperty("role", "muted")
        layout.addWidget(self.template_hint)
        template_row = QHBoxLayout()
        save_template = QPushButton(tr("Save template...", "MediaTools"))
        save_template.clicked.connect(self._save_template)
        load_template = QPushButton(tr("Load template...", "MediaTools"))
        load_template.clicked.connect(self._load_template)
        template_row.addWidget(save_template)
        template_row.addWidget(load_template)
        template_row.addStretch(1)
        layout.addLayout(template_row)
        self.replace_batch_check = QCheckBox(tr("Replace existing output copies (batch only)", "MediaTools"))
        layout.addWidget(self.replace_batch_check)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        self.status_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status_label)
        self.save_button = QPushButton(tr("Write metadata copy", "MediaTools"))
        self.save_button.setProperty("variant", "accent")
        self.save_button.clicked.connect(self._save_copy)
        layout.addWidget(self.save_button, 0)
        self.finished.connect(self.deleteLater)

    def _browse_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Select media file", "MediaTools"))
        if path:
            self._batch_sources = []
            self.source_edit.setText(path)
            source = Path(path)
            self.output_edit.setText(str(source.with_name(f"{source.stem}_metadata{source.suffix}")))
            self.source_count_label.setText("")
            self._load_source_metadata(path)

    def _clear_batch_selection(self, _text: str) -> None:
        self._batch_sources = []
        self.source_count_label.clear()

    def _source_path_edited(self) -> None:
        self._clear_batch_selection(self.source_edit.text())
        path = self.source_edit.text().strip()
        if path and Path(path).is_file():
            self._load_source_metadata(path)
        else:
            self._source_tags = {}
            self._refresh_metadata_preview()

    def _load_source_metadata(self, path: str) -> None:
        self._source_tags = {}
        self.metadata_preview.setPlainText(tr("Reading source metadata...", "MediaTools"))
        run_in_background(
            probe_media_file, path,
            on_done=lambda data, source=path: self._source_metadata_loaded(source, data),
            on_error=lambda message, source=path: self._source_metadata_failed(source, message),
            pool=heavy_pool,
        )

    def _source_metadata_loaded(self, path: str, data: dict) -> None:
        if not _alive(self):
            return
        if os.path.abspath(self.source_edit.text().strip()) != os.path.abspath(path):
            return
        self._source_tags = extract_standard_metadata(data)
        self._refresh_metadata_preview()

    def _source_metadata_failed(self, path: str, message: str) -> None:
        if not _alive(self):
            return
        if os.path.abspath(self.source_edit.text().strip()) == os.path.abspath(path):
            self.metadata_preview.setPlainText(
                tr("Could not read source metadata: {error}", "MediaTools").format(error=message)
            )

    def _refresh_metadata_preview(self, *_args) -> None:
        preserved = dict(self._source_tags) if self.preserve_metadata_check.isChecked() else {}
        values = {
            field: edit.text().strip()
            for field, edit in self.metadata_edits.items()
        }
        merged = {**preserved, **{key: value for key, value in values.items() if value}}
        # L13c: iterate _fields() (which translates label at call time)
        # rather than METADATA_FIELDS directly. The raw tuple holds
        # English labels frozen at import; the preview would show them
        # even when every other label in the dialog is translated.
        lines = [
            f"{translated_label}: {merged[field]}"
            for field, translated_label, _tag_name in self._fields()
            if merged.get(field)
        ]
        if not self.preserve_metadata_check.isChecked():
            lines.insert(0, tr("Other source metadata will be removed.", "MediaTools"))
        elif self.source_edit.text().strip() and not self._source_tags:
            lines.insert(0, tr("Unlisted source tags will be preserved when available.", "MediaTools"))
        if not lines:
            lines.append(tr("No metadata values to write.", "MediaTools"))
        self.metadata_preview.setPlainText("\n".join(lines))

    def _clear_metadata(self) -> None:
        for edit in self.metadata_edits.values():
            edit.clear()
        self.preserve_metadata_check.setChecked(False)
        self.status_label.setText(
            tr("Existing metadata will be removed from the output copy.", "MediaTools")
        )

    def _copy_metadata_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Copy metadata from file", "MediaTools"),
            self.source_edit.text().strip(),
        )
        if not path:
            return
        self.copy_metadata_button.setEnabled(False)
        self.status_label.setText(tr("Reading metadata to copy...", "MediaTools"))
        # N9: remember what was typed when the copy started; anything the
        # user edits while the probe runs must survive it.
        typed_at_start = {field: edit.text() for field, edit in self.metadata_edits.items()}
        alive = {"ok": True}
        self.finished.connect(lambda *_: alive.update(ok=False))

        def loaded(data: dict) -> None:
            if not alive["ok"]:
                return
            self.copy_metadata_button.setEnabled(True)
            values = extract_standard_metadata(data)
            for field, value in values.items():
                edit = self.metadata_edits[field]
                if not value or edit.text() != typed_at_start.get(field, ""):
                    continue
                edit.setText(value)
            self.status_label.setText(
                tr("Metadata copied into the editor fields.", "MediaTools")
            )

        def failed(message: str) -> None:
            if not alive["ok"]:
                return
            self.copy_metadata_button.setEnabled(True)
            self.status_label.setText(
                tr("Could not copy metadata: {error}", "MediaTools").format(error=message)
            )

        run_in_background(probe_media_file, path, on_done=loaded, on_error=failed, pool=heavy_pool)

    def _browse_batch_sources(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Select media files", "MediaTools"))
        if paths:
            self._batch_sources = list(dict.fromkeys(os.path.abspath(path) for path in paths))
            self.source_edit.setText(self._batch_sources[0])
            self.output_edit.setText(str(Path(self._batch_sources[0]).parent))
            self.source_count_label.setText(
                tr("{count} source file(s) selected; output copies go to the folder above.", "MediaTools")
                .format(count=len(self._batch_sources))
            )
            self._load_source_metadata(self._batch_sources[0])

    def _browse_output(self) -> None:
        if self._batch_sources:
            path = QFileDialog.getExistingDirectory(self, tr("Select output folder", "MediaTools"), self.output_edit.text())
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr("Save metadata copy", "MediaTools"), self.output_edit.text())
        if path:
            self.output_edit.setText(path)

    def _save_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Save metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools"))
        if not path:
            return
        data = {key: edit.text() for key, edit in self.metadata_edits.items()}
        try:
            with open(path, "w", encoding="utf-8") as template_file:
                json.dump(data, template_file, indent=2, ensure_ascii=False)
        except OSError as error:
            QMessageBox.critical(self, tr("Save template", "MediaTools"), str(error))

    def _load_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Load metadata template", "MediaTools"), "", tr("JSON files (*.json)", "MediaTools"))
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as template_file:
                data = json.load(template_file)
            if not isinstance(data, dict):
                raise ValueError(tr("Template must contain a JSON object.", "MediaTools"))
            # The legacy_fields migration and the fill loop have to run
            # on the *success* path. They used to be indented under the
            # `if not isinstance(data, dict):` above - i.e. after the
            # raise - so they were unreachable and "Load template"
            # silently did nothing (H13). Dedented below.
            legacy_fields = {
                "date": "year",
                "track": "track_number",
                "disc": "disc_number",
            }
            for key, value in data.items():
                field = legacy_fields.get(key, key)
                if field in self.metadata_edits and isinstance(value, str):
                    self.metadata_edits[field].setText(value)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            QMessageBox.critical(self, tr("Load template", "MediaTools"), str(error))

    def _save_copy(self) -> None:
        sources = self._batch_sources or ([self.source_edit.text().strip()] if self.source_edit.text().strip() else [])
        sources = [path for path in sources if Path(path).is_file()]
        destination = self.output_edit.text().strip()
        batch = bool(self._batch_sources)
        if not sources or not destination:
            QMessageBox.warning(self, tr("Choose input and output", "MediaTools"), tr("Choose an existing source and a new output file or folder.", "MediaTools"))
            return
        if batch:
            if not Path(destination).is_dir():
                QMessageBox.warning(self, tr("Choose output folder", "MediaTools"), tr("Choose an existing output folder for batch editing.", "MediaTools"))
                return
            replace_existing = self.replace_batch_check.isChecked()
            if replace_existing:
                reply = QMessageBox.question(
                    self, tr("Replace output files", "MediaTools"),
                    tr("Replace existing metadata copies in the selected output folder?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
        else:
            source = sources[0]
            if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
                QMessageBox.warning(self, tr("Preserve the original", "MediaTools"), tr("Choose a different output file to preserve the original.", "MediaTools"))
                return
            replace_existing = False
            if Path(destination).exists():
                reply = QMessageBox.question(
                    self, tr("Replace output file", "MediaTools"),
                    tr("The output file already exists. Replace it?", "MediaTools"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
                replace_existing = True
        metadata = {
            tag_name: self.metadata_edits[field].text()
            for field, _label, tag_name in self._fields()
        }
        preserve_metadata = self.preserve_metadata_check.isChecked()
        if preserve_metadata and not any(value.strip() for value in metadata.values()):
            QMessageBox.information(self, tr("No metadata changes", "MediaTools"), tr("Enter at least one metadata value.", "MediaTools"))
            return
        self.status_label.setText(tr("Writing metadata copy/copies...", "MediaTools"))
        self.save_button.setEnabled(False)
        if batch:
            run_in_background(
                write_metadata_copies, sources, destination, metadata, replace_existing,
                preserve_metadata,
                on_done=self._save_batch_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )
        else:
            # render_metadata_template is total: it never raises on
            # user text (see its docstring). The old code wrapped this
            # in `except ValueError`, which caught the "Invalid
            # metadata template" case but not the AttributeError /
            # IndexError that "{stem.x}" and "{0}" produced - those
            # propagated out of here and killed the write with a raw
            # traceback. With the regex-based renderer there's nothing
            # to catch, so the try/except is gone rather than left in
            # place as misleading "defensive" code.
            values = render_metadata_template(metadata, sources[0])
            run_in_background(
                write_metadata_copy, sources[0], destination, values, replace_existing,
                preserve_metadata,
                on_done=self._save_complete,
                on_error=self._save_failed,
                pool=heavy_pool,
            )

    def _save_complete(self, path: str) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata copy written: {path}", "MediaTools").format(path=path))

    def _save_batch_complete(self, results: list) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        counts = {status: sum(item["status"] == status for item in results) for status in ("written", "skipped", "failed")}
        lines = [
            tr("Batch complete: {written} written, {skipped} skipped, {failed} failed.", "MediaTools")
            .format(**counts)
        ]
        lines.extend(
            f"{item['status'].title()}: {item['source']} -> {item['path']}"
            + (f" ({item['error']})" if item.get("error") else "")
            for item in results
        )
        self.status_label.setText("\n".join(lines))

    def _save_failed(self, message: str) -> None:
        if not _alive(self):
            return
        self.save_button.setEnabled(True)
        self.status_label.setText(tr("Metadata write failed: {error}", "MediaTools").format(error=message))

# ============================================================================
# stats_dashboard - Statistics dashboard: KPI cards, time-series charts, breakdowns, and
# ============================================================================

def _section_title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "title")
    return lbl


def _muted(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("role", "muted")
    lbl.setWordWrap(True)
    return lbl


def _ranges() -> list:
    """Range chips, built on demand.

    The tr() calls used to run at import time, which happened before
    the QApplication existed and before any QTranslator could be
    installed - so every language the user selected after startup
    still saw these four labels in whatever language was active when
    the module was first imported (usually the source language). The
    dashboard only builds them once, in _build_range_row, so making
    them a function costs nothing."""
    return [
        (tr("Last 7 days", "StatsDashboard"), 7),
        (tr("Last 30 days", "StatsDashboard"), 30),
        (tr("Last 90 days", "StatsDashboard"), 90),
        (tr("All time", "StatsDashboard"), None),
    ]


class KpiCard(QFrame):
    """One of the four prominent number cards across the top."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setProperty("kpiCard", True)
        self.setFrameShape(QFrame.NoFrame)
        self.setMinimumHeight(88)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)

        self.value_label = CountUpLabel("-")
        self.value_label.setProperty("role", "header")
        layout.addWidget(self.value_label)

        self.caption_label = QLabel(label)
        self.caption_label.setProperty("role", "muted")
        layout.addWidget(self.caption_label)

    def set_value(self, text: str) -> None:
        self.value_label.animate_to(text)


class StatisticsDashboard(QDialog):
    """The full statistics window. Opened from the Tools page's
    Statistics card and from the File menu's Statistics action."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Statistics", "StatsDashboard"))
        self.resize(1000, 740)
        self.setMinimumSize(720, 560)

        # The range buttons drive every aggregation below, so this is the
        # one bit of state the dashboard owns; everything else is derived.
        self._selected_days: Optional[int] = 30

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(10)

        outer.addWidget(self._build_header())
        outer.addWidget(self._build_range_row(), 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName("pageRoot")
        scroll.setWidget(body)
        self._body_layout = QVBoxLayout(body)
        self._body_layout.setContentsMargins(0, 4, 0, 4)
        self._body_layout.setSpacing(14)

        self._build_kpi_row()
        self._build_downloads_over_time_section()
        self._build_success_failure_section()
        self._build_data_section()
        self._build_breakdown_section()
        self._build_performance_section()

        outer.addWidget(scroll, 1)

        # Buttons at the very bottom.
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        refresh_btn = QPushButton(tr("Refresh", "StatsDashboard"))
        refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(refresh_btn)
        close_btn = QPushButton(tr("Close", "StatsDashboard"))
        close_btn.setProperty("variant", "accent")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        outer.addLayout(btn_row)

        # Repaint charts on theme change (they read the palette on
        # every paint, so a repaint is all that's needed).
        ui_kit.theme_changed().connect(self._repaint_charts)

        self.refresh()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_header(self) -> QWidget:
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        heading = QLabel(tr("Statistics", "StatsDashboard"))
        heading.setProperty("role", "header")
        layout.addWidget(heading)
        layout.addWidget(_muted(tr(
            "Aggregated from your local download history. Every chart "
            "updates when you change the range below.", "StatsDashboard",
        )))
        return host

    def _build_range_row(self) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(QLabel(tr("Range:", "StatsDashboard")))

        self._range_group = QButtonGroup(self)
        self._range_group.setExclusive(True)
        self._range_buttons = []
        for label, days in _ranges():
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "tonal")
            btn.clicked.connect(lambda _checked=False, d=days: self._on_range_changed(d))
            self._range_group.addButton(btn)
            self._range_buttons.append(btn)
            layout.addWidget(btn)
        # Default selection: 30 days.
        self._range_buttons[1].setChecked(True)
        layout.addStretch(1)
        return host

    def _build_kpi_row(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        self._kpi_total = KpiCard(tr("Downloads", "StatsDashboard"))
        self._kpi_bytes = KpiCard(tr("Data downloaded", "StatsDashboard"))
        self._kpi_success = KpiCard(tr("Success rate", "StatsDashboard"))
        self._kpi_speed = KpiCard(tr("Average speed", "StatsDashboard"))
        for card in (self._kpi_total, self._kpi_bytes, self._kpi_success, self._kpi_speed):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row.addWidget(card)
        self._body_layout.addLayout(row)

    def _build_downloads_over_time_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Downloads over time", "StatsDashboard"),
        ))
        self._downloads_chart = LineChart()
        self._downloads_chart.setMinimumHeight(220)
        self._body_layout.addWidget(self._downloads_chart)

    def _build_success_failure_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Success vs failure", "StatsDashboard"),
        ))
        self._success_chart = StackedBarChart()
        self._success_chart.setMinimumHeight(200)
        self._body_layout.addWidget(self._success_chart)

    def _build_data_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Data downloaded", "StatsDashboard"),
        ))
        self._data_chart = BarChart()
        self._data_chart.setMinimumHeight(200)
        self._body_layout.addWidget(self._data_chart)

    def _build_breakdown_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Breakdowns", "StatsDashboard"),
        ))
        row = QHBoxLayout()
        row.setSpacing(18)

        left_col = QVBoxLayout()
        left_col.addWidget(_muted(tr("Top websites by downloads", "StatsDashboard")))
        self._website_chart = HorizontalBarList()
        left_col.addWidget(self._website_chart)
        left_widget = QWidget()
        left_widget.setLayout(left_col)
        row.addWidget(left_widget, 1)

        right_col = QVBoxLayout()
        right_col.addWidget(_muted(tr("Top formats (successful downloads)", "StatsDashboard")))
        self._format_chart = HorizontalBarList()
        right_col.addWidget(self._format_chart)
        right_widget = QWidget()
        right_widget.setLayout(right_col)
        row.addWidget(right_widget, 1)

        self._body_layout.addLayout(row)

        self._body_layout.addWidget(_muted(tr("Top websites by total data", "StatsDashboard")))
        self._bytes_by_site_chart = HorizontalBarList()
        self._body_layout.addWidget(self._bytes_by_site_chart)

    def _build_performance_section(self) -> None:
        self._body_layout.addWidget(_section_title(
            tr("Performance", "StatsDashboard"),
        ))

        row = QHBoxLayout()
        row.setSpacing(12)
        self._perf_avg_duration = KpiCard(tr("Average processing time", "StatsDashboard"))
        self._perf_avg_size = KpiCard(tr("Average file size", "StatsDashboard"))
        self._perf_total_time = KpiCard(tr("Total time spent", "StatsDashboard"))
        for card in (self._perf_avg_duration, self._perf_avg_size, self._perf_total_time):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            row.addWidget(card)
        self._body_layout.addLayout(row)

        self._body_layout.addWidget(_muted(tr("Per-website performance", "StatsDashboard")))
        self._perf_site_chart = HorizontalBarList()
        self._body_layout.addWidget(self._perf_site_chart)

    # ------------------------------------------------------------------
    # State change + refresh
    # ------------------------------------------------------------------

    def _on_range_changed(self, days: Optional[int]) -> None:
        self._selected_days = days
        self.refresh()

    def _repaint_charts(self, *_args) -> None:
        for chart in (
            self._downloads_chart, self._success_chart,
            self._data_chart, self._website_chart,
            self._format_chart, self._bytes_by_site_chart,
            self._perf_site_chart,
        ):
            chart.update()

    def refresh(self) -> None:
        """Reload the stats file and re-aggregate everything."""
        stats = load_stats()
        entries = stats.get("history") or []
        windowed = entries_in_range(entries, self._selected_days)

        self._refresh_kpis(windowed)
        self._refresh_downloads_chart(windowed)
        self._refresh_success_chart(windowed)
        self._refresh_data_chart(windowed)
        self._refresh_breakdowns(windowed)
        self._refresh_performance(windowed)

    def _refresh_kpis(self, entries: list) -> None:
        from core.utils import format_count_localized
        k = kpis(entries)
        self._kpi_total.set_value(format_count_localized(k["total"]))
        self._kpi_bytes.set_value(format_bytes_short(k["total_bytes"]))
        if k["total"]:
            self._kpi_success.set_value(f"{k['success_rate']:.0f}%")
        else:
            self._kpi_success.set_value("-")
        self._kpi_speed.set_value(format_speed_short(k["avg_speed"]))

    def _refresh_downloads_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        # The series builder already fills in empty buckets, so a range
        # with no downloads still shows a valid axis.
        points = [(key, bucket["count"]) for key, bucket in series]
        self._downloads_chart.set_data(points, self._label_formatter(granularity))

    def _refresh_success_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        self._success_chart.set_data(series, self._label_formatter(granularity))

    def _refresh_data_chart(self, entries: list) -> None:
        granularity, series = auto_series(entries, self._selected_days)
        points = [(key, bucket["bytes"]) for key, bucket in series]
        self._data_chart.set_data(
            points, self._label_formatter(granularity), bar_color="accent",
        )

    def _refresh_breakdowns(self, entries: list) -> None:
        self._website_chart.set_data(
            by_website(entries, limit=10),
            value_formatter=lambda v: f"{int(v)}",
            bar_color="accent",
            empty_message=tr("No downloads in this range.", "StatsDashboard"),
        )
        self._format_chart.set_data(
            by_format(entries, limit=10),
            value_formatter=lambda v: f"{int(v)}",
            bar_color="success",
            empty_message=tr("No successful downloads in this range.", "StatsDashboard"),
        )
        self._bytes_by_site_chart.set_data(
            by_website_bytes(entries, limit=10),
            value_formatter=format_bytes_short,
            bar_color="tertiary",
            empty_message=tr("No data downloaded in this range.", "StatsDashboard"),
        )

    def _refresh_performance(self, entries: list) -> None:
        k = kpis(entries)
        self._perf_avg_duration.set_value(format_duration_short(k["avg_duration"]))
        self._perf_avg_size.set_value(format_bytes_short(k["avg_size"]))
        self._perf_total_time.set_value(format_duration_short(k["total_time"]))

        rows = website_stats(entries, limit=8)
        # Show each website as count + avg speed in a single label row.
        self._perf_site_chart.set_data(
            [(row["website"], row["avg_speed"]) for row in rows if row["avg_speed"] > 0],
            value_formatter=format_speed_short,
            bar_color="accent",
            empty_message=tr(
                "No per-website timing information yet.", "StatsDashboard",
            ),
        )

    @staticmethod
    def _label_formatter(granularity: str):
        if granularity == "day":
            return _short_day_label
        if granularity == "week":
            return _short_week_label
        return _short_month_label

# ============================================================================
# stats_charts - Custom-painted chart widgets for the statistics dashboard.
# ============================================================================

_MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _fmt_axis_bytes(value: float) -> str:
    from core.services import format_bytes_short
    return format_bytes_short(value)

def _nice_axis(y_max: float, target_ticks: int = 6) -> Tuple[float, float]:
    """Return (step, top) for evenly-spaced y-axis ticks.

    `top` >= y_max and is an integer multiple of `step`; `step` is
    snapped to 1, 2, or 5 × 10^n so labels come out as round numbers.

    Replaces the previous "four fractions of y_max" loop, which used
    int(y_max * frac) for the label and produced truncated or
    duplicated ticks on small maxima - y_max=2 with fracs 0, 1/3, 2/3,
    1 rendered as "0, 0, 1, 2" because int() truncated 0.667 down to 0
    and rounded both middle ticks down to 1. Small count values (a
    handful of downloads per day, say) hit this case constantly.

    A step of 1 for small y_max gives integer tick labels; larger
    values get a nice power-of-ten-ish step. The 1/2/5 mantissa
    sequence is deliberate - 2.5 is not in it, because a 2.5 step
    produces fractional tick labels on what is almost always count
    data."""
    if not math.isfinite(y_max) or y_max <= 0:
        return 1.0, 1.0
    if y_max <= 4:
        return 1.0, float(math.ceil(y_max))
    raw_step = y_max / (target_ticks - 1)
    exp = math.floor(math.log10(raw_step))
    base = 10 ** exp
    for mult in (1, 2, 5, 10):
        step = mult * base
        if step >= raw_step:
            break
    else:
        step = 10 * base
    top = math.ceil(y_max / step) * step
    return step, top


def _fmt_tick_label(value: float) -> str:
    """Format a y-axis tick label without trailing zeros - "0" and "2"
    rather than "0.0" and "2.0" for integer-valued ticks."""
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")

def _short_day_label(iso_date: str) -> str:
    # "2025-01-15" -> "1/15"
    try:
        y, m, d = iso_date.split("-")
        return f"{int(m)}/{int(d)}"
    except (ValueError, AttributeError):
        return iso_date


def _short_week_label(iso_date: str) -> str:
    # Monday ISO date -> "wk 1/13"
    try:
        y, m, d = iso_date.split("-")
        return f"wk {int(m)}/{int(d)}"
    except (ValueError, AttributeError):
        return iso_date


def _short_month_label(iso_month: str) -> str:
    # "2025-01" -> "Jan 25"
    try:
        y, m = iso_month.split("-")
        return f"{_MONTH_LABELS[int(m) - 1]} {y[2:]}"
    except (ValueError, IndexError, AttributeError):
        return iso_month


def _draw_chart_legend(painter: QPainter, palette: dict, items: list,
                        width: int, right_margin: int = 16,
                        top: int = 13) -> None:
    """Draw a compact legend in the top-right corner of the widget.

    `items` is a list of (text, palette_role) pairs; each item's text
    is drawn right-to-left from `width - right_margin` so the list
    reads left-to-right visually. Glyphs inside each `text` string
    (e.g. ✓ / ✗ / ● / ▰) are the colour-blind-safe signal; the
    palette_role chooses the text colour.

    Shared between every chart class so the visual style is identical
    across the Statistics page. Returns immediately when `items` is
    empty so single-series charts without a legend remain unchanged."""
    if not items:
        return
    legend_font = painter.font()
    legend_font.setPointSizeF(max(7.5, legend_font.pointSizeF() - 1.0))
    painter.setFont(legend_font)
    metrics = QFontMetrics(legend_font)
    x_cursor = width - right_margin
    gap = 10
    for text, role in reversed(items):
        text_w = metrics.horizontalAdvance(text)
        x_cursor -= text_w
        painter.setPen(QColor(palette[role]))
        painter.drawText(x_cursor, top, text)
        x_cursor -= gap


class _ChartBase(QWidget):
    """Shared scaffolding: palette cache, axis-margin constants, and a
    stub paintEvent so subclasses only implement _paint_chart."""

    LEFT_MARGIN = 56
    RIGHT_MARGIN = 16
    TOP_MARGIN = 16
    BOTTOM_MARGIN = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(200)

    def paintEvent(self, event) -> None:
        palette = ui_kit.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        self._paint_chart(painter, palette)
        painter.end()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        raise NotImplementedError

    def _plot_rect(self) -> QRect:
        return QRect(
            self.LEFT_MARGIN,
            self.TOP_MARGIN,
            max(10, self.width() - self.LEFT_MARGIN - self.RIGHT_MARGIN),
            max(10, self.height() - self.TOP_MARGIN - self.BOTTOM_MARGIN),
        )

    def _legend_items(self) -> list:
        """Colour-blind-safe legend (text, palette_role) pairs.

        Override in subclasses that want a legend. Default is empty,
        which makes `_draw_legend` a no-op - matching the existing
        single-series charts that don't need one."""
        return []

    def _draw_legend(self, painter: QPainter, palette: dict) -> None:
        _draw_chart_legend(
            painter, palette, self._legend_items(),
            self.width(), self.RIGHT_MARGIN,
        )

    def _draw_empty(self, painter: QPainter, palette: dict, message: str = "No data yet") -> None:
        painter.setPen(QColor(palette["muted"]))
        painter.drawText(self.rect(), Qt.AlignCenter, message)


# ----------------------------------------------------------------------
# Line chart (downloads over time)
# ----------------------------------------------------------------------

class LineChart(_ChartBase):
    """A time-series line chart. Values are the y-axis; labels are the
    x-axis strings. Used for "downloads per day" and similar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._values: List[float] = []
        self._label_formatter = lambda s: s

    @staticmethod
    def _legend_items() -> list:
        # 2.3: matches the dot glyph the chart actually draws at each
        # data point, so the legend reads as "the line is downloads".
        return [("\u25cf  " + tr("Downloads", "StatsDashboard"), "accent")]

    def set_data(self, series: List[Tuple[str, float]], label_formatter=None) -> None:
        self._labels = [k for k, _ in series]
        self._values = [v for _, v in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._values:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        max_val = max(self._values) if self._values else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        grid_pen.setWidth(1)
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_tick_label(value),
            )

        # --- line + dots -------------------------------------------------
        if len(self._values) == 1:
            xs = [plot.left() + plot.width() // 2]
        else:
            step = plot.width() / (len(self._values) - 1)
            xs = [plot.left() + int(i * step) for i in range(len(self._values))]
        ys = [
            plot.bottom() - int((v / y_top) * plot.height())
            for v in self._values
        ]

        line_pen = QPen(QColor(palette["accent"]))
        line_pen.setWidth(2)
        painter.setPen(line_pen)
        for i in range(len(xs) - 1):
            painter.drawLine(xs[i], ys[i], xs[i + 1], ys[i + 1])

        # Dots: show every point when there are few, sample when many.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["accent"]))
        show_dots = len(xs) <= 40
        for i, (x, y) in enumerate(zip(xs, ys)):
            if show_dots or i % max(1, len(xs) // 20) == 0:
                painter.drawEllipse(QPoint(x, y), 3, 3)

        # --- x-axis labels (sampled so they never overlap) --------------
        painter.setPen(muted)
        painter.setBrush(Qt.NoBrush)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, len(self._labels) // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != len(self._labels) - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            painter.drawText(
                QRect(xs[i] - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: colour-blind-safe legend in the top-right corner.
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Bar chart (data downloaded per period)
# ----------------------------------------------------------------------

class BarChart(_ChartBase):
    """Vertical bar chart. Values are aggregated bytes; labels are the
    x-axis strings (day / week / month)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._values: List[float] = []
        self._label_formatter = lambda s: s
        self._bar_color = "accent"

    @staticmethod
    def _legend_items() -> list:
        # 2.3: glyph + label so the metric is unambiguous without
        # relying on colour, and a user glancing at the legend can
        # tell "bytes" from "count" (LineChart's legend).
        return [("\u25b0  " + tr("Bytes", "StatsDashboard"), "accent")]

    def set_data(self, series: List[Tuple[str, float]],
                 label_formatter=None, bar_color: str = "accent") -> None:
        self._labels = [k for k, _ in series]
        self._values = [v for _, v in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self._bar_color = bar_color
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._values:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        max_val = max(self._values) if self._values else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        grid_pen.setWidth(1)
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_axis_bytes(value),
            )

        # --- bars --------------------------------------------------------
        n = len(self._values)
        if n == 0:
            return
        bar_gap = 2
        total_width = plot.width()
        bar_width = max(3, (total_width - (n - 1) * bar_gap) // n)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette[self._bar_color]))

        for i, value in enumerate(self._values):
            height = int((value / y_top) * plot.height()) if y_top else 0
            x = plot.left() + i * (bar_width + bar_gap)
            y = plot.bottom() - height
            painter.drawRoundedRect(x, y, bar_width, max(1, height), 2, 2)

        # --- x-axis labels ----------------------------------------------
        painter.setPen(muted)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, n // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != n - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            x_center = plot.left() + i * (bar_width + bar_gap) + bar_width // 2
            painter.drawText(
                QRect(x_center - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: colour-blind-safe legend in the top-right corner.
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Stacked bar chart (success vs failure over time)
# ----------------------------------------------------------------------

class StackedBarChart(_ChartBase):
    """Two-series vertical bar chart: successes stacked under failures
    (or vice versa). Used for the success/failure trend."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: List[str] = []
        self._success: List[float] = []
        self._failed: List[float] = []
        self._label_formatter = lambda s: s

    @staticmethod
    def _legend_items():
        """(text, palette_role) pairs for the chart legend.

        Extracted as a static method so the legend contents can be
        unit-tested without pixel-inspecting the rendered image.
        Glyphs are deliberately included in the text so a user who
        can't distinguish red from green can still tell the two
        series apart."""
        return [
            ("\u2713 " + tr("Success", "StatsDashboard"), "success"),
            ("\u2717 " + tr("Failed", "StatsDashboard"), "danger"),
        ]

    def set_data(self, series: List[Tuple[str, dict]], label_formatter=None) -> None:
        self._labels = [k for k, _ in series]
        self._success = [d.get("success", 0) for _, d in series]
        self._failed = [d.get("failed", 0) for _, d in series]
        if label_formatter is not None:
            self._label_formatter = label_formatter
        self.update()

    def _paint_chart(self, painter: QPainter, palette: dict) -> None:
        if not self._labels:
            self._draw_empty(painter, palette)
            return

        plot = self._plot_rect()
        totals = [s + f for s, f in zip(self._success, self._failed)]
        max_val = max(totals) if totals else 0
        step, y_top = _nice_axis(max_val)

        # --- grid lines + y-axis labels ---------------------------------
        grid_pen = QPen(QColor(palette["border"]))
        muted = QColor(palette["muted"])
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)

        tick_count = int(round(y_top / step)) + 1
        for i in range(tick_count):
            value = i * step
            y = plot.bottom() - int((value / y_top) * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            painter.setPen(muted)
            painter.drawText(
                QRect(0, y - 8, self.LEFT_MARGIN - 8, 16),
                Qt.AlignRight | Qt.AlignVCenter,
                _fmt_tick_label(value),
            )

        # --- stacked bars ------------------------------------------------
        n = len(self._labels)
        bar_gap = 2
        bar_width = max(3, (plot.width() - (n - 1) * bar_gap) // n)
        painter.setPen(Qt.NoPen)

        success_color = QColor(palette["success"])
        fail_color = QColor(palette["danger"])

        for i in range(n):
            x = plot.left() + i * (bar_width + bar_gap)
            s = self._success[i]
            f = self._failed[i]
            s_height = int((s / y_top) * plot.height()) if y_top else 0
            f_height = int((f / y_top) * plot.height()) if y_top else 0

            # Success at bottom, failure on top.
            if s_height:
                painter.setBrush(success_color)
                painter.drawRoundedRect(x, plot.bottom() - s_height,
                                        bar_width, s_height, 2, 2)
            if f_height:
                painter.setBrush(fail_color)
                painter.drawRoundedRect(x, plot.bottom() - s_height - f_height,
                                        bar_width, f_height, 2, 2)

        # --- x-axis labels ----------------------------------------------
        painter.setPen(muted)
        max_labels = max(3, plot.width() // 60)
        step_labels = max(1, n // max_labels)
        for i, label in enumerate(self._labels):
            if i % step_labels != 0 and i != n - 1:
                continue
            text = self._label_formatter(label)
            metrics = QFontMetrics(font)
            w = metrics.horizontalAdvance(text)
            x_center = plot.left() + i * (bar_width + bar_gap) + bar_width // 2
            painter.drawText(
                QRect(x_center - w // 2, plot.bottom() + 6, w, 16),
                Qt.AlignCenter, text,
            )

        # 2.3: shared legend helper; contents come from
        # `_legend_items` above (the ✓/✗ glyphs make the two series
        # distinguishable without relying on red/green alone).
        self._draw_legend(painter, palette)


# ----------------------------------------------------------------------
# Horizontal bar list (website / format breakdowns)
# ----------------------------------------------------------------------

class HorizontalBarList(QWidget):
    """A list of (label, value) rows drawn as horizontal bars. Unlike
    the other charts, this sizes itself to fit its content, so a list
    of 10 websites isn't forced into a fixed height."""

    ROW_HEIGHT = 28
    LABEL_WIDTH = 140
    VALUE_WIDTH = 90
    PADDING = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: List[Tuple[str, float]] = []
        self._value_formatter = lambda v: f"{int(v)}"
        self._bar_color = "accent"
        self._empty_message = "No data yet"
        # 2.3: legend support (empty by default - a horizontal bar
        # list is usually self-labelling, but a caller can set one
        # when the metric isn't obvious from context).
        self._legend: list = []

    def set_legend(self, items: list) -> None:
        """Set the (text, palette_role) pairs drawn in the top-right
        corner. An empty list (the default) hides the legend."""
        self._legend = list(items or [])
        self.update()

    def _legend_items(self) -> list:
        return self._legend

    def set_data(self, rows: List[Tuple[str, float]],
                 value_formatter=None, bar_color: str = "accent",
                 empty_message: str = "No data yet") -> None:
        self._rows = list(rows)
        if value_formatter is not None:
            self._value_formatter = value_formatter
        self._bar_color = bar_color
        self._empty_message = empty_message
        self.setMinimumHeight(
            max(60, len(self._rows) * self.ROW_HEIGHT + 2 * self.PADDING)
        )
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(400, max(60, len(self._rows) * self.ROW_HEIGHT + 2 * self.PADDING))

    def paintEvent(self, event) -> None:
        palette = ui_kit.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        font = painter.font()
        font.setPointSizeF(max(8, font.pointSizeF() - 0.5))
        painter.setFont(font)

        if not self._rows:
            painter.setPen(QColor(palette["muted"]))
            painter.drawText(self.rect(), Qt.AlignCenter, self._empty_message)
            painter.end()
            return

        max_val = max((v for _, v in self._rows), default=1) or 1
        muted = QColor(palette["muted"])
        fg = QColor(palette["fg"])
        bar_color = QColor(palette[self._bar_color])
        track_color = QColor(palette["surface_high"])

        y = self.PADDING
        for label, value in self._rows:
            # Label
            painter.setPen(fg)
            label_rect = QRect(0, y, self.LABEL_WIDTH - 8, self.ROW_HEIGHT)
            metrics = QFontMetrics(font)
            elided = metrics.elidedText(label, Qt.ElideRight, label_rect.width())
            painter.drawText(
                label_rect,
                Qt.AlignLeft | Qt.AlignVCenter, elided,
            )

            # Bar track + fill
            bar_left = self.LABEL_WIDTH
            bar_width = max(10, self.width() - self.LABEL_WIDTH - self.VALUE_WIDTH)
            bar_height = 12
            bar_y = y + (self.ROW_HEIGHT - bar_height) // 2
            painter.setPen(Qt.NoPen)
            painter.setBrush(track_color)
            painter.drawRoundedRect(bar_left, bar_y, bar_width, bar_height, 6, 6)
            fill_width = max(1, int((value / max_val) * bar_width))
            painter.setBrush(bar_color)
            painter.drawRoundedRect(bar_left, bar_y, fill_width, bar_height, 6, 6)

            # Value
            painter.setPen(muted)
            value_rect = QRect(self.width() - self.VALUE_WIDTH, y,
                               self.VALUE_WIDTH - 4, self.ROW_HEIGHT)
            painter.drawText(
                value_rect,
                Qt.AlignRight | Qt.AlignVCenter,
                self._value_formatter(value),
            )

            y += self.ROW_HEIGHT

        # 2.3: draw the legend (if any) in the top-right corner.
        _draw_chart_legend(
            painter, palette, self._legend_items(),
            self.width(), right_margin=self.PADDING,
        )
        painter.end()

# ============================================================================
# ui_gallery - Developer tool: shows every design-system component in one window.
# ============================================================================






def _section(title: str, *widgets) -> QGroupBox:
    box = QGroupBox(title)
    layout = QHBoxLayout(box)
    layout.setSpacing(10)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return box


def _checked(widget):
    widget.setChecked(True)
    return widget


class Gallery(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Design system gallery")
        self.resize(1100, 1500)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.setCentralWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        root.addWidget(ui_kit.page_header("Design system", "Tokens, controls and components"))

        more = QToolButton()
        more.setText("More")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        menu.addAction("Re-verify selected")
        menu.addAction("Export report...")
        more.setMenu(menu)
        root.addWidget(_section(
            "Buttons",
            ui_kit.IconPushButton("Download", "download", "accent"),
            ui_kit.IconPushButton("Add link", "plus", "tonal"),
            ui_kit.IconPushButton("Browse", "folder-open"),
            ui_kit.IconPushButton("Learn more", "external-link", "text"),
            ui_kit.IconPushButton("Delete", "trash-2", "danger"),
            more,
            ui_kit.icon_button("play", "Resume"), ui_kit.icon_button("pause", "Pause"),
            ui_kit.icon_button("rotate-ccw", "Retry"), ui_kit.icon_button("ellipsis", "More actions"),
        ))

        combo = QComboBox()
        combo.addItems(["Best quality", "1080p", "720p"])
        spin = QSpinBox()
        spin.setValue(4)
        root.addWidget(_section(
            "Inputs",
            QLineEdit("https://example.com/watch?v=abc"), combo, spin,
            QCheckBox("Embed metadata"), _checked(QCheckBox("Verify automatically")),
            QRadioButton("Video"), _checked(QRadioButton("Audio only")),
        ))

        progress = QProgressBar()
        progress.setValue(62)
        progress.setFixedWidth(240)
        root.addWidget(_section("Status", ui_kit.Chip("1080p"), ui_kit.Chip("MP4"), ui_kit.Chip("Verified"), progress))

        card = ui_kit.Card()
        title = QLabel("Sample video title that is fairly long")
        title.setProperty("role", "title")
        card.body.addWidget(title)
        meta = QLabel("YouTube  \u00b7  12:34  \u00b7  1080p \u00b7 MP4")
        meta.setProperty("role", "muted")
        card.body.addWidget(meta)
        selected = ui_kit.Card(interactive=True)
        selected.set_selected(True)
        selected.body.addWidget(QLabel("Selected card"))
        root.addWidget(_section("Cards", card, selected))

        root.addWidget(ui_kit.Banner("FFmpeg was not found. Merging and conversion need it.", "warning", "Open settings"))
        root.addWidget(ui_kit.Banner("Saved 3 cookies as a profile.", "success"))
        root.addWidget(ui_kit.Banner("This site needs you to sign in.", "error", "Log in"))
        root.addWidget(ui_kit.Banner("Links are checked automatically as you paste them.", "info"))

        tabs = QTabWidget()
        for name in ("Format", "Audio", "Subtitles", "Files"):
            tabs.addTab(QLabel(f"{name} options"), name)
        root.addWidget(_section("Tabs", tabs))

        # --- Part 2 components -------------------------------------------------
        from kit import (
            ChipGroup, ElevatedCard, Segmented, Skeleton, Switch, TextField, WavyProgress,
        )
        root.addWidget(_section(
            "Segmented",
            Segmented([("mp4", "MP4"), ("mkv", "MKV"), ("webm", "WebM")], value="mp4"),
            Segmented([("v", "Video", "film"), ("a", "Audio", "music")], value="v"),
        ))
        resolution = ChipGroup(exclusive=True)
        for value, label, caption in (("best", "Best", "~148 MB"), ("1080", "1080p", "~96 MB"),
                                      ("720", "720p", "~52 MB"), ("480", "480p", "~31 MB")):
            resolution.addChip(value, label, caption, checked=(value == "1080"))
        resolution.setFixedWidth(430)
        extras = ChipGroup(exclusive=False)
        extras.addChip("subs", "Subtitles", checked=True)
        extras.addChip("thumb", "Thumbnail")
        extras.addChip("chapters", "Chapters")
        extras.setFixedWidth(330)
        root.addWidget(_section("Chips", resolution, extras))
        root.addWidget(_section("Switches", Switch(True), Switch(False), QLabel("Auto-check for updates")))
        folder = TextField("Download folder", text="C:/Users/you/Downloads", icon="folder", clearable=True)
        bad = TextField("Link", text="htp://oops")
        bad.set_error("That doesn't look like a link")
        empty_field = TextField("Search history", icon="search")
        empty_field.set_helper("Press Enter to search")
        for field in (folder, bad, empty_field):
            field.setFixedWidth(300)
        root.addWidget(_section("Text fields", folder, bad, empty_field))
        running = WavyProgress(62)
        done = WavyProgress(100)
        unknown = WavyProgress(indeterminate=True)
        for bar in (running, done, unknown):
            bar.setFixedWidth(220)
        root.addWidget(_section("Wavy progress", running, done, unknown))
        lift = ElevatedCard(interactive=True)
        lift.body.addWidget(QLabel("Elevated card (hover me)"))
        lift.setFixedWidth(230)
        root.addWidget(_section(
            "Loading and elevation",
            Skeleton(220, 18), Skeleton(120, 18), Skeleton(60, 18, 9), lift,
        ))

        # --- Part 3 surfaces ---------------------------------------------------
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QListWidgetItem
        from kit import NavRailDelegate, NavRailList
        from kit import BottomSheet, ExpressiveDialog
        rail = NavRailList()
        rail.setFrameShape(rail.Shape.NoFrame)
        rail.setIconSize(QSize(18, 18))
        rail_delegate = NavRailDelegate(rail)
        rail.setItemDelegate(rail_delegate)
        for label, icon_name in (("Download", "download"), ("Queue", "list-checks"),
                                 ("History", "history"), ("Settings", "settings")):
            item = QListWidgetItem(label)
            palette = ui_kit.palette()
            icon = QIcon()
            icon.addPixmap(icons.pixmap(icon_name, palette["muted"], 18, 2), QIcon.Normal)
            icon.addPixmap(icons.pixmap(icon_name, palette["on_container"], 18, 2), QIcon.Selected)
            item.setIcon(icon)
            rail.addItem(item)
        rail_delegate.set_badge(1, 3)
        rail_delegate.set_colors(ui_kit.palette()["accent"], ui_kit.palette()["accent_fg"])
        rail.setCurrentRow(0)
        rail.setFixedSize(200, 200)

        def open_dialog():
            dialog = ExpressiveDialog(self, "Rename file", width=440)
            dialog.body_layout.addWidget(QLineEdit("Sample video title"))
            dialog.add_button("Cancel", role="reject")
            dialog.add_button("Rename", "accent", role="accept", default=True)
            dialog.exec()

        def open_confirm():
            ExpressiveDialog.confirm(self, "Remove 3 downloads?", "The files stay on disk.",
                                     "Remove", "Keep", destructive=True)

        sheet = BottomSheet(self, "Advanced options")
        sheet.body_layout.addWidget(QLabel("Container, codecs, subtitles and more live here."))
        dialog_button = ui_kit.IconPushButton("Open dialog", "square-pen", "tonal")
        dialog_button.clicked.connect(open_dialog)
        confirm_button = ui_kit.IconPushButton("Confirm (danger)", "trash-2", "danger")
        confirm_button.clicked.connect(open_confirm)
        sheet_button = ui_kit.IconPushButton("Open sheet", "panel-right-open", "tonal")
        sheet_button.clicked.connect(sheet.open)
        root.addWidget(_section("Navigation rail", rail))
        root.addWidget(_section("Dialogs and sheets", dialog_button, confirm_button, sheet_button))

        empty = ui_kit.EmptyState("inbox", "Your queue is empty", "Add a link on the Download page.", "Add a link")
        empty.setMinimumHeight(220)
        root.addWidget(_section("Empty state", empty))

        grid = QGridLayout()
        for index, name in enumerate(icons.ICON_NAMES):
            cell = QLabel()
            cell.setPixmap(icons.pixmap(name, ui_kit.palette()["fg"], 20, 3))
            cell.setToolTip(name)
            grid.addWidget(cell, index // 18, index % 18)
        host = QWidget()
        host.setLayout(grid)
        root.addWidget(_section("Icons (%d)" % len(icons.ICON_NAMES), host))
        root.addStretch(1)

        self.toasts = ui_kit.ToastManager(self)


def apply(app: QApplication, name: str) -> None:
    app.setStyleSheet(theme.build_stylesheet(name))
    ui_kit.set_theme(name)


def gallery_main(argv) -> int:
    if "--shots" in argv:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # screenshots need no window
    app = QApplication(argv)
    from kit import ButtonEffects
    from kit import install_menu_style
    ButtonEffects.install(app)
    install_menu_style(app)
    window = Gallery()
    apply(app, "light")
    window.show()
    if "--shots" in argv:
        out = Path(argv[argv.index("--shots") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for name in ("light", "dark"):
            apply(app, name)
            window.toasts.dismiss_all()
            window.toasts.show("Download complete: Sample video title", "success", "Open folder", duration_ms=60000)
            window.toasts.show("Couldn't reach the site. Check your connection.", "error", "Retry", duration_ms=60000)
            deadline = time.monotonic() + 0.4
            while time.monotonic() < deadline:  # let the fade-in finish
                app.processEvents()
            window.grab().save(str(out / f"gallery-{name}.png"))
        return 0
    return app.exec()

# ============================================================================
# appearance - Appearance and window effects (Part 8).
# ============================================================================

SOURCES = (("default", "Default"), ("preset", "Preset"), ("color", "Colour"), ("system", "Windows"), ("wallpaper", "Wallpaper"))
GLASS_STRENGTHS = (("subtle", "Subtle"), ("balanced", "Balanced"), ("bold", "Bold"))
MATERIALS = (("none", "None"), ("mica", "Mica"), ("mica_alt", "Mica Alt"), ("acrylic", "Acrylic"))

DEFAULTS = {
    "accent_source": "default", "accent_color": dc.DEFAULT_SEED, "accent_variant": "tonal_spot",
    "accent_contrast": 0.0, "window_material": "none", "fx_titlebar": True,
    "fx_theme_fade": True, "fx_window_fade": True,
    "theme_preset": presets.DEFAULT_PRESET, "glass_strength": "bold", "reduce_transparency": False,
}
SETTING_KEYS = tuple(DEFAULTS)

# The palette every override starts from. Captured once, before anything mutates THEMES.
_BASE_THEMES = copy.deepcopy(THEMES)


def _tr(text: str) -> str:
    return tr(text, "MainWindow")


# ---------------------------------------------------------------------------
# Windows DWM
# ---------------------------------------------------------------------------

DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWA_MICA_EFFECT = 1029
_BACKDROP = {"none": 1, "mica": 2, "acrylic": 3, "mica_alt": 4}


def colorref(hex_value: str) -> int:
    """'#RRGGBB' -> 0x00BBGGRR as Windows wants it."""
    h = dc.normalize_hex(hex_value, "#000000")
    return int(h[5:7], 16) << 16 | int(h[3:5], 16) << 8 | int(h[1:3], 16)


def windows_build() -> int:
    if not sys.platform.startswith("win"):
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:  # noqa: BLE001
        return 0


def _dwm_set(hwnd: int, attribute: int, value: int) -> bool:
    """One DwmSetWindowAttribute call. False on any failure; never raises."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes
        data = ctypes.c_int(int(value))
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        return dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attribute, ctypes.byref(data),
                                         ctypes.sizeof(data)) == 0
    except Exception:  # noqa: BLE001
        return False


def _extend_frame(hwnd: int, on: bool) -> bool:
    """Let the backdrop show through the client area ("sheet of glass")."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class MARGINS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]

        m = MARGINS(-1, -1, -1, -1) if on else MARGINS(0, 0, 0, 0)
        dwm = ctypes.windll.dwmapi
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(MARGINS)]
        dwm.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
        return dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(m)) == 0
    except Exception:  # noqa: BLE001
        return False


class WindowEffects:
    """Static helpers; `build` and the two DWM callables are injectable for tests."""

    dwm_set: Callable[[int, int, int], bool] = staticmethod(_dwm_set)
    extend: Callable[[int, bool], bool] = staticmethod(_extend_frame)
    build_getter: Callable[[], int] = staticmethod(windows_build)

    @classmethod
    def support(cls) -> Dict[str, bool]:
        b = cls.build_getter()
        return {"backdrop": b >= 22621, "mica_legacy": 22000 <= b < 22621, "titlebar": b >= 17763,
                "caption_colors": b >= 22000, "corners": b >= 22000}

    @classmethod
    def material_supported(cls) -> bool:
        s = cls.support()
        return s["backdrop"] or s["mica_legacy"]

    @classmethod
    def set_material(cls, hwnd: int, material: str) -> bool:
        s = cls.support()
        material = material if material in _BACKDROP else "none"
        if s["backdrop"]:
            ok = cls.dwm_set(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, _BACKDROP[material])
        elif s["mica_legacy"] and material in ("mica", "mica_alt"):
            ok = cls.dwm_set(hwnd, DWMWA_MICA_EFFECT, 1)
        elif s["mica_legacy"]:
            ok = cls.dwm_set(hwnd, DWMWA_MICA_EFFECT, 0)
        else:
            return False
        cls.extend(hwnd, material != "none")
        return ok

    @classmethod
    def set_titlebar(cls, hwnd: int, dark: bool, caption: Optional[str] = None,
                     text: Optional[str] = None, border: Optional[str] = None) -> bool:
        s = cls.support()
        if not s["titlebar"]:
            return False
        ok = cls.dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark)) or \
            cls.dwm_set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, int(dark))
        if s["caption_colors"]:
            DEFAULT = 0xFFFFFFFF
            cls.dwm_set(hwnd, DWMWA_CAPTION_COLOR, colorref(caption) if caption else DEFAULT)
            cls.dwm_set(hwnd, DWMWA_TEXT_COLOR, colorref(text) if text else DEFAULT)
            cls.dwm_set(hwnd, DWMWA_BORDER_COLOR, colorref(border) if border else DEFAULT)
        return ok

    @classmethod
    def set_corners(cls, hwnd: int, rounded: bool = True) -> bool:
        return cls.support()["corners"] and cls.dwm_set(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, 2 if rounded else 1)


def mica_overlay(palette: dict, material: str) -> str:
    """QSS appended to the app stylesheet so the backdrop shows through. Cards,
    dialogs and inputs keep their own opaque fills."""
    alpha = 0.55 if material == "acrylic" else 0.40
    from core.base import with_alpha
    side = with_alpha(palette["surface_container_low"], alpha)
    return f"""
    /* ---- window material ---- */
    QMainWindow, QWidget#pageRoot, QScrollArea, QMenuBar, QStatusBar {{ background: transparent; }}
    #sidebar, #topBar {{ background: {side}; }}
    """


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------

class _EntranceFilter(QObject):
    """First Show: fade the window in, and re-apply the DWM attributes (the native
    window may not have existed when the theme was first applied)."""

    def __init__(self, manager: "AppearanceManager"):
        super().__init__(manager.window)
        self.manager = manager
        self.done = False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.manager.window and event.type() == QEvent.Show and not self.done:
            self.done = True
            self.manager.apply_window(self.manager.theme_name())
            self.manager.fade_in_window()
        return False


class _ThemeVeil(QWidget):
    def __init__(self, parent: QWidget, snapshot):
        super().__init__(parent)
        self._snapshot = snapshot
        self.progress = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def set_progress(self, value: float) -> None:
        self.progress = value
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setOpacity(max(0.0, 1.0 - self.progress))
        painter.drawPixmap(QPointF(0, 0), self._snapshot)
        painter.end()


class AppearanceManager(QObject):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.unavailable_reason = ""
        self.last_result: Dict[str, bool] = {}
        self._wallpaper_seed: Optional[str] = None
        self._anim = None
        self._entrance: Optional[_EntranceFilter] = None

    # -- settings -------------------------------------------------------------------

    def get(self, key: str):
        value = self.window.settings.get(key, DEFAULTS[key])
        default = DEFAULTS[key]
        if key == "accent_source":
            return value if value in dict(SOURCES) else default
        if key == "window_material":
            return value if value in dict(MATERIALS) else default
        if key == "theme_preset":
            return value if value in presets.PRESETS else default
        if key == "glass_strength":
            return value if value in dict(GLASS_STRENGTHS) else default
        if key == "accent_variant":
            return value if value in dict(dc.VARIANTS) else default
        if key == "accent_color":
            return dc.normalize_hex(value, default)
        if key == "accent_contrast":
            try:
                return max(0.0, min(1.0, float(value)))
            except (TypeError, ValueError):
                return default
        return bool(value)

    def set(self, key: str, value) -> None:
        self.window.settings[key] = value

    def snapshot(self) -> dict:
        return {k: self.window.settings.get(k, DEFAULTS[k]) for k in SETTING_KEYS}

    def restore(self, values: dict) -> None:
        for key, value in values.items():
            self.window.settings[key] = value

    def theme_name(self) -> str:
        return "dark" if getattr(self.window, "dark_mode", False) else "light"

    def install(self) -> None:
        if self._entrance is None:
            self._entrance = _EntranceFilter(self)
            self.window.installEventFilter(self._entrance)

    # -- colour ---------------------------------------------------------------------

    def current_seed(self) -> Optional[str]:
        source = self.get("accent_source")
        if source in ("default", "preset"):
            return None
        if source == "system":
            return dc.windows_accent() or self.get("accent_color")
        if source == "wallpaper":
            return self.wallpaper_seed() or self.get("accent_color")
        return self.get("accent_color")

    def wallpaper_seed(self, force: bool = False) -> Optional[str]:
        if self._wallpaper_seed is not None and not force:
            return self._wallpaper_seed
        path = dc.wallpaper_path()
        if not path:
            return None
        image = QImage(path)
        if image.isNull():
            return None
        image = image.scaled(48, 48, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
        pixels = []
        for y in range(image.height()):
            for x in range(image.width()):
                c = image.pixelColor(x, y)
                pixels.append((c.red(), c.green(), c.blue()))
        self._wallpaper_seed = dc.seed_from_pixels(pixels)
        return self._wallpaper_seed

    def refresh_palettes(self) -> None:
        """Rewrite THEMES in place (everything that reads palette() sees it).
        Call before the stylesheet is built."""
        self.unavailable_reason = ""
        seed = self.current_seed()
        target = copy.deepcopy(_BASE_THEMES)
        if self.get("accent_source") == "preset":
            target = presets.apply_preset(target, self.get("theme_preset"))
        if seed:
            try:
                target = dc.overlay(target, seed, self.get("accent_variant"), self.get("accent_contrast"))
            except dc.DynamicColorUnavailable as error:
                self.unavailable_reason = str(error)
        for name, palette in target.items():
            THEMES[name].clear()
            THEMES[name].update(palette)

    def fast_preview(self) -> None:
        """Instant, cheap preview: rewrite the palettes and repaint.

        Custom-painted widgets read the palette while painting, so a plain
        update() (about 5 ms) recolours them. Standard widgets still wait
        for the stylesheet, which the dialog applies once the user pauses."""
        self.refresh_palettes()
        motion.reset_cache()
        app = QApplication.instance()
        if app is not None:
            for widget in app.allWidgets():
                widget.update()

    # -- window ---------------------------------------------------------------------

    def material(self) -> str:
        material = self.get("window_material")
        return material if material != "none" and WindowEffects.material_supported() else "none"

    def decorate(self, stylesheet: str) -> str:
        material = self.material()
        glass.set_strength(self.get("glass_strength"))
        glass.set_reduce_transparency(self.get("reduce_transparency"))
        palette = THEMES[self.theme_name()]
        out = stylesheet
        if material != "none":
            out += mica_overlay(palette, material)
        return out + glass.glass_qss(palette, material != "none")

    def apply_window(self, theme_name: str) -> Dict[str, bool]:
        """Push material, title-bar colours and corners to the native window."""
        result = {"material": False, "titlebar": False, "corners": False}
        window = self.window
        want_glass = self.material() != "none"
        if window.testAttribute(Qt.WA_TranslucentBackground) != want_glass:
            window.setAttribute(Qt.WA_TranslucentBackground, want_glass)
            if window.isVisible():                # Qt applies the attribute on re-show
                window.hide()
                window.show()
        try:
            hwnd = int(window.winId())
        except Exception:  # noqa: BLE001
            self.last_result = result
            return result
        palette = THEMES[theme_name]
        result["material"] = WindowEffects.set_material(hwnd, self.material())
        if self.get("fx_titlebar"):
            result["titlebar"] = WindowEffects.set_titlebar(
                hwnd, theme_name == "dark", palette["surface_container_low"], palette["fg"], palette["outline_variant"])
        else:
            result["titlebar"] = WindowEffects.set_titlebar(hwnd, theme_name == "dark")
        result["corners"] = WindowEffects.set_corners(hwnd, True)
        self.last_result = result
        return result

    # -- motion ---------------------------------------------------------------------

    def begin_fade(self) -> Optional[_ThemeVeil]:
        window = self.window
        if not self.get("fx_theme_fade") or motion.reduced() or not window.isVisible():
            return None
        return _ThemeVeil(window, window.grab())

    def end_fade(self, veil: Optional[_ThemeVeil]) -> None:
        if veil is None:
            return
        veil.setGeometry(self.window.rect())
        veil.raise_()
        self._anim = _animate(self, 0.0, 1.0, "standard", veil.set_progress, veil.deleteLater)

    def fade_in_window(self) -> None:
        if not self.get("fx_window_fade") or motion.reduced():
            return
        window = self.window
        window.setWindowOpacity(0.0)
        self._anim = _animate(self, 0.0, 1.0, "emphasized", window.setWindowOpacity)


# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

class AppearanceDialog(ExpressiveDialog):
    """Changes preview live; Cancel puts everything back."""

    def __init__(self, manager: AppearanceManager, parent: Optional[QWidget] = None):
        super().__init__(parent, _tr("Colour and effects"), width=740, icon="palette")
        self.manager = manager
        self._original = manager.snapshot()
        self._busy = True
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(700)
        self._preview_timer.timeout.connect(self.flush_preview)
        m = manager
        # The dialog is tall, so its content scrolls on small screens.
        content = QWidget()
        content.setObjectName("pageRoot")
        content.setStyleSheet("QWidget#pageRoot { background: transparent; }")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 8, 0)
        body.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        scroll.setWidget(content)
        scroll.setMaximumHeight(640)
        scroll.setMinimumHeight(420)
        self.body_layout.addWidget(scroll, 1)

        body.addWidget(self._title(_tr("Colour")))
        self.source = Segmented([(k, _tr(v)) for k, v in SOURCES], m.get("accent_source"))
        self.source.valueChanged.connect(lambda v: self._set("accent_source", v))
        body.addWidget(self.source, 0, Qt.AlignLeft)

        self.presets = ChipGroup(exclusive=True)
        for name, hex_value in dc.SEED_PRESETS:
            self.presets.addChip(hex_value, _tr(name))
        if m.get("accent_color") in dict((h, n) for n, h in dc.SEED_PRESETS):
            self.presets.setValue(m.get("accent_color"))
        self.presets.valueChanged.connect(self._on_preset)
        body.addWidget(self.presets)
        self.theme_presets = ChipGroup(exclusive=True)
        for ident, info in presets.PRESETS.items():
            self.theme_presets.addChip(ident, _tr(info["label"]))
        self.theme_presets.setValue(m.get("theme_preset"))
        self.theme_presets.valueChanged.connect(self._on_theme_preset)
        body.addWidget(self.theme_presets)
        self.hex_field = TextField(_tr("Custom colour (hex)"), text=m.get("accent_color"), icon="palette")
        self.hex_field.textChanged.connect(self._on_hex)
        body.addWidget(self.hex_field)

        self.variant = ChipGroup(exclusive=True)
        for key, label in dc.VARIANTS:
            self.variant.addChip(key, _tr(label))
        self.variant.setValue(m.get("accent_variant"))
        self.variant.valueChanged.connect(lambda v: self._set("accent_variant", v))
        body.addWidget(self.variant)
        self.contrast = Segmented([(c, _tr(n)) for c, n in dc.CONTRASTS], self._nearest_contrast(m.get("accent_contrast")))
        self.contrast.valueChanged.connect(lambda v: self._set("accent_contrast", float(v)))
        body.addWidget(self.contrast, 0, Qt.AlignLeft)
        self.colour_note = QLabel("")
        self.colour_note.setWordWrap(True)
        self.colour_note.setProperty("role", "muted")
        body.addWidget(self.colour_note)

        body.addWidget(self._title(_tr("Window material")))
        self.material = Segmented([(k, _tr(v)) for k, v in MATERIALS], m.get("window_material"))
        self.material.valueChanged.connect(lambda v: self._set("window_material", v))
        body.addWidget(self.material, 0, Qt.AlignLeft)
        self.material_note = QLabel("")
        self.material_note.setWordWrap(True)
        self.material_note.setProperty("role", "muted")
        body.addWidget(self.material_note)

        body.addWidget(self._title(_tr("Glass")))
        self.glass = Segmented([(k, _tr(v)) for k, v in GLASS_STRENGTHS], m.get("glass_strength"))
        self.glass.valueChanged.connect(lambda v: self._set("glass_strength", v))
        body.addWidget(self.glass, 0, Qt.AlignLeft)

        body.addWidget(self._title(_tr("Effects")))
        self.switches: Dict[str, Switch] = {}
        for key, label in (
                           ("reduce_transparency", "Reduce transparency (solid surfaces)"),("fx_titlebar", "Colour the title bar to match"),
                           ("fx_theme_fade", "Fade between light and dark"),
                           ("fx_window_fade", "Fade the window in when it opens")):
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(QLabel(_tr(label)), 1)
            switch = Switch(m.get(key))
            switch.toggled.connect(lambda on, k=key: self._set(k, bool(on)))
            self.switches[key] = switch
            lay.addWidget(switch)
            body.addWidget(row)

        self.add_button(_tr("Reset"), "text", on_click=self._reset)
        self.add_button(_tr("Cancel"), "text", role="reject")
        self.add_button(_tr("Save"), "accent", role="accept", default=True)
        self._busy = False
        self._refresh_notes()

    @staticmethod
    def _nearest_contrast(value: float) -> float:
        return min((c for c, _ in dc.CONTRASTS), key=lambda c: abs(c - float(value)))

    @staticmethod
    def _title(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "subtitle")
        return label

    def _set(self, key: str, value) -> None:
        if self._busy:
            return
        self.manager.set(key, value)
        self._preview()

    def _on_preset(self, hex_value) -> None:
        if self._busy:
            return
        self._busy = True
        self.hex_field.setText(str(hex_value))
        self._busy = False
        self.manager.set("accent_color", str(hex_value))
        if self.manager.get("accent_source") == "default":
            self.source.setValue("color", emit=False)
            self.manager.set("accent_source", "color")
        self._preview()

    def _on_theme_preset(self, ident) -> None:
        if self._busy:
            return
        self.manager.set("theme_preset", str(ident))
        self.manager.set("accent_source", "preset")
        self._busy = True
        self.source.setValue("preset", emit=False)
        self._busy = False
        self._preview()

    def _on_hex(self, text: str) -> None:
        if self._busy:
            return
        value = dc.normalize_hex(text, None)
        self.hex_field.set_error("" if value or not text.strip() else _tr("Use six hex digits, like #1A73E8"))
        if not value:
            return
        self.manager.set("accent_color", value)
        if self.manager.get("accent_source") == "default":
            self.source.setValue("color", emit=False)
            self.manager.set("accent_source", "color")
        self._busy = True
        self.presets.setValues([value] if value in dict((h, n) for n, h in dc.SEED_PRESETS) else [])
        self._busy = False
        self._preview()

    def _preview(self) -> None:
        """Show the change at once with a cheap repaint, then restyle the whole
        app (slow) only after the user has paused, merging a burst into one."""
        self.manager.fast_preview()
        self._refresh_notes()
        self._preview_timer.start()

    def flush_preview(self) -> None:
        self._preview_timer.stop()
        window = self.manager.window
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            window._apply_theme(window.dark_mode)
        finally:
            QApplication.restoreOverrideCursor()
        self._refresh_notes()

    def _refresh_notes(self) -> None:
        m = self.manager
        source = m.get("accent_source")
        usable = source not in ("default", "preset")
        self.theme_presets.setEnabled(source == "preset")
        self.presets.setEnabled(usable)
        self.hex_field.setEnabled(source == "color")
        self.variant.setEnabled(usable)
        self.contrast.setEnabled(usable)
        notes = []
        if m.unavailable_reason:
            notes.append(m.unavailable_reason)
        if source == "system" and dc.windows_accent() is None:
            notes.append(_tr("The Windows accent colour is not available here; the chosen colour is used."))
        if source == "wallpaper" and m.wallpaper_seed() is None:
            notes.append(_tr("Could not read the wallpaper; the chosen colour is used."))
        if source == "preset":
            info = presets.get_preset(m.get("theme_preset"))
            if info and info["mode"] != m.theme_name():
                notes.append(tr("This preset is a {mode} theme; switch to {mode} mode to see it.", "MainWindow").format(mode=info["mode"]))
        if source not in ("default", "preset"):
            notes.append(tr("Seed colour: {c}", "MainWindow").format(c=m.current_seed()))
        self.colour_note.setText("  ".join(notes))
        supported = WindowEffects.material_supported()
        for key, _ in MATERIALS[1:]:
            self.material.setValueEnabled(key, supported)
        if supported:
            self.material_note.setText(_tr(
                "Mica needs Windows 11. If the window turns black or blank, choose None."))
        else:
            self.material_note.setText(_tr("Window materials need Windows 11 (build 22000 or newer)."))

    def _reset(self) -> None:
        self._busy = True
        for key, value in DEFAULTS.items():
            self.manager.set(key, value)
        self.source.setValue("default", emit=False)
        self.variant.setValue("tonal_spot")
        self.contrast.setValue(0.0, emit=False)
        self.material.setValue("none", emit=False)
        self.hex_field.setText(DEFAULTS["accent_color"])
        self.theme_presets.setValue(DEFAULTS["theme_preset"])
        self.glass.setValue(DEFAULTS["glass_strength"], emit=False)
        for key, switch in self.switches.items():
            switch.setChecked(DEFAULTS[key])
        self._busy = False
        self._preview()

    def accept(self) -> None:
        if self._preview_timer.isActive():
            self.flush_preview()
        super().accept()

    def reject(self) -> None:
        self._preview_timer.stop()
        self.manager.restore(self._original)
        window = self.manager.window
        window._apply_theme(window.dark_mode)
        super().reject()

# ============================================================================
# qt_bridge - Qt adapter: turns core.base.Event into Qt Signals, marshals
# ============================================================================

class QtScheduler(QObject, Scheduler):
    """Marshals a callable onto the thread that owns this object
    (always the GUI thread, since the app creates it there)."""

    _post = Signal(object)

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        self._post.connect(self._run, Qt.QueuedConnection)

    def post(self, fn: Callable, *args) -> None:
        self._post.emit((fn, args))

    def _run(self, payload) -> None:
        fn, args = payload
        fn(*args)


class QueueManagerAdapter(QObject):
    """Re-exposes core.base.Events as Qt Signals so existing widget
    code needs no changes."""

    item_added = Signal(str)
    item_changed = Signal(str)
    item_removed = Signal(str)
    group_added = Signal(str)
    group_changed = Signal(str)
    group_removed = Signal(str)
    queue_reordered = Signal()
    log = Signal(str)
    summary_changed = Signal()
    overall_progress_changed = Signal()
    queue_paused_changed = Signal(bool)
    notify = Signal(str, str, bool)
    queue_complete = Signal()
    webhook_event = Signal(str, str, bool)
    storage_warning = Signal(str, int)
    history_entry = Signal(dict)
    file_relocated = Signal(str, str)
    duplicate_skipped = Signal(str, str)

    def __init__(self, manager: QueueManager, parent=None) -> None:
        super().__init__(parent)
        self._manager = manager
        for name in (
            "item_added", "item_changed", "item_removed",
            "group_added", "group_changed", "group_removed",
            "queue_reordered", "log", "summary_changed",
            "overall_progress_changed", "queue_paused_changed",
            "notify", "queue_complete", "webhook_event",
            "storage_warning", "history_entry", "file_relocated", "duplicate_skipped",
        ):
            getattr(manager, name).connect(
                getattr(self, name).emit,
            )

    def __getattr__(self, name):
        # Only called for names not found normally. Without this guard a
        # lookup before _manager is set (or during teardown) recurses forever.
        if name.startswith("__") or name == "_manager":
            raise AttributeError(name)
        return getattr(self._manager, name)


# ---- global scheduler + run_in_background -----------------------------

_scheduler: Optional[QtScheduler] = None


def init_scheduler(parent=None) -> QtScheduler:
    """Call once from the GUI thread (DownloaderWindow.__init__)."""
    global _scheduler
    if _scheduler is None:
        _scheduler = QtScheduler(parent)
    return _scheduler


def run_in_background(fn, *args, on_done=None, on_error=None,
                      pool=None, **kwargs):
    if _scheduler is None:
        raise RuntimeError("tools.init_scheduler() must be called first")
    return core_workers.run_in_background(
        fn, *args,
        on_done=on_done, on_error=on_error,
        pool=pool, scheduler=_scheduler, **kwargs,
    )

# ============================================================================
# job_builder - Builds a DownloadJob for a bare URL from the saved options panel.
# ============================================================================




# ============================================================================
# api_bridge - Connects the Qt-free local API (core.integration) to the running window.
# ============================================================================

class GuiInvoker(QObject):
    """Runs a callable on the GUI thread and hands back its result (blocking the calling worker)."""
    _run = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._run.connect(self._exec, Qt.BlockingQueuedConnection)

    @Slot(object)
    def _exec(self, box: dict) -> None:
        try:
            box["result"] = box["fn"]()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the calling thread
            box["error"] = exc

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {"fn": fn}
        self._run.emit(box)
        if "error" in box:
            raise box["error"]
        return box.get("result")


class WindowBackend(ApiBackend):
    version = __version__

    def __init__(self, window):
        self.w = window

    def manager(self):
        return self.w._core_queue_manager

    def default_folder(self) -> str:
        panel = self.w.options_panel
        return str(panel.current_settings_dict().get("folder") or self.w.settings.get("folder")
                   or Path.home() / "Downloads")

    def add_urls(self, urls: List[str], folder: Optional[str], sha256: str = "", queue: str = "",
                 find_checksum: bool = False, mirrors: Optional[List[str]] = None,
                 allow_duplicates: bool = False, headers: Optional[dict] = None) -> List[str]:
        from core.queue_manager import apply_api_extras, build_download_job
        panel = self.w.options_panel
        target = Path(folder or panel.current_settings_dict().get("folder") or self.w.settings.get("folder")
                      or Path.home() / "Downloads").expanduser()
        target.mkdir(parents=True, exist_ok=True)
        base, retry = panel.current_outtmpl(), panel.retry_policy()
        ids = []
        # The same allow/block rules as pasting, the clipboard, the drop zone and the watch folder.
        allowed = [url for url in urls if self.w._url_allowed(url)]
        if urls and not allowed:
            from core.integration import ApiError
            raise ApiError(403, "Every address is blocked by your URL rules (Settings > Site rules).")
        for url in allowed:
            job = build_download_job(panel, target, base, retry, url, "API")
            apply_api_extras(job, sha256=sha256, queue=queue, find_checksum=find_checksum, mirrors=mirrors,
                             allow_duplicates=allow_duplicates, headers=headers)
            item_id = job.enqueue_with(self.manager(), auto_start=True)
            if item_id:
                ids.append(item_id)
        if ids and hasattr(self.w, "_show_notification"):
            # One quiet toast per capture; it never raises the window or takes focus.
            self.w._show_notification("Media Downloader Ultra", f"Added {len(ids)} download(s).", True)
        return ids

    def history(self, query: str, limit: int) -> List[dict]:
        from core import services as library
        rows = library.filter_entries(list(self.w.history_widget.history), query=query)
        rows = rows[-limit:][::-1]
        return [{k: e.get(k) for k in ("id", "title", "url", "website", "status", "date", "file_path", "format")} for e in rows]


class ApiController:
    """Owns the server; the window calls ``apply(enabled, port)`` whenever the setting changes."""

    def __init__(self, window):
        self.window = window
        self.invoker = GuiInvoker(window)
        self.server: Optional[ApiServer] = None
        self.token = load_or_create_token(API_TOKEN_PATH)
        from core.pairing import PairingBook
        self.pairing = PairingBook()

    def lan_wanted(self) -> bool:
        return bool(self.window.settings.get("lan_enabled", False))

    def apply(self, enabled: bool, port: int) -> str:
        """Start/stop to match the setting. Returns "" or an error message.

        With ``lan_enabled`` the server listens on the network, but only for the addresses of this computer, and a
        phone still needs a pairing code. Off by default."""
        if not enabled:
            self.stop()
            return ""
        lan = self.lan_wanted()
        host = "0.0.0.0" if lan else "127.0.0.1"
        if self.server and self.server.running and self.server.port == port and self.server.host == host:
            return ""
        self.stop()
        allowed = []
        if lan:
            import socket
            from core.pairing import lan_addresses
            allowed = lan_addresses() + [socket.gethostname().lower(), "@lan"]    # "@lan": any private IP, so a new address works
        service = ApiService(WindowBackend(self.window), self.token, invoke=self.invoker,
                             allowed_hosts=allowed, pairing=self.pairing)
        server = ApiServer(service, port, host)
        try:
            server.start()
        except OSError as exc:
            return f"Could not start the local API on port {port}: {exc}"
        self.server = server
        return ""

    def stop(self) -> None:
        if self.server:
            self.server.stop()
            self.server = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}" if self.server else ""

# ============================================================================
# i18n_qt - Installs a Qt-backed translator into core.base. Call from ui.main
# ============================================================================

def install_qt_translator() -> None:
    """Route core's tr() through Qt's translator; call once QApplication exists."""
    _core_i18n.set_translator(
        lambda text, context="App": QCoreApplication.translate(context, text)
    )

# ============================================================================
# ui_screenshot - Developer tool: renders every page of the real app to PNG files, for
# ============================================================================

FAKE_CHECK_RESULT = {
    "valid": True, "is_playlist": False,
    "info": {"title": "Sample video title that is fairly long to test wrapping", "uploader": "Channel",
             "view_count": 1200, "duration_string": "12:34"},
    "resolutions": [2160, 1080, 720], "audio_formats": [], "like_count": 10, "upload_date": "20250101",
    "video_id": "abc", "website": "YouTube",
    "formats": [
        {"format_id": "v", "vcodec": "avc1", "acodec": "none", "height": 1080, "fps": 60, "filesize": 1000, "tbr": 4500},
        {"format_id": "a", "vcodec": "none", "acodec": "mp4a", "filesize": 100},
    ],
}


def _parse_size(arg: str) -> tuple:
    width, height = arg.split("x")
    return int(width), int(height)


def screenshot_main(argv) -> int:
    from unittest.mock import patch          # developer command only: keep unittest out of normal launches
    # Only this developer command renders without a window; setting it at import time would make the real app headless.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)

    # Phase 2: --size overrides; otherwise render both approved sizes.
    if "--size" in argv:
        sizes = [_parse_size(argv[argv.index("--size") + 1])]
    else:
        sizes = [(1280, 820), (1024, 680)]

    dark = "--dark" in argv
    suffix = "-dark" if dark else ""

    app = QApplication(argv)
    with patch("lists.save_history", return_value=True):
        import main as app_main
        # Startup timers open modal dialogs (missing-FFmpeg check, restore-queue prompt)
        # and hit the network (update checks); none of that belongs in a screenshot run.
        quiet = ("_startup_dependency_check", "_check_saved_queue_state",
                 "_maybe_auto_check_ytdlp_update", "_maybe_auto_check_app_update")
        patches = [patch.object(app_main.DownloaderWindow, name, lambda self: None) for name in quiet]
        for p in patches:
            p.start()
        window = app_main.DownloaderWindow()
        window.resize(*sizes[0])
        window.show()
        if dark:
            window._apply_theme(True)
        for _ in range(5):
            app.processEvents()

        def run_now(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(FAKE_CHECK_RESULT)

        with patch("main.run_in_background", side_effect=run_now):
            window.url_text.setPlainText("https://youtube.com/watch?v=abc")
            window._scan_urls()
        for _ in range(5):
            app.processEvents()

        # Phase 2: exercise the queue badge so it appears in the shot.
        window.queue_manager.max_concurrent = 0
        window.queue_manager.enqueue(
            "https://example.test/one", {}, "Sample queued item", auto_start=False,
        )
        window.queue_manager.enqueue(
            "https://example.test/two", {}, "Second queued item", auto_start=False,
        )
        for _ in range(4):
            app.processEvents()

        for width, height in sizes:
            window.resize(width, height)
            for _ in range(4):
                app.processEvents()
            for name in ("download", "queue", "history", "tools", "settings"):
                window._show_page(name)
                for _ in range(4):
                    app.processEvents()
                window.grab().save(
                    str(out / f"{name}-{width}x{height}{suffix}.png")
                )
                print("saved", f"{name}-{width}x{height}{suffix}")
    return 0


if __name__ == "__main__":
    # Developer scripts: `python tools.py gallery` or `python tools.py screenshot [...]`.
    _commands = {"gallery": gallery_main, "screenshot": screenshot_main}
    if len(sys.argv) < 2 or sys.argv[1] not in _commands:
        sys.exit("usage: python tools.py {gallery|screenshot} [args]")
    sys.exit(_commands[sys.argv[1]]([sys.argv[0]] + sys.argv[2:]))
