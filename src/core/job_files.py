"""
Export/import batch job files.

A job file is a JSON document capturing the *inputs* to a batch:
the URLs and the options-panel snapshot that was current when the
file was written. Every credential-bearing field is stripped by the
same filters that protect the queue-state file
(persistence._scrub_download_settings), so a job file is safe to
share or commit to a repo.

Format:

    {
        "schema_version": 1,
        "generated_at": "2026-01-01 09:00:00",
        "options": { ... panel snapshot, scrubbed ... },
        "jobs": [
            {"url": "https://...", "title": "..."},
            ...
        ]
    }

Import tolerates missing keys by falling back to defaults and
refuses to load anything whose schema_version is greater than this
module understands - forward-compatibility beats silently
misreading a future format.
"""

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.persistence import _scrub_download_settings

JOB_FILE_SCHEMA_VERSION = 1


def export_job_file(path: str,
                     urls: List[str],
                     panel_settings: Dict) -> Tuple[bool, str]:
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


def import_job_file(path: str) -> Tuple[bool, str, Optional[Dict]]:
    """Read a job file.

    Returns (ok, message, payload).
    payload has keys: options (dict), jobs (list of {"url", "title"}).
    """
    try:
        # V10: a job file is a few KB; refuse anything absurd instead of
        # loading it into memory.
        if os.path.getsize(path) > MAX_JOB_FILE_BYTES:
            return False, "Job file is too large.", None
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        return False, f"Could not read job file: {e}", None

    if not isinstance(raw, dict):
        return False, "Job file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > JOB_FILE_SCHEMA_VERSION:
        return False, (
            f"Job file has unsupported schema_version {version!r} "
            f"(this build understands up to {JOB_FILE_SCHEMA_VERSION})."
        ), None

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
        clean_jobs.append({
            "url": url,
            "title": str(entry.get("title", "") or ""),
        })
    if not clean_jobs:
        return False, "Job file contains no usable URLs.", None

    options = raw.get("options")
    if not isinstance(options, dict):
        options = {}

    return True, f"{len(clean_jobs)} job(s) loaded.", {
        "options": options,
        "jobs": clean_jobs,
    }