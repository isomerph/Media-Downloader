"""
FFmpeg-based video post-processing layer.

Covers:
  * resize, fps convert, codec / bitrate change           (item 32)
  * compression presets (size / quality / compatibility)  (item 33)
  * crop, rotate, flip                                    (item 34)
  * split by time or target size                          (item 35)
  * HDR→SDR tone-mapping (zscale+tonemap / libplacebo)    (item 36)
  * deinterlace (yadif / bwdif)                           (item 37)
  * estimated output-size preview, size-targeted 2-pass   (item 38)
  * hardware encoders (NVENC / QSV / AMF / VideoToolbox)  (item 39)
  * quality-loss warning, stream-copy when possible       (item 40)
  * frame interpolation (minterpolate)                    (item 41)

Structure mirrors audio_processing.py exactly:
    VideoProcessingOptions -> build_video_filter_chain -> run_video_processing

Filter ordering, enforced by build_video_filter_chain and pinned by the
combination test in tests/test_video_processing.py:

    1. deinterlace        (everything downstream expects progressive)
    2. tonemap            (needs linear float format, must precede scale)
    3. crop               (reduces source region)
    4. transpose          (rotate; swaps output dimensions)
    5. hflip / vflip      (mirroring)
    6. scale              (target dimensions; after transpose)
    7. minterpolate       (frame count change; replaces fps)
    8. fps                (only if interpolation is off)

Getting this order wrong silently produces wrong output: scale before
transpose targets the wrong dimensions, tonemap after scale destroys
the HDR metadata, deinterlace after scale magnifies the comb artifacts.
The comment block above each step in the builder explains what breaks
if it's moved.
"""

from dataclasses import dataclass, field, replace as dataclass_replace
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from i18n import tr
from utils import find_ffmpeg, find_bundled_ffprobe, _subprocess_creation_flags
# Reuse the audio module's mature subprocess plumbing rather than
# duplicating ~150 lines. Both modules run ffmpeg the same way; the
# only difference is the argv they build.
from audio_processing import (
    _probe_duration,
    _run_ffmpeg_subprocess,
)


# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

# Codec family -> (software encoder, [hardware encoders], [stream-copy
# source codec_names]). Stream copy is only possible when the source
# codec_name matches one of the "copy" names for the chosen family -
# that's how a user picking "H.264" on an H.264 source gets a
# container-remux instead of a re-encode.
_CODEC_FAMILIES: dict = {
    "copy":   (None,       [], []),
    "h264":   ("libx264",  ["h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"],
               ["h264", "avc1"]),
    "h265":   ("libx265",  ["hevc_nvenc", "hevc_qsv", "hevc_amf", "hevc_videotoolbox"],
               ["hevc", "h265"]),
    "vp9":    ("libvpx-vp9", [], ["vp9"]),
    "av1":    ("libsvtav1", ["av1_nvenc", "av1_qsv"],
               ["av1", "av01"]),
}

CODEC_DISPLAY = {
    "copy": "Copy (no re-encode)",
    "h264": "H.264 (AVC)",
    "h265": "H.265 (HEVC)",
    "vp9":  "VP9",
    "av1":  "AV1",
}

# Software encoder -> available presets. Used to shape the encoder
# arguments; not every encoder accepts every preset name.
_ENCODER_PRESETS = {
    "libx264":      ["ultrafast", "superfast", "veryfast", "faster", "fast",
                     "medium", "slow", "slower", "veryslow"],
    "libx265":      ["ultrafast", "superfast", "veryfast", "faster", "fast",
                     "medium", "slow", "slower", "veryslow"],
    "libvpx-vp9":   ["realtime", "good", "best"],
    "libsvtav1":    ["0", "4", "6", "8", "10", "12"],
    "h264_nvenc":   ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "hevc_nvenc":   ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "av1_nvenc":    ["p1", "p2", "p3", "p4", "p5", "p6", "p7"],
    "h264_qsv":     ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
    "hevc_qsv":     ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
    "h264_amf":     ["speed", "balanced", "quality"],
    "hevc_amf":     ["speed", "balanced", "quality"],
    "h264_videotoolbox": [],
    "hevc_videotoolbox": [],
}

DEFAULT_PRESET_BY_ENCODER = {
    "libx264": "medium",
    "libx265": "medium",
    "libvpx-vp9": "good",
    "libsvtav1": "6",
    "h264_nvenc": "p4",
    "hevc_nvenc": "p4",
    "av1_nvenc": "p4",
    "h264_qsv": "medium",
    "hevc_qsv": "medium",
    "h264_amf": "balanced",
    "hevc_amf": "balanced",
}

# Compression presets (item 33). Each is a full recipe: encoder,
# quality mode + value, and a preset. Picking one overwrites the
# corresponding fields, but they stay individually editable.
COMPRESSION_PRESETS = {
    "Balanced (H.264, CRF 23)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 23,
        "encoder_preset": "medium",
    },
    "Small file (H.264, CRF 28)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 28,
        "encoder_preset": "slow",
    },
    "High quality (H.264, CRF 18)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 18,
        "encoder_preset": "slow",
    },
    "Most compatible (H.264 MP4)": {
        "video_codec": "h264", "quality_mode": "crf", "crf": 20,
        "encoder_preset": "medium", "force_yuv420p": True,
    },
    "Efficient (H.265, CRF 22)": {
        "video_codec": "h265", "quality_mode": "crf", "crf": 22,
        "encoder_preset": "slow",
    },
    "VP9 (web-friendly)": {
        "video_codec": "vp9", "quality_mode": "crf", "crf": 32,
        "encoder_preset": "good",
    },
}

DEINTERLACE_FILTERS = ["yadif", "bwdif"]
TONEMAP_METHODS = ["zscale", "libplacebo"]
SPLIT_MODES = ["none", "time", "size"]
ROTATE_OPTIONS = [0, 90, 180, 270]
INTERPOLATE_TARGETS = [30, 60, 90, 120]


