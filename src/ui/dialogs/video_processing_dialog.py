"""VideoProcessingDialog: Qt widget layer for core.processing.video_processing (split out of tools)."""

import os
import threading
from pathlib import Path

from PySide6.QtCore import (
    QObject,
    Signal,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid as _alive

from core.base import tr
from core.downloads.services import (
    heavy_pool,
)
from core.processing.media import (
    CODEC_DISPLAY,
    COMPRESSION_PRESETS,
    DEINTERLACE_FILTERS,
    INTERPOLATE_TARGETS,
    ROTATE_OPTIONS,
    TONEMAP_METHODS,
    VideoProcessingOptions,
    can_stream_copy,
    detect_hardware_encoders,
    estimate_output_size_mb,
    probe_video_info,
    run_video_processing,
)
from ui.system.qt_bridge import run_in_background


class _DialogSignals(QObject):
    """Cross-thread signal carrier. Qt auto-queues emissions from the
    worker thread onto the GUI thread because this QObject lives
    there."""

    progress = Signal(int)
    done = Signal(dict)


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
        self._abort_event: threading.Event | None = None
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
                tr(CODEC_DISPLAY[key], "VideoProcessing"),
                key,
            )
        self.codec_combo.setCurrentIndex(0)  # copy
        recode_form.addWidget(self.codec_combo, r, 1)
        r += 1

        self.hw_check = QCheckBox(
            tr("Use hardware encoder when available", "VideoProcessing"),
        )
        self.hw_check.setToolTip(
            tr(
                "Automatically picks NVENC / QSV / AMF / VideoToolbox if "
                "the ffmpeg binary supports it. Falls back to software on "
                "a machine without hardware encoders.",
                "VideoProcessing",
            )
        )
        recode_form.addWidget(self.hw_check, r, 0, 1, 2)
        r += 1

        recode_form.addWidget(
            QLabel(tr("Quality mode:", "VideoProcessing")),
            r,
            0,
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
            QLabel(tr("Bitrate:", "VideoProcessing")),
            r,
            0,
        )
        recode_form.addWidget(self.bitrate_spin, r, 1)
        r += 1

        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(1.0, 100_000.0)
        self.size_spin.setValue(100.0)
        self.size_spin.setSuffix(" MB")
        self.size_spin.valueChanged.connect(self._refresh_estimate)
        recode_form.addWidget(
            QLabel(tr("Target file size:", "VideoProcessing")),
            r,
            0,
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
            QLabel(tr("Scaling mode:", "VideoProcessing")),
            rr,
            0,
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
            QLabel(tr("Deinterlace:", "VideoProcessing")),
            fr,
            0,
        )
        self.deint_combo = QComboBox()
        self.deint_combo.addItem(tr("Off", "VideoProcessing"), "")
        for name in DEINTERLACE_FILTERS:
            self.deint_combo.addItem(name, name)
        filt_form.addWidget(self.deint_combo, fr, 1)
        fr += 1

        filt_form.addWidget(
            QLabel(tr("HDR→SDR tone-map:", "VideoProcessing")),
            fr,
            0,
        )
        self.tonemap_combo = QComboBox()
        self.tonemap_combo.addItem(tr("Off", "VideoProcessing"), "")
        for name in TONEMAP_METHODS:
            self.tonemap_combo.addItem(name, name)
        filt_form.addWidget(self.tonemap_combo, fr, 1)
        fr += 1

        filt_form.addWidget(
            QLabel(tr("Frame interpolation:", "VideoProcessing")),
            fr,
            0,
        )
        self.interp_combo = QComboBox()
        self.interp_combo.addItem(tr("Off", "VideoProcessing"), None)
        for fps in INTERPOLATE_TARGETS:
            self.interp_combo.addItem(f"{fps} fps", fps)
        self.interp_combo.setToolTip(
            tr(
                "minterpolate synthesizes new frames. Very slow: expect "
                "10-100× the source duration even on modern hardware. "
                "Not recommended unless you specifically need smooth "
                "motion at a higher frame rate.",
                "VideoProcessing",
            )
        )
        filt_form.addWidget(self.interp_combo, fr, 1)
        fr += 1

        inner_layout.addWidget(filt_box)

        # ---- Split ----
        split_box = QGroupBox(tr("Split output", "VideoProcessing"))
        split_form = QGridLayout(split_box)
        sr = 0

        split_form.addWidget(
            QLabel(tr("Split mode:", "VideoProcessing")),
            sr,
            0,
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
        self.split_seconds_spin.setToolTip(
            tr(
                "Target length per part. With stream copy, cuts snap to the "
                "nearest keyframe, so actual part lengths may differ from "
                "the target. Re-encode the video to cut at exact times.",
                "VideoProcessing",
            )
        )
        split_form.addWidget(self.split_seconds_spin, sr, 1)
        sr += 1

        split_form.addWidget(QLabel(tr("Megabytes per part:", "VideoProcessing")), sr, 0)
        self.split_mb_spin = QSpinBox()
        self.split_mb_spin.setRange(1, 100_000)
        self.split_mb_spin.setValue(100)
        self.split_mb_spin.setSuffix(" MB")
        self.split_mb_spin.setToolTip(
            tr(
                "Target size per part. Cuts happen at keyframes with stream "
                "copy, so actual sizes may exceed the target - the next "
                "keyframe after the target is reached marks the cut.",
                "VideoProcessing",
            )
        )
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
            self.hw_check.setToolTip(
                tr(
                    "No hardware encoders found in this ffmpeg build.",
                    "VideoProcessing",
                )
            )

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

    def _cached_info(self, path: str) -> dict | None:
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
                tr("Estimated output size: ~{n:.1f} MB (based on the first file)", "VideoProcessing").format(n=size_mb),
            )
        else:
            self.estimate_label.setText(
                tr("Estimated output size: ~{n:.1f} MB per file", "VideoProcessing").format(n=size_mb),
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
            self,
            tr("Select video files", "VideoProcessing"),
            self._default_folder,
            tr("Video (*.mp4 *.mkv *.webm *.mov *.avi *.m4v *.ts *.wmv);;All files (*)", "VideoProcessing"),
        )
        self.add_paths(paths)

    def add_paths(self, paths) -> None:
        """Add files to the list (from the picker, or handed over by the History page)."""
        for p in paths or []:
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
            self,
            tr("Choose output folder", "VideoProcessing"),
            self.output_edit.text() or self._default_folder,
        )
        if folder:
            self.output_edit.setText(folder)

    # ------------------------------------------------------------------
    # Options snapshot
    # ------------------------------------------------------------------

    def _read_options(self) -> VideoProcessingOptions:
        mode = "crf" if self.crf_radio.isChecked() else "bitrate" if self.bitrate_radio.isChecked() else "size"
        preset_name = self.preset_combo.currentData()
        preset = COMPRESSION_PRESETS.get(preset_name or "", {}) if preset_name else {}
        return VideoProcessingOptions(
            video_codec=self.codec_combo.currentData() or "copy",
            quality_mode=mode,
            crf=int(self.crf_spin.value()),
            bitrate_kbps=(int(self.bitrate_spin.value()) if self.bitrate_radio.isChecked() else None),
            target_size_mb=(float(self.size_spin.value()) if self.size_radio.isChecked() else None),
            encoder_preset=preset.get("encoder_preset"),
            use_hardware_encoder=self.hw_check.isChecked() and self.hw_check.isEnabled(),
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
            split_seconds=(int(self.split_seconds_spin.value()) if self.split_combo.currentData() == "time" else None),
            split_size_mb=(int(self.split_mb_spin.value()) if self.split_combo.currentData() == "size" else None),
            tonemap_hdr=bool(self.tonemap_combo.currentData()),
            tonemap_method=self.tonemap_combo.currentData() or "zscale",
            deinterlace=bool(self.deint_combo.currentData()),
            deinterlace_filter=self.deint_combo.currentData() or "yadif",
            interpolate_to_fps=self.interp_combo.currentData(),
            force_yuv420p=bool(preset.get("force_yuv420p", False)),
            force_faststart=bool(preset.get("force_yuv420p", False)),
        )

    def _has_any_effect(self, opts: VideoProcessingOptions) -> bool:
        return any(
            [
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
            ]
        )

    # ------------------------------------------------------------------
    # Run / cancel
    # ------------------------------------------------------------------

    def _run(self) -> None:
        if self._running:
            return
        if not self._files:
            QMessageBox.information(
                self,
                tr("Video Processing", "VideoProcessing"),
                tr("Select at least one file first.", "VideoProcessing"),
            )
            return
        opts = self._read_options()
        if not self._has_any_effect(opts):
            QMessageBox.information(
                self,
                tr("Video Processing", "VideoProcessing"),
                tr(
                    "No processing options are enabled. Pick a preset, adjust a setting, or change the codec.",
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
                self,
                tr("Video Processing", "VideoProcessing"),
                tr("Output folder does not exist: {p}", "VideoProcessing").format(p=out_folder),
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
            self,
            tr("Re-encoding will lose some quality", "VideoProcessing"),
            tr(
                "The chosen settings require a full re-encode, which "
                "cannot preserve the source quality exactly.\n\n"
                "Use a low CRF value (18-20) for visually lossless "
                "output, or pick Copy as the codec and remove all "
                "filters for a no-loss remux.\n\nContinue?",
                "VideoProcessing",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _confirm_interpolation(self, opts: VideoProcessingOptions) -> bool:
        reply = QMessageBox.question(
            self,
            tr("Frame interpolation is slow", "VideoProcessing"),
            tr(
                "Frame interpolation (minterpolate) is very slow - often "
                "10-100× the source duration. A 10-minute video can take "
                "several hours.\n\nProceed?",
                "VideoProcessing",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _process_sequential(self, files: list, opts: VideoProcessingOptions, out_folder: str) -> None:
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
        from core.downloads.queue_manager import unique_output_path

        return str(
            unique_output_path(
                self._current_out,
                src,
                self._used_output_names,
            )
        )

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
                i=self._current_index + 1,
                n=len(self._current_files),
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
                    opts,
                    src,
                    dst,
                    abort_event=abort_event,
                    on_progress=progress_cb,
                )
            except Exception as e:  # noqa: BLE001
                result = {
                    "ok": False,
                    "aborted": False,
                    "error": f"Unexpected error: {e}",
                    "output_path": dst,
                    "outputs": [],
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
                    tr("Done: {n} files written to {folder}", "VideoProcessing").format(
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
                tr("Batch complete: {ok} done, {fail} failed.", "VideoProcessing").format(
                    ok=self._success_count,
                    fail=self._fail_count,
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
                self,
                tr("Processing in progress", "VideoProcessing"),
                tr("Cancel the current batch and close?", "VideoProcessing"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            self._abort_event.set()
        super().reject()
