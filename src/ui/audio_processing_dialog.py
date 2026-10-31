"""AudioProcessingDialog: Qt widget layer for core.audio_processing."""
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from core.audio_processing import (
    AUDIO_PROCESSING_PROFILES,
    AudioProcessingOptions,
    run_audio_processing,
)
from core.i18n import tr


class _DialogSignals(QObject):
    """Cross-thread signal carrier. Qt auto-queues emissions from the
    worker thread onto the GUI thread because this QObject lives
    there."""
    progress = Signal(int)
    done = Signal(dict)

# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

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
            candidate = Path(out_folder) / Path(src).name
            counter = 1
            while candidate.name.lower() in self._used_output_names:
                candidate = Path(out_folder) / (
                    f"{Path(src).stem}_{counter}{Path(src).suffix}"
                )
                counter += 1
            self._used_output_names.add(candidate.name.lower())
            dst = str(candidate)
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
        if result["ok"]:
            self._success_count += 1
            self._append_log(
                tr("Done: {path}", "AudioProcessing").format(
                    path=result["output_path"],
                )
            )
        else:
            self._fail_count += 1
            self._append_log(
                tr("Failed: {name} - {error}", "AudioProcessing").format(
                    name=Path(self._current_files[self._current_index]).name,
                    error=result["error"],
                )
            )
        self._current_index += 1
        self._next_file()

    def _finish_batch(self, canceled: bool) -> None:
        self._running = False
        self._abort_event = None
        self.run_btn.setEnabled(True)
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

    def closeEvent(self, event) -> None:
        if self._running and self._abort_event is not None:
            reply = QMessageBox.question(
                self, tr("Processing in progress", "AudioProcessing"),
                tr("Cancel the current batch and close?", "AudioProcessing"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            self._abort_event.set()
        super().closeEvent(event)