# ---------------------------------------------------------------------------
# Options dataclass
# ---------------------------------------------------------------------------

@dataclass
class VideoProcessingOptions:
    """Every knob the video pipeline exposes.

    All fields default to "no change", so `VideoProcessingOptions()`
    is a no-op. The `video_codec = "copy"` default makes the naive
    instantiation actually useful: it means "remux the container with
    no re-encode", which is what a user who opens the dialog and only
    changes container format expects.

    Field grouping matches the review's item numbers so a future audit
    can map dataclass fields back to the checklist.
    """

    # Item 32: re-encode settings. `video_codec` picks the codec family
    # ("copy" for stream copy). `quality_mode` selects between the
    # three mutually-exclusive quality targets: "crf", "bitrate", or
    # "size". Exactly one of the three value fields is read, based on
    # `quality_mode`.
    video_codec: str = "copy"
    quality_mode: str = "crf"
    crf: int = 23
    bitrate_kbps: Optional[int] = None
    target_size_mb: Optional[float] = None
    encoder_preset: Optional[str] = None

    # Item 39: hardware encoding. When True, the software encoder for
    # `video_codec` is replaced by the first available hardware variant
    # from _CODEC_FAMILIES. If no hardware encoder is available at run
    # time, the pipeline silently falls back to software (a log line is
    # emitted by the runner).
    use_hardware_encoder: bool = False
    hardware_encoder: Optional[str] = None  # explicit override

    # Item 32: resolution. Either dimension may be None, meaning "keep
    # the source's". `scale_mode` controls how a single target dimension
    # interacts with the other one: "exact" forces both (with padding
    # or cropping to fit aspect ratio), "fit" preserves aspect ratio.
    target_width: Optional[int] = None
    target_height: Optional[int] = None
    scale_mode: str = "fit"  # "fit" | "exact"

    # Item 32: frame rate. `target_fps` is overridden by
    # `interpolate_to_fps` when both are set (interpolation already
    # changes the fps).
    target_fps: Optional[float] = None

    # Item 34: geometry.
    rotate: int = 0                       # 0, 90, 180, 270
    flip_horizontal: bool = False
    flip_vertical: bool = False
    crop_width: Optional[int] = None
    crop_height: Optional[int] = None
    crop_x: int = 0
    crop_y: int = 0

    # Item 35: split output.
    split_mode: str = "none"              # "none" | "time" | "size"
    split_seconds: Optional[int] = None
    split_size_mb: Optional[int] = None

    # Item 36: HDR→SDR tone-mapping.
    tonemap_hdr: bool = False
    tonemap_method: str = "zscale"        # "zscale" | "libplacebo"

    # Item 37: deinterlace.
    deinterlace: bool = False
    deinterlace_filter: str = "yadif"     # "yadif" | "bwdif"

    # Item 41: frame interpolation. Overrides `target_fps`.
    interpolate_to_fps: Optional[float] = None

    # Item 33 + 40: convenience. `force_yuv420p` pins the output pixel
    # format to yuv420p, which is what makes "Most compatible" broadly
    # playable. `force_faststart` adds -movflags +faststart for MP4.
    force_yuv420p: bool = False
    force_faststart: bool = False

    # Internal: the source's probed info, populated by the runner.
    # Not part of the dataclass's "user intent" - it's cached here so
    # build_video_filter_chain and can_stream_copy can consult it
    # without re-probing.
    _source_info: Optional[dict] = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------

