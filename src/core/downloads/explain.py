"""Plain reasons for "why is this slow / why is it not starting?", read from the item's real state (no Qt, no guessing).

Each reason is ``{"code": ..., "text": ...}``. The code is stable (for the API and tests); the text is for people.
Nothing here includes a URL, a path or a title, so the answer is safe to show for a private download too."""

from __future__ import annotations

from core.base import tr
from core.utils import format_size

# A download that has sent no data for this long is called stuck in the answer (the real stall timeout may be longer).
QUIET_SECONDS = 30


def explain_item(item: dict, context: dict | None = None) -> list[dict]:
    """``context`` keys (all optional): queue_paused, queue_gated, active_count, max_concurrent, domain_active,
    max_per_domain, speed_limit (bytes/s), stall_timeout (s), quiet_for (s since the last data)."""
    ctx = context or {}
    status = item.get("status")
    reasons: list[dict] = []

    def add(code: str, text: str) -> None:
        reasons.append({"code": code, "text": text})

    if status == "Queued":
        if ctx.get("queue_paused"):
            add("queue_paused", tr("The whole queue is paused. Resume it to start downloads.", "Explain"))
        if item.get("waiting_for") == "disk space":
            add("low_disk", tr("Waiting for free disk space in the download folder.", "Explain"))
        active, limit = ctx.get("active_count"), ctx.get("max_concurrent")
        if active is not None and limit is not None and active >= limit:
            add(
                "concurrency_limit",
                tr("{active} downloads are running and the limit is {limit}.", "Explain").format(
                    active=active, limit=limit
                ),
            )
        domain_active, per_domain = ctx.get("domain_active"), ctx.get("max_per_domain")
        if domain_active is not None and per_domain is not None and domain_active >= per_domain:
            add(
                "domain_limit",
                tr("{n} downloads from this site are already running (limit {limit}).", "Explain").format(
                    n=domain_active, limit=per_domain
                ),
            )
        if ctx.get("queue_gated"):
            add("queue_gated", tr("This download's queue is paused, closed or full.", "Explain"))
        if not reasons:
            add("next_in_line", tr("It starts as soon as a slot is free.", "Explain"))
    elif status == "Downloading":
        quiet = ctx.get("quiet_for")
        if isinstance(quiet, (int, float)) and quiet >= QUIET_SECONDS:
            text = tr("No data has arrived for {seconds} s.", "Explain").format(seconds=int(quiet))
            stall = ctx.get("stall_timeout")
            if stall:
                text += " " + tr("It is stopped and retried after {seconds} s of silence.", "Explain").format(
                    seconds=int(stall)
                )
            add("no_data", text)
        limit = ctx.get("speed_limit")
        speed = item.get("speed")
        if limit and isinstance(speed, (int, float)) and speed >= 0.85 * limit:
            add(
                "speed_limit",
                tr("The speed limit ({limit}/s) is the bottleneck.", "Explain").format(limit=format_size(int(limit))),
            )
        if item.get("fragment_count") and not item.get("speed"):
            add("fragments", tr("Fetching the stream in pieces; speed shows once data arrives.", "Explain"))
        if not reasons:
            add("normal", tr("Downloading normally.", "Explain"))
    elif status == "Verifying":
        add("verifying", tr("Checking the finished file. This can take a while for large videos.", "Explain"))
    elif status == "Paused":
        add("paused", tr("Paused by you. Resume it to continue.", "Explain"))
    elif status == "Failed":
        title = item.get("error_title") or tr("An error", "Explain")
        attempts = int(item.get("retry_count") or 0)
        add("failed", tr("{title} stopped it after {n} retries.", "Explain").format(title=title, n=attempts))
    return reasons
