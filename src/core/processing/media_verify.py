"""media_verify.

Split out of core/processing/media.py; everything here is still importable from core.processing.media."""

import csv
import json
import math
import os
import platform
import subprocess
import threading
import time
from pathlib import Path

from core.base import VERIFY_SCOPE_OPTIONS, tr
from core.downloads.queue_report import (
    _csv_safe_cell,
)
from core.processing.media_duplicates import (
    sha256_file,
)
from core.processing.media_probe import (
    find_ffprobe,
)
from core.system.atomic_file import atomic_open
from core.utils import _subprocess_creation_flags, find_ffmpeg


def _low_priority_flags() -> dict:
    """Popen options that run the check below normal priority, so the machine stays usable while it decodes."""
    flags = _subprocess_creation_flags()
    if platform.system() == "Windows":
        flags["creationflags"] = flags.get("creationflags", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    else:
        flags["preexec_fn"] = lambda: os.nice(10)  # type: ignore[attr-defined,unused-ignore]
    return flags


def _probe_container_duration(path: str) -> float | None:
    """Return the container's declared duration in seconds, or None
    when it can't be determined.

    Uses a minimal ffprobe -show_entries query rather than the full
    probe_media_file, because this runs on the verification path where
    a file has just been downloaded and latency matters. Failure (no
    ffprobe, unparseable output, non-zero exit) is not an error - the
    caller treats None as "cannot check for truncation" and falls back
    to "decode succeeded = pass".

    Broad except is deliberate. A test may have patched
    media_tools.subprocess.Popen to a fake that subprocess.run can't
    work with; that shouldn't crash verification."""
    try:
        executable = find_ffprobe()
        if not executable:
            return None
        result = subprocess.run(
            [
                executable,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **_subprocess_creation_flags(),
        )
    except Exception:  # noqa: BLE001 - never let an ffprobe failure crash verification
        return None
    if result.returncode != 0:
        return None
    try:
        value = float(result.stdout.strip())
    except (ValueError, AttributeError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _parse_decoded_duration_us(stdout: str) -> float | None:
    """Extract the last `out_time_us=N` from ffmpeg's `-progress`
    output and return it in seconds, or None when no progress block
    was seen.

    ffmpeg emits periodic progress blocks on stdout when started with
    `-progress pipe:1`; each block ends with `progress=continue` (or
    `progress=end` on exit). The last block's `out_time_us` value is
    how far into the file ffmpeg actually decoded - which, for a
    truncated file, is where the readable data ran out.

    `out_time_us` is microseconds. `out_time_ms` is also microseconds
    despite the name (historical ffmpeg quirk); preferring the
    explicit `_us` field avoids having to remember that."""
    if not isinstance(stdout, str):
        return None
    latest_us = None
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("out_time_us="):
            value = line[len("out_time_us=") :].strip()
            try:
                latest_us = int(value)
            except ValueError:
                continue
    if latest_us is None or latest_us <= 0:
        return None
    return latest_us / 1_000_000.0


def verify_media_file(path: str, abort_event: threading.Event | None = None) -> dict:
    """Decode a completed media file and return its local SHA-256 fingerprint.

    A successful decode is a readability check, not proof that the
    download matches a trusted publisher checksum. The SHA-256 is useful
    only as a local fingerprint unless compared with a separately trusted
    digest.

    Two independent failure modes are checked:

      * `-xerror -err_detect explode` make ffmpeg exit non-zero on the
        first decode error, so a file whose bytes are corrupt anywhere
        in the middle of the stream is caught when ffmpeg's return code
        is inspected.

      * The container's declared duration (via ffprobe) is compared to
        the duration ffmpeg actually decoded (via `-progress pipe:1`).
        A file that was truncated at a packet boundary decodes cleanly
        up to the cut and then exits 0, so the return-code check alone
        would pass it. The duration comparison catches it: the decoded
        position is significantly short of the container's declared
        runtime.

    The tolerance is `max(1.0s, 2% of container duration)`. Some
    slack is required because a container duration is often a rounded
    value and some codecs stop a frame or two early; a truncated
    download, by contrast, is missing seconds-to-minutes of content,
    well past the tolerance.

    `abort_event`: an optional threading.Event. When set, the running
    ffmpeg decode is terminated within ~250ms and the result carries
    `aborted: True` instead of a decode error. QueueManager threads this
    through so a user's Cancel or Pause click during the (potentially
    long) verification pass actually does something - the previous
    `subprocess.run` call blocked until ffmpeg exited on its own,
    ignoring the click entirely.

    The 30-minute wall-clock timeout is preserved from the old
    subprocess.run call and enforced manually inside the poll loop."""
    media_path = Path(path)
    if not media_path.is_file():
        return {
            "available": False,
            "ok": False,
            "error": tr("The completed file could not be found for verification.", "MediaTools"),
        }
    try:
        size = media_path.stat().st_size
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    if size <= 0:
        return {"available": True, "ok": False, "error": tr("The downloaded file is empty.", "MediaTools")}

    executable = find_ffmpeg()
    if not executable:
        return {
            "available": False,
            "ok": False,
            "error": tr("FFmpeg was not found; media verification could not run.", "MediaTools"),
        }
    command = [
        executable,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-err_detect",
        "explode",
        # Machine-readable progress on stdout. Without this ffmpeg
        # writes nothing on stdout and the truncation check below has
        # no way to know how far into the file the decode actually got.
        # The poll loop already drains stdout via communicate(), so the
        # pipe can't fill up and block ffmpeg.
        "-progress",
        "pipe:1",
        # Two decoder threads, not one per core: the check should not take a whole laptop for half an hour.
        "-threads",
        "2",
        "-i",
        str(media_path),
        "-map",
        "0:v?",
        "-map",
        "0:a?",
        "-f",
        "null",
        "-",
    ]

    # Popen + a poll loop instead of subprocess.run: run() blocks until
    # the subprocess exits and offers no interruption hook, so a cancel
    # click during a 30-minute decode would do nothing until ffmpeg
    # finished on its own. Polling communicate() every 250ms lets us
    # notice the abort event within a quarter second and terminate
    # ffmpeg. communicate() is designed to be retried after
    # TimeoutExpired - its internal buffers keep accumulating, so
    # retrying doesn't lose output.
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_low_priority_flags(),
        )
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}

    timeout_seconds = 1800
    started_at = time.monotonic()
    stderr = ""
    try:
        while True:
            if abort_event is not None and abort_event.is_set():
                # Kill ffmpeg and drain its pipes so nothing leaks.
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {
                    "available": True,
                    "ok": False,
                    "aborted": True,
                    "error": tr("Verification was canceled.", "MediaTools"),
                }
            if time.monotonic() - started_at > timeout_seconds:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                return {"available": False, "ok": False, "error": tr("Verification timed out.", "MediaTools")}
            try:
                # Renamed from _stdout: the progress output now has a
                # use beyond "discard it" - see the truncation check
                # after the returncode test below.
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                # Expected: keep looping so the abort check runs again.
                continue
    except Exception as error:  # noqa: BLE001 - never let verification crash the queue
        try:
            process.kill()
        except OSError:
            pass
        return {"available": False, "ok": False, "error": str(error)}

    # At "-v error" ffmpeg prints only real errors, and a clean file prints nothing. -xerror does not turn every one
    # of them into a non-zero exit (a damaged packet in the container is reported and skipped, exit 0), so any text
    # on stderr counts as a failure too. Measured with ffmpeg 6.1.1 on a file with bytes flipped mid-stream.
    if process.returncode or (stderr or "").strip():
        return {
            "available": True,
            "ok": False,
            "error": (stderr or "").strip()[-3000:] or tr("FFmpeg reported a media decode error.", "MediaTools"),
        }

    # Truncation check. A file cut at a packet boundary decodes cleanly
    # to the cut and exits 0, so the return-code gate above treats it
    # as a successful verification. Comparing the decoded position to
    # the container's declared duration catches it.
    #
    # Both sides are best-effort: when either is unavailable (no
    # ffprobe, no progress output), the check is skipped rather than
    # failing the verification. That keeps a stripped-down environment
    # (or a future ffmpeg version that changes the progress format)
    # from turning a working decode into a "failed" result.
    #
    # Runs before the hash because the hash is the expensive part - if
    # the file is truncated, we want to bail out without reading
    # gigabytes of bytes that we already know are wrong.
    container_duration = _probe_container_duration(str(media_path))
    decoded_duration = _parse_decoded_duration_us(stdout)
    if container_duration is not None and decoded_duration is not None:
        tolerance = max(1.0, container_duration * 0.02)
        if decoded_duration < container_duration - tolerance:
            return {
                "available": True,
                "ok": False,
                "error": tr(
                    "Decode ended early: only {decoded:.1f}s of a "
                    "{container:.1f}s file was readable. The download "
                    "appears to be truncated.",
                    "MediaTools",
                ).format(
                    decoded=decoded_duration,
                    container=container_duration,
                ),
            }

    try:
        fingerprint = sha256_file(str(media_path), abort_event=abort_event)
    except OSError as error:
        return {"available": False, "ok": False, "error": str(error)}
    except Exception:
        # The abort between chunks raises DownloadCancelled (or the
        # fallback CancelledError) - route that to the same aborted
        # result shape as the ffmpeg poll loop, so the QueueManager
        # sees one consistent signal no matter which phase was
        # canceled. Any other exception is a genuine failure and
        # bubbles as "unavailable" rather than pretending it was a
        # clean cancel.
        if abort_event is not None and abort_event.is_set():
            return {
                "available": True,
                "ok": False,
                "aborted": True,
                "error": tr("Verification was canceled.", "MediaTools"),
            }
        raise
    if abort_event is not None and abort_event.is_set():
        return {
            "available": True,
            "ok": False,
            "aborted": True,
            "error": tr("Verification was canceled.", "MediaTools"),
        }
    return {"available": True, "ok": True, "sha256": fingerprint, "size": size}


# ---------------------------------------------------------------------------
# Verification history, automatic rules, and reports
# ---------------------------------------------------------------------------

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
    ".flv",
    ".m4v",
    ".ts",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".3g2",
    ".ogv",
    ".mts",
    ".m2ts",
    ".asf",
    ".vob",
}
AUDIO_EXTENSIONS = {
    ".mp3",
    ".m4a",
    ".aac",
    ".opus",
    ".ogg",
    ".oga",
    ".flac",
    ".wav",
    ".wma",
    ".aiff",
    ".aif",
    ".mka",
    ".ac3",
    ".amr",
    ".weba",
}
# These containers hold either kind of media (audio-only WebM, video Ogg), so
# the extension cannot say; both scopes accept them rather than silently skip.
AMBIGUOUS_EXTENSIONS = {".webm", ".ogg", ".mka"}
VERIFY_SCOPES = tuple(VERIFY_SCOPE_OPTIONS)
VERIFICATION_HISTORY_LIMIT = 20
VERIFICATION_STATUS_LABELS = {
    "passed": "Passed",
    "failed": "Failed",
    "unavailable": "Could not run",
    "skipped": "Skipped by rule",
    "running": "Running",
}