def probe_video_info(path: str, timeout: float = 30.0) -> dict:
    """Probe a video file for the fields the pipeline needs.

    Returns a dict with these keys (None when the value couldn't be
    determined):

        duration        seconds
        bitrate_kbps    overall bitrate
        width, height   video pixel dimensions
        fps             average frame rate
        vcodec          codec_name string ("h264", "hevc", "vp9", "av1", ...)
        pix_fmt         pixel format string
        color_transfer  "smpte2084" / "arib-std-b67" / "bt709" / ...
        field_order     "progressive", "tt", "bb", "tb", "bt", None
        has_audio       bool

    Returns {} on any probe failure - callers treat that as "probe
    failed", which is the same as "all fields None". Never raises.
    """
    exe = find_bundled_ffprobe()
    if not exe:
        return {}
    try:
        result = subprocess.run(
            [
                exe, "-v", "error", "-show_streams", "-show_format",
                "-of", "json", path,
            ],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0:
        return {}
    try:
        data = json.loads(result.stdout)
    except (json.JSONDecodeError, ValueError):
        return {}

    info: dict = {}
    fmt = data.get("format") or {}
    try:
        info["duration"] = float(fmt.get("duration") or 0) or None
    except (TypeError, ValueError):
        info["duration"] = None
    try:
        info["bitrate_kbps"] = int(int(fmt.get("bit_rate") or 0) / 1000) or None
    except (TypeError, ValueError):
        info["bitrate_kbps"] = None

    video_stream = next(
        (s for s in data.get("streams") or [] if s.get("codec_type") == "video"),
        None,
    )
    audio_stream = next(
        (s for s in data.get("streams") or [] if s.get("codec_type") == "audio"),
        None,
    )
    if video_stream:
        info["width"] = video_stream.get("width")
        info["height"] = video_stream.get("height")
        info["vcodec"] = (video_stream.get("codec_name") or "").lower() or None
        info["pix_fmt"] = video_stream.get("pix_fmt")
        info["color_transfer"] = (
            (video_stream.get("color_transfer") or "").lower() or None
        )
        info["field_order"] = (
            (video_stream.get("field_order") or "").lower() or None
        )
        fps_str = (
            video_stream.get("avg_frame_rate")
            or video_stream.get("r_frame_rate")
            or ""
        )
        try:
            num, _, den = fps_str.partition("/")
            info["fps"] = (
                float(num) / float(den)
                if den and float(den) > 0
                else (float(num) if num else None)
            )
        except (ValueError, ZeroDivisionError):
            info["fps"] = None
    else:
        info["width"] = info["height"] = info["vcodec"] = None
        info["pix_fmt"] = info["color_transfer"] = info["field_order"] = None
        info["fps"] = None

    info["has_audio"] = audio_stream is not None
    return info


# ---------------------------------------------------------------------------
# Hardware encoder detection (item 39)
# ---------------------------------------------------------------------------

_HW_ENCODER_NAMES = (
    "h264_nvenc", "hevc_nvenc", "av1_nvenc",
    "h264_qsv", "hevc_qsv", "av1_qsv",
    "h264_amf", "hevc_amf",
    "h264_videotoolbox", "hevc_videotoolbox",
    "h264_vaapi", "hevc_vaapi",
)


def detect_hardware_encoders() -> dict:
    """Detect which hardware H.264 / H.265 / AV1 encoders are compiled
    into the ffmpeg binary the app uses.

    Returns {encoder_name: True} for every encoder present. Empty dict
    when ffmpeg is missing or its -encoders output can't be parsed.
    Cached per-process (the ffmpeg binary doesn't change at runtime).
    """
    global _HW_ENCODER_CACHE
    if _HW_ENCODER_CACHE is not None:
        return _HW_ENCODER_CACHE

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
            **_subprocess_creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE
    if result.returncode != 0:
        _HW_ENCODER_CACHE = {}
        return _HW_ENCODER_CACHE

    output = result.stdout or ""
    present = {}
    for name in _HW_ENCODER_NAMES:
        # "V....D h264_nvenc" etc. Anchor on whitespace + name +
        # end-of-token so a substring like "h264_nvenc_old" doesn't
        # accidentally match.
        if re.search(rf"\s{re.escape(name)}\s", output):
            present[name] = True
    _HW_ENCODER_CACHE = present
    return present


_HW_ENCODER_CACHE: Optional[dict] = None
# V5: separate cache for the "does this encoder actually work on
# this machine?" test. Populated lazily by _verify_hw_encoder, only
# when the user actually requests a hardware encoder - keeping dialog
# open fast on machines that never pick hardware.
_HW_VERIFIED_CACHE: dict = {}


def _verify_hw_encoder(ffmpeg: str, encoder: str) -> bool:
    """Test-encode one 32x32 frame with `encoder`. Returns True when
    it succeeds. Encoders compiled into ffmpeg but lacking a usable
    GPU / driver fail here (NVENC without a GPU, QSV without Intel,
    VAAPI without a device) and are skipped by _pick_encoder.

    Cached in _HW_VERIFIED_CACHE so a batch of N videos doesn't spawn
    N subprocesses. The result can't change within a session."""
    if encoder in _HW_VERIFIED_CACHE:
        return _HW_VERIFIED_CACHE[encoder]
    try:
        result = subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=32x32:d=0.04",
             "-frames:v", "1", "-c:v", encoder, "-f", "null", "-"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5,
            **_subprocess_creation_flags(),
        )
        ok = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    _HW_VERIFIED_CACHE[encoder] = ok
    return ok


def reset_hardware_encoder_cache() -> None:
    """Clear the detected-encoders cache. Only tests should need this -
    production code never changes ffmpeg binaries mid-run."""
    global _HW_ENCODER_CACHE
    _HW_ENCODER_CACHE = None
    _HW_VERIFIED_CACHE.clear()


# ---------------------------------------------------------------------------
# Filter chain builder
# ---------------------------------------------------------------------------

