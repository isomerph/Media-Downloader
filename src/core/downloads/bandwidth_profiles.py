"""Ready-made queue presets: how many downloads at once and how fast. Picking one only sets the two ordinary
controls (parallel downloads, speed limit), so nothing new has to be remembered; the user can change either afterwards."""

from __future__ import annotations

from core.constants import SPEED_LIMIT_OPTIONS

# (name, parallel downloads, speed limit text from SPEED_LIMIT_OPTIONS)
PROFILES: tuple[tuple[str, int, str], ...] = (
    ("Full speed", 4, "Unlimited"),
    ("Balanced", 2, "5 MB/s"),
    ("Quiet (leave room for other things)", 1, "1 MB/s"),
    ("Metered connection", 1, "500 KB/s"),
)


def profile_values(name: str) -> tuple[int, str] | None:
    """(parallel downloads, speed limit) for a preset name, or None for an unknown name."""
    for profile_name, parallel, limit in PROFILES:
        if profile_name == name:
            return parallel, limit
    return None


def validate_table() -> list[str]:
    """Problems with the table itself (used by a test): a limit that is not a known option, or a bad count."""
    problems = []
    for name, parallel, limit in PROFILES:
        if limit not in SPEED_LIMIT_OPTIONS:
            problems.append(f"{name}: unknown speed limit {limit!r}")
        if parallel < 1:
            problems.append(f"{name}: parallel must be at least 1")
    return problems