def verification_rules_from_settings(settings: dict) -> dict:
    """Normalize the automatic-verification settings into one rules dict."""
    max_size = settings.get("auto_verify_max_size_mb", 0)
    scope = settings.get("auto_verify_scope", VERIFY_SCOPES[0])
    return {
        "enabled": bool(settings.get("auto_verify_enabled", True)),
        "max_size_mb": (
            int(max_size)
            if isinstance(max_size, (int, float))
            and not isinstance(max_size, bool)
            and math.isfinite(max_size)
            and max_size >= 0
            else 0
        ),
        "scope": scope if scope in VERIFY_SCOPES else VERIFY_SCOPES[0],
    }


def should_auto_verify(rules: dict, file_path: str, size_bytes: int | None = None) -> tuple:
    """Return (True, "") when a finished download should be verified, else
    (False, reason) explaining which rule skipped it."""
    if not rules.get("enabled", True):
        return False, tr("Automatic verification is turned off.", "MediaTools")
    extension = Path(file_path).suffix.lower()
    scope = rules.get("scope", VERIFY_SCOPES[0])
    if scope == "Video only" and extension not in VIDEO_EXTENSIONS and extension not in AMBIGUOUS_EXTENSIONS:
        return False, tr("Skipped by rule: only video files are verified.", "MediaTools")
    if scope == "Audio only" and extension not in AUDIO_EXTENSIONS and extension not in AMBIGUOUS_EXTENSIONS:
        return False, tr("Skipped by rule: only audio files are verified.", "MediaTools")
    limit_mb = rules.get("max_size_mb", 0) or 0
    if limit_mb > 0:
        if size_bytes is None:
            try:
                size_bytes = os.path.getsize(file_path)
            except OSError:
                size_bytes = None
        if size_bytes is not None and size_bytes > limit_mb * 1024 * 1024:
            return False, tr(
                "Skipped by rule: file is larger than {limit} MB.",
                "MediaTools",
            ).format(limit=limit_mb)
    return True, ""