def build_video_filter_chain(options: VideoProcessingOptions,
                              source_info: Optional[dict] = None) -> str:
    """Return the -vf filter-chain string, or "" if no filters apply.

    The chain is built in the fixed order documented at the top of the
    module. Each step is guarded by its own options check so an unused
    step contributes nothing.

    `source_info` (optional) supplies the source resolution, frame rate,
    and color metadata. Without it, the deinterlace and tonemap steps
    still work (they don't need those fields), but the scale-mode
    "fit" path can only scale both dimensions - see the fit branch.
    """
    source_info = source_info or {}
    filters: List[str] = []

    # -- 1. Deinterlace (item 37). Must run first: every later filter
    # expects progressive frames. Running scale before deinterlace
    # doubles the comb artifacts before they're removed.
    if options.deinterlace:
        # yadif is fast, one-frame lookahead, good quality on most
        # sources. bwdif is slower but better at preserving detail on
        # high-motion footage. Both accept mode=send_field, which
        # halves the frame duration while keeping the frame count -
        # that's the "deinterlace without changing fps" behaviour most
        # users expect. mode=send_frame keeps the original fps but
        # loses one field's worth of temporal resolution.
        deint = options.deinterlace_filter or "yadif"
        if deint not in DEINTERLACE_FILTERS:
            deint = "yadif"
        filters.append(f"{deint}=mode=send_frame:parity=auto:deint=all")

    # -- 2. HDR→SDR (item 36). Both approaches need to run on the
    # source's original pixel format - if a scale filter ran first, the
    # tonemapper would be operating on already-lossy RGB8 data and the
    # output would have clipped highlights.
    #
    # V3 fix: zscale needs a known input transfer function. On a
    # *probed* source with no colour tags, it fails at run time with
    # "no packets" - the filterchain rejects the input and the whole
    # run produces nothing. Skip the tonemap when the probe
    # positively returned a non-HDR transfer, and log a note in the
    # caller (run_video_processing).
    #
    # An *empty* source_info is treated as "not probed" rather than
    # "probed and untagged": the unit tests, and any future caller
    # that doesn't probe first, still get the filter chain the way
    # the options ask for it. `run_video_processing` always probes,
    # so the production path never sees the empty case.
    _HDR_TRANSFERS = ("smpte2084", "arib-std-b67", "smpte428")
    _source_transfer = (
        (source_info.get("color_transfer") or "").lower()
    )
    _probed = bool(source_info)
    _should_tonemap = options.tonemap_hdr and (
        not _probed or _source_transfer in _HDR_TRANSFERS
    )
    if _should_tonemap:
        method = options.tonemap_method or "zscale"
        if method == "libplacebo":
            # Single-filter route. Requires a libplacebo-enabled ffmpeg
            # build; on builds without it, ffmpeg errors out and the
            # runner surfaces the error. That's preferable to silently
            # falling back to zscale, which produces visibly different
            # output.
            filters.append(
                "libplacebo=tonemapping=bt.2390:colorspace=bt709"
                ":color_primaries=bt709:color_trc=bt709"
            )
        else:
            # zscale route: two zscale passes with a tonemap in
            # between. The linear intermediate (format=gbrpf32le) is
            # what preserves the highlight roll-off; without it the
            # tonemapper operates on gamma-encoded values and clips.
            filters.append(
                "zscale=t=linear:npl=100,format=gbrpf32le,"
                "zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
            )

    # -- 3. Crop (item 34). Reduces the source region before scale.
    # Doing it after scale would force the scaler to process pixels
    # that are about to be thrown away.
    if options.crop_width and options.crop_height:
        x = max(0, options.crop_x)
        y = max(0, options.crop_y)
        filters.append(
            f"crop={int(options.crop_width)}:{int(options.crop_height)}:{x}:{y}"
        )

    # -- 4. Rotate (item 34). transpose changes the effective
    # dimensions, so it must precede scale - otherwise a "1920x1080
    # target" on a rotated 90-degree source would produce a 1920x1080
    # portrait video (wrong) instead of a 1080x1920 one (right).
    if options.rotate == 90:
        filters.append("transpose=1")   # 90° clockwise
    elif options.rotate == 180:
        # Double transpose is semantically cleaner than a dedicated
        # 180-degree filter (ffmpeg has none) and identical in output.
        filters.append("transpose=1,transpose=1")
    elif options.rotate == 270:
        filters.append("transpose=2")   # 90° counter-clockwise

    # -- 5. Flip (item 34). Order-agnostic with respect to scale, but
    # placed here for consistency with the rotate step above.
    if options.flip_horizontal:
        filters.append("hflip")
    if options.flip_vertical:
        filters.append("vflip")

    # -- 6. Scale (item 32). After transpose. When both dimensions are
    # set and scale_mode is "fit", the ffmpeg `scale` filter's own
    # -1-based aspect-ratio preservation does the work. When only one
    # dimension is set, we pass the source's other dimension *or* -1
    # (ffmpeg's "keep aspect ratio") depending on mode.
    width = options.target_width
    height = options.target_height
    if width or height:
        if options.scale_mode == "exact" and width and height:
            filters.append(f"scale={int(width)}:{int(height)}")
        elif width and height:
            # fit mode, both dims given: scale to fit inside the box
            # preserving aspect ratio, then pad. That's what
            # "fit inside 1080p" means to a user - the frame stays
            # 16:9 even if the source is 4:3.
            filters.append(
                f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=decrease,"
                f"pad={int(width)}:{int(height)}:(ow-iw)/2:(oh-ih)/2"
            )
        elif width:
            filters.append(f"scale={int(width)}:-1")
        else:
            filters.append(f"scale=-1:{int(height)}")

    # -- 7. Frame interpolation (item 41). Replaces the fps filter when
    # set. minterpolate runs at 10-100x realtime; the dialog warns
    # about this when the user enables it.
    if options.interpolate_to_fps and options.interpolate_to_fps > 0:
        filters.append(
            f"minterpolate=fps={float(options.interpolate_to_fps)}"
            ":mi_mode=mci:mc_mode=aobmc:vsbmc=1"
        )
    # -- 8. fps (item 32). Skipped when interpolate_to_fps is set -
    # the interpolator already produces the target fps.
    elif options.target_fps and options.target_fps > 0:
        filters.append(f"fps={float(options.target_fps)}")

    return ",".join(filters)


# ---------------------------------------------------------------------------
# Stream copy eligibility (item 40)
# ---------------------------------------------------------------------------

def can_stream_copy(options: VideoProcessingOptions,
                     source_info: dict) -> bool:
    """Return True when the pipeline can copy the video stream instead
    of re-encoding it.

    Stream copy is possible only when nothing in the options would
    change the video stream's decoded content:

      * No filters are applied (no crop/scale/rotate/deinterlace/
        tonemap/interpolate/fps change).
      * The chosen codec family matches the source's codec_name.
      * No quality change is requested (bitrate / CRF / target size
        all force re-encode, since stream copy has no quality knob).

    When True, the pipeline uses `-c:v copy` and the "quality loss"
    warning (item 40) is skipped - there's no quality loss to warn
    about.
    """
    if not source_info:
        return False
    if options.video_codec == "copy":
        return not build_video_filter_chain(options, source_info)

    family = _CODEC_FAMILIES.get(options.video_codec)
    if not family:
        return False
    _sw, _hw, copy_names = family
    source_codec = (source_info.get("vcodec") or "").lower()
    if not source_codec or source_codec not in copy_names:
        return False
    if build_video_filter_chain(options, source_info):
        return False
    if options.bitrate_kbps or options.target_size_mb:
        return False
    if options.quality_mode == "size" and options.target_size_mb:
        return False

    source_pix_fmt = (source_info.get("pix_fmt") or "").lower()
    if options.force_yuv420p and source_pix_fmt != "yuv420p":
        # The compatibility preset's pixel-format requirement is only
        # satisfiable by re-encoding.
        return False

    # A8: crf 23 is the "no explicit quality change" sentinel. A
    # non-default CRF normally forces re-encode - *except* when the
    # "Most compatible" preset is active (force_yuv420p=True) and
    # the source already satisfies it. In that case the preset's
    # goal is "make it broadly playable", which stream-copying an
    # already-h264/yuv420p source does perfectly. The CRF 20 in the
    # preset is nominal, not a request to re-encode to CRF 20.
    if options.crf is not None and options.crf != 23:
        compatibility_only = (
            options.force_yuv420p and source_pix_fmt == "yuv420p"
        )
        if not compatibility_only:
            return False
    return True


