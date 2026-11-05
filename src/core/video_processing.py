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
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from core.utils import find_ffmpeg, find_bundled_ffprobe, _subprocess_creation_flags
# Reuse the audio module's mature subprocess plumbing rather than
# duplicating ~150 lines. Both modules run ffmpeg the same way; the
# only difference is the argv they build.
from core.audio_processing import (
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
    try:
        info["audio_bitrate_kbps"] = (
            int(int((audio_stream or {}).get("bit_rate") or 0) / 1000) or None
        )
    except (TypeError, ValueError):
        info["audio_bitrate_kbps"] = None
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
    bitrate_mode = bool(options.quality_mode == "bitrate" and options.bitrate_kbps)
    if bitrate_mode and encoder in ("libx264", "libx265", "libvpx-vp9", "libsvtav1"):
        # The user asked for a bitrate: honour it instead of falling through
        # to the CRF branches below (which ignored it).
        args.extend(["-b:v", f"{int(options.bitrate_kbps)}k"])
    elif encoder.startswith("libx26"):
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
    # back to the estimator if the source duration is unknown. The copied
    # audio's bitrate and container overhead are subtracted below.
    if options.quality_mode == "size" and options.target_size_mb:
        duration = source_info.get("duration")
        if duration and duration > 0:
            # target_bits / duration = bitrate; convert to kbit/s.
            # The audio is copied, but it still takes bytes: take its bitrate
            # (128 kbps when unknown) and ~2% container overhead off the
            # budget, or the file overshoots the target.
            audio_kbps = 0
            if source_info.get("has_audio"):
                audio_kbps = source_info.get("audio_bitrate_kbps") or 128
            kbps = int(
                (options.target_size_mb * 8 * 1024 * 1024 * 0.98) / duration / 1000
            ) - audio_kbps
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
            # ffmpeg has no per-segment size option (-fs is a limit on the
            # whole output and silently truncates it), so the piece length
            # is derived from the estimated bitrate instead.
            seconds = size_split_seconds(options, source_info)
            if seconds:
                args.extend(["-segment_time", str(seconds)])

    # Pass 1 target is /dev/null, already appended above. Only append
    # the real destination for single-pass and pass 2.
    if pass_num != 1:
        args.append(str(output_path))
    return args


def _null_device() -> str:
    """The OS's null device. Windows: "NUL" (no /). POSIX: "/dev/null"."""
    return "NUL" if os.name == "nt" else "/dev/null"


def size_split_seconds(options: VideoProcessingOptions,
                       source_info: Optional[dict]) -> Optional[int]:
    """Piece length (seconds) that keeps each split piece under
    `split_size_mb`, or None when the duration is unknown.

    Based on the estimated output size with a 10% safety margin; pieces are
    cut at keyframes, so they are close to - not exactly - the target. With
    None the muxer writes a single piece, which loses nothing."""
    if not options.split_size_mb or not source_info:
        return None
    duration = source_info.get("duration")
    total_mb = estimate_output_size_mb(options, source_info)
    if not duration or duration <= 0 or not total_mb or total_mb <= 0:
        return None
    seconds = duration * float(options.split_size_mb) / total_mb * 0.9
    return max(1, int(seconds))


def discover_segments(pattern_path, started_at: float) -> List[str]:
    """Files a segment run produced, in order.

    Handles any %0Nd width and file names containing glob characters such
    as [ ] ; files written before `started_at` (left over from an earlier
    run into the same folder) are not reported."""
    pattern = Path(pattern_path)
    parts = re.split(r"%0\d+d", pattern.name)
    wildcard = "*".join(glob.escape(part) for part in parts)
    found = []
    for path in sorted(pattern.parent.glob(wildcard)):
        try:
            if path.stat().st_mtime >= started_at - 2.0:    # 2 s: coarse filesystem clocks
                found.append(str(path))
        except OSError:
            continue
    return found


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
        # BUG-47: the caller picked a free .webm name, not a free .mkv
        # one; ffmpeg runs with -y, so an existing file would be replaced.
        _counter = 1
        while new_output.exists() and new_output.resolve() != input_p.resolve():
            new_output = output_p.with_name(f"{output_p.stem} ({_counter}).mkv")
            _counter += 1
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
        # C01: an unguessable name, so nobody can pre-place a symlink there.
        temp_output = output_p.with_name(
            output_p.name + "." + uuid.uuid4().hex[:8] + ".tmp" + output_p.suffix
        )
        actual_output = temp_output

    # Split mode replaces the destination with a pattern.
    run_started = time.time()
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
            return _aborted_result(output_p, notes)
        if not result["ok"]:
            if temp_output is not None:
                try:
                    temp_output.unlink(missing_ok=True)
                except OSError:
                    pass
            return _failed_result(output_p, result["error"], notes)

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
                    output_p, f"Could not finalize output: {e}", notes,
                )

        # Discover produced files (split mode: glob the pattern).
        outputs = [str(output_p)]
        if working.split_mode != "none":
            outputs = discover_segments(actual_output, run_started)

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
