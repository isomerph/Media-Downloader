"""Phase 7 item 13: export/import the complete user state (split out of services.py)."""

import json
import os
import time

from core.base import (
    __version__,
    load_cookie_profiles,
    load_download_profiles,
    load_ignored_urls,
    load_url_rules,
    scrub_settings_for_export,
)
from core.history.library import MAX_IMPORT_BYTES

# ============================================================================
# comprehensive_export - Phase 7 item 13: export/import the complete user state.
# ============================================================================

EXPORT_SCHEMA_VERSION = 1


def _redact_cookie_profiles(profiles: list) -> list:
    """Strip the file_path from each cookie profile.

    A cookie profile's file_path is an absolute path under the
    exporter's home directory; on the recipient's machine it points
    nowhere useful, and on a shared systems the path itself may be
    sensitive (e.g. "/home/alice/.secrets/...").

    Everything else - name, source, browser, browser_profile - is
    preserved so the recipient can re-point the profile at their own
    cookie source without retyping the rest.
    """
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        clean.pop("file_path", None)
        out.append(clean)
    return out


def _scrub_download_profiles(profiles: list) -> list:
    """BUG-49: profiles hold full settings dicts (proxy, webhook, cookie
    file, post-download command, raw yt-dlp flags, folders). They get the
    same scrubbing as the main settings before leaving the machine."""
    out = []
    for profile in profiles or []:
        if not isinstance(profile, dict):
            continue
        clean = dict(profile)
        if isinstance(clean.get("settings"), dict):
            clean["settings"] = scrub_settings_for_export(clean["settings"])
        out.append(clean)
    return out


def merge_download_profiles(existing: list, incoming: list) -> list:
    """BUG-50: merge imported profiles into the local ones by id.

    Local profiles that are not in the file are kept; a profile with the
    same id is replaced; new ones are added. Entries that don't normalise
    are skipped. An imported profile can never bring a post-download
    command with it (same rule as the settings import)."""
    from core.base import normalize_download_profile

    merged = [p for p in (existing or []) if isinstance(p, dict)]
    index = {p.get("id"): i for i, p in enumerate(merged)}
    for raw in incoming or []:
        profile = normalize_download_profile(raw)
        if profile is None:
            continue
        if isinstance(profile.get("settings"), dict):
            profile["settings"] = _without_commands(
                profile["settings"]
            )  # no command, raw yt-dlp flag or webhook, at any depth
        if profile["id"] in index:
            merged[index[profile["id"]]] = profile
        else:
            index[profile["id"]] = len(merged)
            merged.append(profile)
    return merged


def build_export_payload(settings: dict) -> dict:
    """Assemble the export dict from the current state."""
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": __version__,
        "settings": scrub_settings_for_export(settings),
        "download_profiles": _scrub_download_profiles(load_download_profiles()),
        "cookie_profiles": _redact_cookie_profiles(load_cookie_profiles()),
        "url_rules": load_url_rules(),
        "site_profiles": _safe_load_site_profiles(),
        "ignored_urls": load_ignored_urls(),
        "subscriptions": _safe_load_subscriptions(),
        "site_rules": _safe_load_site_rules(),
        "queue_settings": _safe_load_queue_settings(),
    }


def _safe_load_queue_settings() -> dict:
    try:
        from core.base import load_queue_settings

        return load_queue_settings()
    except Exception:  # noqa: BLE001
        return {}


def _safe_load_subscriptions() -> list:
    try:
        from core.subscriptions import load_subscriptions

        return load_subscriptions()
    except Exception:  # noqa: BLE001
        return []


def _safe_load_site_rules() -> list:
    try:
        from core.downloads.siterules import load_rules

        return load_rules()
    except Exception:  # noqa: BLE001
        return []


def _safe_load_site_profiles() -> dict:
    """Load site profiles defensively. Missing module (shouldn't
    happen), missing file, or JSON error all yield {} so an export
    never fails because of this one auxiliary store."""
    try:
        from core.base import load_site_profiles

        return load_site_profiles()
    except Exception:  # noqa: BLE001
        return {}