# ---------------------------------------------------------------------------
# Estimated output size (item 38)
# ---------------------------------------------------------------------------

def estimate_output_size_mb(options: VideoProcessingOptions,
                             source_info: dict) -> Optional[float]:
    """Rough output-size estimate in MB, or None when it can't be
    computed. The dialog displays this as a hint; it's not authoritative.
    """
    duration = source_info.get("duration")
    if not duration or duration <= 0:
        return None

    if options.quality_mode == "size" and options.target_size_mb:
        return float(options.target_size_mb)
    if options.quality_mode == "bitrate" and options.bitrate_kbps:
        return (options.bitrate_kbps * 1000 * duration) / (8 * 1024 * 1024)
    # CRF mode: no formula. Heuristic based on the source bitrate -
    # coarse enough that the dialog can show something plausible
    # without misleading the user, and the label says "~".
    source_bitrate = source_info.get("bitrate_kbps") or 4000
    # CRF 23 is roughly "same size as source at same resolution";
    # each 6 CRF points roughly halves the size.
    crf_delta = (options.crf or 23) - 23
    factor = 2 ** (-crf_delta / 6.0)
    estimate = (source_bitrate * factor * duration) / (8 * 1024)
    return max(0.1, estimate)


# ---------------------------------------------------------------------------
# Encoder argument builder
# ---------------------------------------------------------------------------

def _encoder_fallback_notes(options: VideoProcessingOptions,
                              source_info: Optional[dict]) -> List[str]:
    """V1: human-readable notes for any silent encoder substitution
    the pipeline is about to make.

    Currently only fires for the "copy codec + filter" contradiction.
    The returned list is threaded into the result dict so the dialog
    can show the user why their copy request is being upgraded.
    """
    notes: List[str] = []
    if options.video_codec == "copy" and source_info:
        if build_video_filter_chain(options, source_info):
            notes.append(
                "Codec 'Copy' can't be used with the selected filters; "
                "falling back to H.264."
            )
    return notes


def _pick_encoder(options: VideoProcessingOptions,
                   source_info: Optional[dict] = None) -> Tuple[str, bool]:
    """Resolve the actual ffmpeg encoder name and whether it's hardware.

    Returns (encoder_name, is_hardware). encoder_name may be "copy"
    (only when the user asked for it AND no filter is pending).

    V1: when the user's codec choice is "copy" but they've enabled a
    filter (crop / scale / rotate / deinterlace / tonemap / fps /
    interpolate / flip), ffmpeg refuses the run with
    "Filtergraph '<chain>' was specified, but codec copy was selected".
    This used to abort every such batch as "0 done / 1 failed".
    Silently upgrade to libx264 so the operation can complete; the
    caller logs a note (see _encoder_fallback_notes) so the user sees
    what happened.
    """
    if options.video_codec == "copy":
        if source_info is not None:
            if build_video_filter_chain(options, source_info):
                return "libx264", False
        return "copy", False
    family = _CODEC_FAMILIES.get(options.video_codec)
    if not family:
        return "libx264", False
    sw_encoder, hw_encoders, _copy_names = family

    if options.hardware_encoder:
        # Explicit override - assume the caller knows it's available.
        return options.hardware_encoder, True

    if options.use_hardware_encoder:
        available = detect_hardware_encoders()
        ffmpeg = find_ffmpeg()
        for hw in hw_encoders:
            if hw not in available:
                continue
            # V5: compiled-in is not the same as usable. Verify with a
            # tiny test encode before committing - ffmpeg fails hard
            # when the GPU / driver the encoder needs isn't present,
            # and there's no automatic fallback.
            if ffmpeg and _verify_hw_encoder(ffmpeg, hw):
                return hw, True
            # Non-functional on this machine - skip and try the next
            # candidate. If none work, fall through to software below.
        # Requested hardware but nothing usable - fall through to
        # software. The runner emits a log line about this.

    return sw_encoder, False


