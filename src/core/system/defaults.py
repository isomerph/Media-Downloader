""" "Make this my default download manager": one checklist of everything that has to be true, and one call that fixes it.

Qt-free. ``collect`` reads the state, ``apply_fixes`` makes every item right, ``repair`` quietly re-points entries
that are ours after the app moved or a browser/Windows update dropped something. Nothing here touches a type that
another program owns except to report it."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from core.system import associations, autostart, integration, suppressed

EXTENSION_FRESH_SECONDS = 14 * 24 * 3600
NAG_INTERVAL_SECONDS = 24 * 3600


@dataclass
class Check:
    key: str
    label: str
    ok: bool
    detail: str = ""
    fixable: bool = True  # False when only the user can fix it (e.g. install the extension)


def collect(
    settings: dict | None = None,
    reg=None,
    now: float | None = None,
    host: dict[str, bool] | None = None,
    extension_seen: float | None = -1.0,
) -> list[Check]:
    settings = settings or {}
    now = time.time() if now is None else now
    assoc = associations.status(reg)
    rows: list[Check] = []
    for key, label in associations.labels():
        rows.append(
            Check(
                key, label, bool(assoc.get(key)), "" if assoc.get(key) else "Another program (or nobody) opens these."
            )
        )
    wants_autostart = settings.get("start_with_windows", True) is not False  # False = the person turned it off
    current = autostart.is_current(reg)
    rows.append(
        Check(
            "autostart",
            "Starts with Windows",
            current,
            ""
            if current
            else (
                "Downloads from your browser need the app running."
                if wants_autostart
                else "Turned off in the settings."
            ),
            fixable=wants_autostart,
        )
    )
    hosts = integration.host_status(reg) if host is None else host
    connected = [b for b, ok in hosts.items() if ok]
    rows.append(
        Check(
            "host",
            "Browser connection",
            bool(connected),
            ", ".join(connected) if connected else "Not set up for any browser.",
        )
    )
    api_on = bool(settings.get("api_enabled", False))
    # Once the setup has been done, a connection that is off was switched off on purpose: report it, do not nag.
    opted_out = not api_on and bool(settings.get("default_setup_done"))
    rows.append(
        Check(
            "api",
            "Local connection on",
            api_on,
            ""
            if api_on
            else ("Turned off in the settings." if opted_out else "The browser extension cannot reach the app."),
            fixable=not opted_out,
        )
    )
    seen = integration.extension_last_seen() if extension_seen == -1.0 else extension_seen
    fresh = seen is not None and now - seen < EXTENSION_FRESH_SECONDS
    rows.append(
        Check(
            "extension",
            "Browser extension installed",
            fresh,
            "Seen recently." if fresh else "Not seen yet. Install it from the extension folder.",
            fixable=False,
        )
    )
    return rows


def summary(rows: list[Check]) -> str:
    bad = [r for r in rows if not r.ok]
    return "All set." if not bad else f"{len(bad)} of {len(rows)} things need attention."


def apply_fixes(settings: dict, install_app_dir, reg=None, host_installer: Callable | None = None) -> dict[str, str]:
    """Do everything we are allowed to do. Returns ``{item: error text}`` for anything that failed."""
    errors: dict[str, str] = {}
    try:
        associations.register(reg)
    except OSError as exc:
        errors["associations"] = str(exc)
    try:
        autostart.set_enabled(True, reg)
        settings["start_with_windows"] = True
    except OSError as exc:
        errors["autostart"] = str(exc)
    settings["api_enabled"] = True
    try:
        (host_installer or integration.install)(install_app_dir)
    except Exception as exc:  # noqa: BLE001 - report, never crash the dialog
        errors["host"] = str(exc)
    # Only a setup that worked counts as done; otherwise the daily "stopped working" check would speak about
    # something that never worked. The person can run the setup again.
    settings["default_setup_done"] = not errors
    return errors


def repair(settings: dict, install_app_dir=None, reg=None, host_installer: Callable | None = None) -> list[str]:
    """Silent fix-up for what is ours and stale. Returns what was repaired. Never re-claims a type the user gave away."""
    done: list[str] = []
    if not settings.get("default_setup_done"):
        return done
    if associations.repair(reg):
        done.append("links")
    if settings.get("start_with_windows") and autostart.is_enabled(reg) and not autostart.is_current(reg):
        try:
            autostart.set_enabled(True, reg)
            done.append("autostart")
        except OSError:
            pass  # silent fix-up: a locked registry must not crash the start
    if install_app_dir is not None and settings.get("api_enabled", False):
        status = integration.host_status(reg)
        if status and not all(status.values()) and any(status.values()):
            try:
                (host_installer or integration.install)(install_app_dir)
                done.append("browser")
            except Exception:  # noqa: BLE001
                suppressed.note()
    return done


def should_nag(settings: dict, rows: list[Check], now: float | None = None) -> bool:
    """At most once a day, and only for things we could fix, after the user has once chosen to make us the default."""
    now = time.time() if now is None else now
    if not settings.get("default_setup_done"):
        return False
    if all(r.ok or not r.fixable for r in rows):
        return False
    try:
        last = float(settings.get("defaults_last_nag", 0) or 0)
    except (TypeError, ValueError):
        last = 0.0
    return now - last >= NAG_INTERVAL_SECONDS
