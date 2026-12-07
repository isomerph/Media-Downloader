"""URL helpers for pasted text and the allow/deny rules. No Qt.

Split out of core/utils.py; everything here is still importable from core.utils."""

from collections.abc import Iterable

from core.utils import (
    extract_urls_from_text,
    has_url_pattern,
    normalize_url,
    url_matches_host_rules,
    validate_url,
)


def extract_url_candidates(text: str) -> list[str]:
    """Extract unique valid URLs from a raw text blob. Matches the
    body of main.DownloaderWindow._extract_url_candidates exactly -
    extract, then rescue any line that is itself a valid URL, then
    dedupe on the normalized form."""
    candidates = extract_urls_from_text(text)
    for line in (text or "").splitlines():
        if has_url_pattern(line):
            continue                  # a numbered batch: extract_urls_from_text already expanded it
        raw = line.strip().strip("{}[]()<>\"'")
        valid, checked = validate_url(raw)
        if valid:
            candidates.append(checked)
    unique: list[str] = []
    seen = set()
    for url in candidates:
        key = normalize_url(url)
        if key and key not in seen:
            seen.add(key)
            unique.append(url)
    return unique


def url_allowed(url: str, rules: dict) -> bool:
    """True if `url` passes the allow/block rules. `rules` is the
    dict shape returned by persistence.load_url_rules()."""
    allow = (rules or {}).get("allowlist", [])
    block = (rules or {}).get("blocklist", [])
    return url_matches_host_rules(url, allow, block)


def filter_by_rules(urls: Iterable[str], rules: dict) -> list[str]:
    """Keep only the URLs that pass the rules."""
    return [u for u in urls if url_allowed(u, rules)]


def clean_url_list(text: str, rules: dict) -> dict:
    """Clean a raw URL blob for the Download page's "Clean URL List"
    action. Returns:

        {
            "kept":              list[str]     # normalized, deduped, allowed
            "total_candidates":  int           # before any filtering
            "blocked":           int           # invalid or rule-blocked
            "removed":           int           # total_candidates - len(kept)
        }

    Matches main._clean_url_list's semantics precisely, including the
    distinction between "blocked" (rule/validation failure) and
    "removed" (blocked plus duplicates)."""
    candidates = extract_url_candidates(text)
    unique: list[str] = []
    seen = set()
    blocked = 0
    for url in candidates:
        ok, checked = validate_url(url)
        if not ok or not url_allowed(checked, rules):
            blocked += 1
            continue
        normalized = normalize_url(checked)
        if normalized not in seen:
            seen.add(normalized)
            unique.append(normalized)
    return {
        "kept": unique,
        "total_candidates": len(candidates),
        "blocked": blocked,
        "removed": len(candidates) - len(unique),
    }