def build_encoder_args(options: VideoProcessingOptions,
                        source_info: dict,
                        pass_num: int = 0) -> List[str]:
    """Build the -c:v ... -preset ... -crf ... block for the encoder.

    `pass_num` is 0 for single-pass, 1 for pass 1 of two-pass, 2 for
    pass 2. Two-pass only kicks in for size-targeted encoding.
    """
    # V1: pass source_info so _pick_encoder can detect the
    # "copy + filter" contradiction and upgrade to libx264.
    encoder, is_hw = _pick_encoder(options, source_info)

    if encoder == "copy":
        return ["-c:v", "copy"]

    args: List[str] = ["-c:v", encoder]

    preset = options.encoder_preset
    available_presets = _ENCODER_PRESETS.get(encoder, [])
    if not preset or (available_presets and preset not in available_presets):
        preset = DEFAULT_PRESET_BY_ENCODER.get(encoder)
    if preset and available_presets:
        args.extend(["-preset", preset])

    # Encoder-specific quality knobs.
    if encoder.startswith("libx26"):
        # libx264 / libx265: CRF is the natural quality knob.
        if pass_num == 1:
            args.extend(["-crf", str(options.crf or 23)])
            args.extend(["-pass", "1"])
        elif pass_num == 2:
            args.extend(["-crf", str(options.crf or 23)])
            args.extend(["-pass", "2"])
        else:
            args.extend(["-crf", str(options.crf or 23)])
    elif encoder == "libvpx-vp9":
        # VP9 two-pass: pass 1 uses -b:v 0, pass 2 uses the target
        # bitrate or CRF. Any quality mode works with VP9's two-pass
        # structure; the review's item 38 support piggybacks on it.
        args.extend(["-b:v", "0"])
        if pass_num == 1:
            args.extend(["-pass", "1"])
        elif pass_num == 2:
            args.extend(["-pass", "2"])
        if options.quality_mode != "size" and options.crf is not None:
            args.extend(["-crf", str(options.crf)])
    elif encoder == "libsvtav1":
        # SVT-AV1 accepts a numeric preset (0-13) as its quality/speed
        # knob; we map "crf" onto it. AV1's CRF has a much wider range
        # than H.264/5.
        args.extend(["-crf", str(options.crf or 35)])
    elif encoder.endswith("_nvenc"):
        # NVENC: -rc vbr -cq N is the closest analogue to CRF. For
        # bitrate mode, use -b:v directly. Two-pass NVENC (multipass)
        # is a different mechanism; not exposed here.
        if options.quality_mode == "bitrate" and options.bitrate_kbps:
            args.extend(["-rc", "vbr", "-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-rc", "vbr", "-cq", str(options.crf or 23)])
    elif encoder.endswith("_qsv"):
        # QSV: -global_quality N, roughly analogous to CRF.
        if options.quality_mode == "bitrate" and options.bitrate_kbps:
            args.extend(["-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-global_quality", str(options.crf or 23)])
    elif encoder.endswith("_amf"):
        # AMF uses -rc cqp with separate I/P quality values.
        args.extend([
            "-rc", "cqp",
            "-qp_i", str(options.crf or 23),
            "-qp_p", str(options.crf or 23),
        ])
    elif encoder.endswith("_videotoolbox"):
        # VideoToolbox uses a 1-100 quality scale where higher is
        # better; map CRF 23 → quality 65.
        q = max(1, min(100, 100 - (options.crf or 23)))
        args.extend(["-q:v", str(q)])
    else:
        # Unknown encoder: fall back to bitrate mode so the output is
        # at least produced.
        if options.bitrate_kbps:
            args.extend(["-b:v", f"{options.bitrate_kbps}k"])
        else:
            args.extend(["-crf", str(options.crf or 23)])

    # -- 38: size-targeted bitrate. When the user sets a target file
    # size, we compute the required bitrate from the duration, falling
    # back to the estimator if the source duration is unknown. Audio
    # is copied, so no audio bitrate is subtracted - that would
    # under-shoot the target.
    if options.quality_mode == "size" and options.target_size_mb:
        duration = source_info.get("duration")
        if duration and duration > 0:
            # target_bits / duration = bitrate; convert to kbit/s.
            kbps = int(
                (options.target_size_mb * 8 * 1024 * 1024) / duration / 1000
            )
            kbps = max(50, kbps)
            # V1 fix: the previous code deleted "-crf" from args here,
            # which then made the cleanup loop below (which strips
            # "-crf" AND its value) never find a "-crf" to strip. The
            # value stayed orphaned and ffmpeg treated it as an output
            # path ("Error initializing the muxer for 23"). The loop
            # below already does the right thing; the deleted line was
            # the bug.
            # Drop any existing CRF value that was appended above.
            cleaned: List[str] = []
            skip_next = False
            for a in args:
                if skip_next:
                    skip_next = False
                    continue
                if a == "-crf":
                    skip_next = True
                    continue
                cleaned.append(a)
            args = cleaned + ["-b:v", f"{kbps}k"]

    # Force a broadly-compatible pixel format (item 33's "Most
    # compatible" preset).
    if options.force_yuv420p and encoder not in ("copy",):
        args.extend(["-pix_fmt", "yuv420p"])

    return args


# ---------------------------------------------------------------------------
# Full argv builder
# ---------------------------------------------------------------------------

def build_ffmpeg_args(options: VideoProcessingOptions,
                       input_path: str, output_path: str,
                       source_info: dict,
                       pass_num: int = 0,
                       passlog_prefix: Optional[str] = None) -> List[str]:
    """Build the full ffmpeg argv for a single processing run.

    `pass_num` is 0 (single-pass), 1 (pass 1), or 2 (pass 2).
    `passlog_prefix` is required for two-pass.

    `output_path` may be a segment pattern (`output_%03d.mp4`) when
    `options.split_mode != "none"` - the caller is responsible for
    building that pattern; this function treats it as an opaque
    destination.
    """
    ffmpeg = find_ffmpeg() or "ffmpeg"
    args: List[str] = [
        ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats",
        "-progress", "pipe:1", "-i", str(input_path),
    ]

    chain = build_video_filter_chain(options, source_info)
    if chain:
        args.extend(["-vf", chain])

    # Stream-copy bypass: can_stream_copy has already verified that no
    # filters and no quality changes are pending, so -c:v copy is safe.
    if can_stream_copy(options, source_info):
        args.extend(["-c:v", "copy"])
    else:
        args.extend(
            build_encoder_args(options, source_info, pass_num=pass_num)
        )

    # Two-pass: passlogfile for pass 1 and 2. Pass 1 discards output
    # via -f null. Pass 2 needs the real output format inferred from
    # the extension (ffmpeg handles that automatically).
    if pass_num == 1 and passlog_prefix:
        args.extend(["-passlogfile", passlog_prefix])
        args.extend(["-an"])
        args.extend(["-f", "null", _null_device()])
    elif pass_num == 2 and passlog_prefix:
        args.extend(["-passlogfile", passlog_prefix])

    # Audio: always copy when we're not touching the audio stream at
    # all. This is the case for every video-only operation (all of
    # P2's items). If a future feature needs audio re-encode (e.g.
    # loudness normalisation baked into a video transcode), it will
    # add its own -c:a args here.
    if pass_num != 1:
        args.extend(["-c:a", "copy"])

    # MP4 faststart (item 33's "Most compatible" preset). Ignored by
    # non-MP4 muxers; ffmpeg silently drops the flag.
    if options.force_faststart and pass_num != 1:
        args.extend(["-movflags", "+faststart"])

    # Split output (item 35): -f segment with -segment_time or -fs.
    # -reset_timestamps 1 makes each output start at 0 seconds, which
    # is what a user opening a piece expects (otherwise the second
    # piece's timeline begins at 60 s and some players refuse it).
    if options.split_mode != "none" and pass_num != 1:
        args.extend(["-f", "segment", "-reset_timestamps", "1"])
        if options.split_mode == "time" and options.split_seconds:
            args.extend(["-segment_time", str(int(options.split_seconds))])
        elif options.split_mode == "size" and options.split_size_mb:
            # -fs is in bytes. Segment boundaries snap to the nearest
            # keyframe, so actual file sizes may differ slightly.
            size_bytes = int(options.split_size_mb) * 1024 * 1024
            args.extend(["-fs", str(size_bytes)])

    # Pass 1 target is /dev/null, already appended above. Only append
    # the real destination for single-pass and pass 2.
    if pass_num != 1:
        args.append(str(output_path))
    return args