def apply_verification_result(entry: dict, result: dict, checked_at: str | None = None) -> dict:
    """Record one verification outcome on a history entry (in place) and
    append it to the entry's verification history. Returns the new record."""
    status = "passed" if result.get("ok") else ("failed" if result.get("available") else "unavailable")
    sha256 = result.get("sha256")
    previous = entry.get("file_sha256")
    record = {
        "checked_at": checked_at or time.strftime("%Y-%m-%d %H:%M"),
        "status": status,
        "sha256": sha256,
        "error": None if status == "passed" else result.get("error"),
        # True when the file's fingerprint differs from the last recorded one.
        "changed": bool(previous and sha256 and previous != sha256),
    }
    entry["verification_status"] = status
    entry["verification_error"] = record["error"]
    entry["verification_checked_at"] = record["checked_at"]
    if sha256:
        entry["file_sha256"] = sha256
    history = list(entry.get("verification_history") or [])
    history.append(record)
    entry["verification_history"] = history[-VERIFICATION_HISTORY_LIMIT:]
    return record


def seed_verification_history(entry: dict, checked_at: str | None = None) -> None:
    """Give an entry that was verified (or skipped) at download time its
    first history record, so the history view and reports are never empty
    for it. Does nothing if it already has history or no recorded status."""
    status = entry.get("verification_status")
    if not status or entry.get("verification_history"):
        return
    entry["verification_checked_at"] = checked_at or entry.get("date") or time.strftime("%Y-%m-%d %H:%M")
    entry["verification_history"] = [
        {
            "checked_at": entry["verification_checked_at"],
            "status": status,
            "sha256": entry.get("file_sha256"),
            "error": entry.get("verification_error"),
            "changed": False,
        }
    ]