def export_all(settings: dict, path: str) -> tuple[bool, str]:
    """Write the full export file. Returns (ok, message)."""
    payload = build_export_payload(settings)
    try:
        # Write to a temp file and replace, so a failed export can't leave
        # a half-written file at the chosen path.
        import tempfile

        fd, tmp_path = tempfile.mkstemp(
            prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(os.path.abspath(path))
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except (OSError, TypeError, ValueError) as e:
        return False, f"Could not write export file: {e}"
    return True, f"Exported to {path}"


_IMPORT_NEVER_KEYS = frozenset({"post_download_command", "raw_ydl_options", "webhook_url", "command"})


def _without_commands(value):
    """Drop what can run a program or send data away (a command after each download, raw yt-dlp flags such
    as --exec, a webhook address) from imported settings, at any depth. The export never contains them, so
    they can only come from a file somebody edited by hand."""
    if isinstance(value, dict):
        return {k: _without_commands(v) for k, v in value.items() if k not in _IMPORT_NEVER_KEYS}
    if isinstance(value, list):
        return [_without_commands(v) for v in value]
    return value


def load_export_file(path: str) -> tuple[bool, str, dict | None]:
    """Read and validate an export file. Returns (ok, message, payload).

    Rejects files whose schema_version is missing or greater than this
    build understands - forward-compatibility beats silently
    misapplying a future format.

    Does NOT check the payload's contents beyond top-level shape;
    individual sections are normalized by the caller before applying,
    so a hand-edited or partial file doesn't crash the app.
    """
    try:
        if os.path.getsize(path) > MAX_IMPORT_BYTES:
            return False, "Could not read export file: the file is too large.", None
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:  # ValueError covers bad JSON and non-UTF-8 files
        return False, f"Could not read export file: {e}", None

    if not isinstance(raw, dict):
        return False, "Export file must be a JSON object.", None

    version = raw.get("schema_version")
    if not isinstance(version, int) or version > EXPORT_SCHEMA_VERSION:
        return (
            False,
            (
                f"Export file has unsupported schema_version {version!r} "
                f"(this build understands up to {EXPORT_SCHEMA_VERSION})."
            ),
            None,
        )

    # Normalize shape so callers can assume presence.
    payload = {
        "settings": _without_commands(raw.get("settings")) if isinstance(raw.get("settings"), dict) else {},
        "download_profiles": raw.get("download_profiles") if isinstance(raw.get("download_profiles"), list) else [],
        "cookie_profiles": raw.get("cookie_profiles") if isinstance(raw.get("cookie_profiles"), list) else [],
        "url_rules": raw.get("url_rules")
        if isinstance(raw.get("url_rules"), dict)
        else {"allowlist": [], "blocklist": []},
        "site_profiles": raw.get("site_profiles") if isinstance(raw.get("site_profiles"), dict) else {},
        "ignored_urls": raw.get("ignored_urls") if isinstance(raw.get("ignored_urls"), list) else [],
        "subscriptions": raw.get("subscriptions") if isinstance(raw.get("subscriptions"), list) else [],
        "site_rules": raw.get("site_rules") if isinstance(raw.get("site_rules"), list) else [],
        "queue_settings": raw.get("queue_settings") if isinstance(raw.get("queue_settings"), dict) else {},
    }
    return True, "", payload


def describe_payload(payload: dict) -> str:
    """Human-readable summary for the import preview dialog."""
    return (
        f"Settings: {len(payload['settings'])} keys\n"
        f"Download profiles: {len(payload['download_profiles'])}\n"
        f"Cookie profiles: {len(payload['cookie_profiles'])} "
        f"(file paths will be missing — re-point them after import)\n"
        f"URL rules: "
        f"{len(payload['url_rules'].get('allowlist', []))} allow, "
        f"{len(payload['url_rules'].get('blocklist', []))} block\n"
        f"Site profiles: {len(payload['site_profiles'])}\n"
        f"Ignored URLs: {len(payload['ignored_urls'])}\n"
        f"Subscriptions: {len(payload.get('subscriptions', []))}\n"
        f"Site rules: {len(payload.get('site_rules', []))}\n"
        f"Queues: {len(payload.get('queue_settings', {}))}"
    )