def _null_device() -> str:
    """The OS's null device. Windows: "NUL" (no /). POSIX: "/dev/null"."""
    return "NUL" if os.name == "nt" else "/dev/null"


def build_segment_pattern(output_path: str) -> str:
    """Convert a plain output path into an ffmpeg segment pattern.

    "video.mp4" -> "video_%03d.mp4"

    If the path already contains "%0Nd" (the user typed a pattern
    themselves), it's returned unchanged. Otherwise the pattern is
    inserted before the extension. Directories are preserved.
    """
    if re.search(r"%0\d+d", output_path):
        return output_path
    p = Path(output_path)
    return str(p.with_name(f"{p.stem}_%03d{p.suffix}"))


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_video_processing(options: VideoProcessingOptions,
                          input_path: str, output_path: str,
                          abort_event: Optional[threading.Event] = None,
                          on_progress: Optional[Callable[[float], None]] = None,
                          ) -> dict:
    """Execute the full video-processing pipeline.

    Steps:
      1. Probe the input for dimensions, duration, codec, and color.
      2. If quality_mode == "size", run a two-pass encode (pass 1 to
         null, pass 2 to the real destination).
      3. Otherwise, a single-pass encode.
      4. If split_mode != "none", the destination is a segment pattern
         and one ffmpeg invocation produces N output files.

    Returns {"ok", "aborted", "error", "output_path", "outputs"}:
      * output_path echoes the input destination (or the pattern, in
        split mode).
      * outputs is a list of paths actually produced. In single-output
        mode it's a one-element list; in split mode it's every
        segment file (discovered by globbing the pattern). Empty on
        failure.

    If `input_path == output_path` (in-place), the output is written to
    a temp file next to the destination and atomically renamed on
    success - matching audio_processing's in-place safety model.
    """
    # V2: initialise `notes` before the input check. The early "file
    # not found" return can't run _encoder_fallback_notes yet (there's
    # no probed source_info to reason about), but every return path in
    # this function includes a "notes" key, so the variable has to
    # exist from the start.
    notes: List[str] = []

    input_p = Path(input_path)
    output_p = Path(output_path)
    if not input_p.is_file():
        return {
            "ok": False, "aborted": False,
            "error": "Input file not found",
            "output_path": str(output_p), "outputs": [], "notes": notes,
        }

    source_info = probe_video_info(str(input_p))
    working = dataclass_replace(options, _source_info=source_info)

    # V1: build the fallback notes now that we've probed the source;
    # every downstream return path carries them.
    notes = _encoder_fallback_notes(working, source_info)

    # V3: log when tonemap was requested but the source was probed
    # and found to lack HDR colour metadata. The `and source_info`
    # guard matters: if the probe itself failed (empty dict), the
    # filter chain still runs (best effort), so a "skipped" note
    # would be misleading. Only log the skip when the probe
    # positively said "not HDR".
    if working.tonemap_hdr and source_info:
        _src_transfer = (
            (source_info.get("color_transfer") or "").lower()
        )
        if _src_transfer not in ("smpte2084", "arib-std-b67", "smpte428"):
            notes.append(
                "Source has no HDR colour metadata "
                f"(color_transfer: {_src_transfer or 'untagged'}); "
                "tonemap skipped."
            )
    # V2: the WebM container can only hold VP8 / VP9 / AV1 video
    # (and Opus / Vorbis audio). Encoding H.264 or H.265 into a .webm
    # output fails with "Invalid argument" at mux time. Because the
    # output extension always mirrors the input's, a user who picks
    # H.264 on a .webm source hits this on every run. Switch the
    # output to .mkv (universal container, holds the chosen codec
    # verbatim) and note it — the source file is left untouched.
    if (
        output_p.suffix.lower() == ".webm"
        and working.video_codec in ("h264", "h265")
    ):
        new_output = output_p.with_suffix(".mkv")
        notes.append(
            f"WebM can't hold {working.video_codec.upper()}; "
            f"writing to {new_output.name} instead."
        )
        output_p = new_output

    # In-place detection + temp path. In split mode, "in place" is
    # meaningless (the pattern produces new files); skip the check.
    overwrite_in_place = (
        working.split_mode == "none"
        and input_p.resolve() == output_p.resolve()
    )
    actual_output = output_p
    temp_output: Optional[Path] = None
    if overwrite_in_place:
        temp_output = output_p.with_name(
            output_p.name + ".tmp" + output_p.suffix
        )
        actual_output = temp_output

    # Split mode replaces the destination with a pattern.
    if working.split_mode != "none":
        actual_output = Path(build_segment_pattern(str(actual_output)))

    # Duration for progress + two-pass bitrate math.
    duration = source_info.get("duration") or _probe_duration(str(input_p))

    # Two-pass size-targeted encoding (item 38): run pass 1, then pass 2.
    two_pass = (
        working.quality_mode == "size"
        and working.target_size_mb is not None
        and working.split_mode == "none"  # segment muxer doesn't support two-pass
    )

    passlog_dir: Optional[str] = None
    passlog_prefix: Optional[str] = None
    try:
        if two_pass:
            passlog_dir = tempfile.mkdtemp(prefix="vp_pass_")
            passlog_prefix = str(Path(passlog_dir) / "ffmpeg2pass")

            # Pass 1 (analysis).
            args1 = build_ffmpeg_args(
                working, str(input_p), str(actual_output),
                source_info, pass_num=1, passlog_prefix=passlog_prefix,
            )
            result1 = _run_ffmpeg_subprocess(
                args1, abort_event=abort_event, timeout=7200.0,
                duration=None, on_progress=None,  # no progress on analysis pass
            )
            if result1.get("aborted"):
                return _aborted_result(output_p, notes)
            if not result1["ok"]:
                return _failed_result(
                    output_p,
                    f"Two-pass analysis failed: {result1['error']}",
                    notes,
                )

        # Pass 2 (or single-pass).
        args = build_ffmpeg_args(
            working, str(input_p), str(actual_output),
            source_info, pass_num=2 if two_pass else 0,
            passlog_prefix=passlog_prefix,
        )
        # Split mode is indeterminate: each segment's ffmpeg progress
        # resets, so the percent jumps 0→100 per segment. Fall back to
        # no progress callbacks and let the dialog show an indeterminate
        # bar instead.
        progress_cb = None if working.split_mode != "none" else on_progress
        result = _run_ffmpeg_subprocess(
            args, abort_event=abort_event, duration=duration,
            on_progress=progress_cb,
        )
        if result.get("aborted"):
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return _aborted_result(output_p)
        if not result["ok"]:
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return _failed_result(output_p, result["error"])

        # In-place: atomic rename.
        if temp_output is not None:
            try:
                os.replace(temp_output, output_p)
            except OSError as e:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
                return _failed_result(
                    output_p, f"Could not finalize output: {e}",
                )

        # Discover produced files (split mode: glob the pattern).
        outputs = [str(output_p)]
        if working.split_mode != "none":
            pattern_dir = actual_output.parent
            pattern_stem = actual_output.stem.replace("%03d", "*")
            produced = sorted(pattern_dir.glob(
                f"{pattern_stem}{actual_output.suffix}"
            ))
            outputs = [str(p) for p in produced]

        return {
            "ok": True, "aborted": False, "error": "",
            "output_path": str(output_p),
            "outputs": outputs,
            "notes": notes,
        }
    finally:
        if passlog_dir is not None:
            try:
                shutil.rmtree(passlog_dir, ignore_errors=True)
            except OSError:
                pass