def summarize_verification(entries: list) -> dict:
    counts = {"total": len(entries), "passed": 0, "failed": 0, "unavailable": 0, "skipped": 0, "not_recorded": 0}
    for entry in entries:
        status = entry.get("verification_status")
        counts[status if status in counts else "not_recorded"] += 1
    return counts


_VERIFICATION_REPORT_FIELDS = (
    "title",
    "file_path",
    "status",
    "sha256",
    "checked_at",
    "error",
    "checks",
    "hash_changed",
)


def _verification_report_row(entry: dict) -> dict:
    history = entry.get("verification_history") or []
    return {
        "title": entry.get("title", ""),
        "file_path": entry.get("file_path") or "",
        "status": entry.get("verification_status") or "not recorded",
        "sha256": entry.get("file_sha256") or "",
        "checked_at": entry.get("verification_checked_at") or "",
        "error": entry.get("verification_error") or "",
        "checks": len(history),
        "hash_changed": any(record.get("changed") for record in history),
    }


def export_verification_report(entries: list, destination: str) -> str:
    """Write verification results for history entries. The format follows
    the destination's extension: .json, .csv, or plain text otherwise."""
    rows = [_verification_report_row(entry) for entry in entries]
    summary = summarize_verification(entries)
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    extension = Path(destination).suffix.lower()
    if extension == ".json":
        with atomic_open(destination, encoding="utf-8") as report_file:
            json.dump({"generated_at": generated, "summary": summary, "entries": rows}, report_file, indent=2)
    elif extension == ".csv":
        with atomic_open(destination, encoding="utf-8-sig", newline="") as report_file:
            writer = csv.DictWriter(report_file, fieldnames=_VERIFICATION_REPORT_FIELDS)
            writer.writeheader()
            # Titles come from the web: neutralise spreadsheet formulas.
            writer.writerows({key: _csv_safe_cell(value) for key, value in row.items()} for row in rows)
    else:
        lines = [
            "Verification report",
            "===================",
            f"Generated: {generated}",
            "Files: {total} | Passed: {passed} | Failed: {failed} | Could not run: {unavailable} "
            "| Skipped: {skipped} | Not recorded: {not_recorded}".format(**summary),
            "",
        ]
        for row in rows:
            lines.append(f"{row['title']} [{row['status']}]")
            lines.append(f"  File: {row['file_path'] or 'unknown'}")
            if row["sha256"]:
                lines.append(f"  SHA-256: {row['sha256']}")
            if row["checked_at"]:
                lines.append(f"  Last checked: {row['checked_at']} ({row['checks']} check(s))")
            if row["hash_changed"]:
                lines.append("  WARNING: file contents changed between checks")
            if row["error"]:
                lines.append(f"  Error: {row['error']}")
            lines.append("")
        with atomic_open(destination, encoding="utf-8") as report_file:
            report_file.write("\n".join(lines))
    return destination
