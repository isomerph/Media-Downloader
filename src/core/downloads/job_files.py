"""Export/import batch job files (split out of queue_manager.py)."""

from __future__ import annotations

import json
import os
import time

from core.base import (
    _scrub_download_settings,
)

# ============================================================================
# job_files - Export/import batch job files.
# ============================================================================

JOB_FILE_SCHEMA_VERSION = 1


def export_job_file(path: str, urls: list[str], panel_settings: dict) -> tuple[bool, str]:
    """Write a job file. Returns (ok, message)."""
    if not urls:
        return False, "No URLs to export."
    payload = {
        "schema_version": JOB_FILE_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "options": _scrub_download_settings(panel_settings),
        "jobs": [{"url": u, "title": ""} for u in urls],
    }
    try:
        # V10: temp file + replace, so a crash mid-write can't leave a
        # truncated job file.
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as e:
        return False, f"Could not write job file: {e}"
    return True, f"Wrote {len(urls)} job(s) to {path}"


MAX_JOB_FILE_BYTES = 5 * 1024 * 1024


def import_job_file(path: str) -> tuple[bool, str, dict | None]:
    """Read a job file.

    Returns (ok, message, payload).
    payload has keys: options (dict), jobs (list of {"url", "title"}).
    """
    try:
        # V10: a job file is a few KB; refuse anything absurd instead of
        # loading it into memory.
        if os.path.getsize(path) > MAX_JOB_FILE_BYTES:
            return False, "Job file is too large.", None
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, RecursionError) as e:  # ValueError covers bad JSON and bad UTF-8
        return False, f"Could not read job file: {e}", None

    if not isinstance(raw, dict):
        return False, "Job file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > JOB_FILE_SCHEMA_VERSION:
        return (
            False,
            (
                f"Job file has unsupported schema_version {version!r} "
                f"(this build understands up to {JOB_FILE_SCHEMA_VERSION})."
            ),
            None,
        )

    jobs_in = raw.get("jobs") or []
    if not isinstance(jobs_in, list):
        return False, "Job file has malformed 'jobs' field.", None

    clean_jobs = []
    for entry in jobs_in:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url", "") or "").strip()
        if not url:
            continue
        clean_jobs.append(
            {
                "url": url,
                "title": str(entry.get("title", "") or ""),
            }
        )
    if not clean_jobs:
        return False, "Job file contains no usable URLs.", None

    options = raw.get("options")
    if not isinstance(options, dict):
        options = {}

    return (
        True,
        f"{len(clean_jobs)} job(s) loaded.",
        {
            "options": options,
            "jobs": clean_jobs,
        },
    )