def _aborted_result(output_path: Path, notes: Optional[List[str]] = None) -> dict:
    return {
        "ok": False, "aborted": True, "error": "Canceled",
        "output_path": str(output_path), "outputs": [],
        "notes": list(notes or []),
    }


def _failed_result(output_path: Path, message: str,
                    notes: Optional[List[str]] = None) -> dict:
    return {
        "ok": False, "aborted": False, "error": message,
        "output_path": str(output_path), "outputs": [],
        "notes": list(notes or []),
    }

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
    _progress_signal = Signal(int)
    _done_signal = Signal(dict)

    def __init__(self, parent=None, default_folder: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("Video Processing", "VideoProcessing"))
        self.resize(820, 840)
        self._default_folder = default_folder
        self._files: list = []
        self._abort_event: Optional[threading.Event] = None
        self._running = False
        self._available_encoders: dict = {}
        self._build()
        self._progress_signal.connect(self.progress.setValue)
        self._done_signal.connect(self._on_file_done)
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

    def _refresh_estimate(self) -> None:
        """Update the "estimated output size" hint. Uses the first
        selected file's metadata for the source; in a batch the label
        is just approximate."""
        if not self._files:
            self.estimate_label.setText("")
            return
        try:
            info = probe_video_info(self._files[0], timeout=10)
        except Exception:  # noqa: BLE001
            self.estimate_label.setText("")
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
            opts.quality_mode == "crf" and opts.crf != 23,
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
        # Check the first file only - if a batch mixes pre-encode and
        # copy-eligible sources, the warning still applies.
        first_info = probe_video_info(self._files[0], timeout=10)
        if first_info and not can_stream_copy(opts, first_info):
            if not self._confirm_quality_loss(opts):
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
        candidate = Path(self._current_out) / Path(src).name
        counter = 1
        while candidate.name.lower() in self._used_output_names:
            candidate = Path(self._current_out) / (
                f"{Path(src).stem}_{counter}{Path(src).suffix}"
            )
            counter += 1
        self._used_output_names.add(candidate.name.lower())
        return str(candidate)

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
            self._progress_signal.emit(int(pct))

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
            self._done_signal.emit(result)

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
        if result["ok"]:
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
                    error=result["error"],
                )
            )
        self._current_index += 1
        self._next_file()

    def _finish_batch(self, canceled: bool) -> None:
        self._running = False
        self._abort_event = None
        self.run_btn.setEnabled(True)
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

    def closeEvent(self, event) -> None:
        if self._running and self._abort_event is not None:
            reply = QMessageBox.question(
                self, tr("Processing in progress", "VideoProcessing"),
                tr("Cancel the current batch and close?", "VideoProcessing"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            self._abort_event.set()
        super().closeEvent(event)