"""The list of sites yt-dlp supports and hints for unsupported ones (split out of core.utils)."""

import re
from typing import Optional
from urllib.parse import urlparse


# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)







from core.history.error_classify import categorize_error

# Cached after the first successful walk. yt-dlp's extractor package
# takes ~500ms–2s to import cold; the set can't change without restarting
# the app (the update flow's own dialog requires a restart), so a plain
# process-lifetime cache is correct.
_EXTRACTOR_CACHE: Optional[list] = None



# Best-effort hostname extraction from a yt-dlp _VALID_URL pattern.
# Matches sequences shaped like `sub\.domain\.tld` or `sub.domain.tld`
# (each label separated by an escaped or literal dot) and picks the
# longest, on the theory that the primary domain appears longer than
# auxiliary hosts like www. or m. — which is true for the vast
# majority of yt-dlp patterns. Non-matches (patterns with no dotted
# hostname at all) yield "", and callers treat "" as "unknown host,
# skip the host-based diagnostic."
_EXTRACTOR_HOSTNAME_RE = re.compile(
    r"(?:[a-z0-9-]+(?:\\.|\.))+[a-z]{2,}",
    re.IGNORECASE,
)



def _extractor_hostname(url_pattern: str) -> str:
    """Best-effort hostname from a yt-dlp _VALID_URL regex. Returns ""
    for patterns that don't embed a recognizable host (rare — mostly
    extractors keyed off an ID-only pattern)."""
    if not url_pattern:
        return ""
    matches = _EXTRACTOR_HOSTNAME_RE.findall(url_pattern)
    if not matches:
        return ""
    best = max(matches, key=len).replace("\\.", ".").lower()
    # The regex only matches [a-z0-9-] + dots, so there's no path tail
    # to strip. Return the whole match.
    return best



def list_yt_dlp_extractors(*, force_refresh: bool = False) -> list:
    """Sorted list of dicts describing every working yt-dlp extractor.

    Each dict has: name, description, url_pattern (string), hostname
    (best-effort inferred from url_pattern; "" when unknown).

    Cached process-wide after the first call. The first call imports
    yt-dlp's entire extractor package (several hundred modules) and
    takes ~500ms–2s. Callers must therefore run this on a worker
    thread — SupportedSitesDialog wraps it in run_in_background for
    exactly that reason.

    `force_refresh=True` bypasses the cache; intended for tests, not
    for any production code path.

    Stderr from the enumeration is filtered to drop one specific
    yt-dlp diagnostic: ``YoutubeClipIE`` (a legacy lazy-loaded
    extractor) doesn't define ``WORKING`` at the lazy-wrapper level,
    so yt-dlp prints "Falling back to normal extractor since lazy
    extractor YoutubeClipIE does not have attribute WORKING; please
    report this issue on github.com/yt-dlp". That message is a note to
    the yt-dlp maintainers, not something this app can fix, and it
    pollutes test output and the developer console every time the
    Supported Sites dialog opens. Everything else from stderr is
    re-emitted unchanged so real diagnostics aren't lost."""
    global _EXTRACTOR_CACHE
    if _EXTRACTOR_CACHE is not None and not force_refresh:
        return _EXTRACTOR_CACHE
    import sys
    from contextlib import redirect_stderr
    from io import StringIO

    import yt_dlp.extractor  # local: first call is heavy, defer it
    extractors = []
    _stderr_capture = StringIO()
    try:
        with redirect_stderr(_stderr_capture):
            for extractor_class in yt_dlp.extractor.gen_extractor_classes():
                # Skip extractors marked as broken in this yt-dlp version —
                # they'd match a URL but fail extraction, and showing them
                # as "supported" would be misleading.
                #
                # Accessing `.WORKING` on a lazy-loaded extractor triggers
                # yt-dlp's own fallback path (which loads the real class and
                # prints the warning we're filtering). That's exactly what
                # we want here — the real class's WORKING value is more
                # accurate than the lazy wrapper's default — so no change
                # to the check, just to its stderr noise.
                if not getattr(extractor_class, "WORKING", True):
                    continue
                # X1: this whole block must sit inside the for loop so it
                # runs once per extractor. Before the fix the block was
                # dedented out (still inside `with`, but outside `for`),
                # so it ran exactly once on the last extractor - the
                # Supported Sites dialog showed 1 entry instead of ~1,750,
                # and every enqueue/library-helper test that relies on
                # the extractor list matched only "generic".
                name = (
                    getattr(extractor_class, "IE_NAME", "")
                    or getattr(extractor_class, "__name__", "")
                )
                description = getattr(extractor_class, "IE_DESC", "") or ""
                valid_url = getattr(extractor_class, "_VALID_URL", "") or ""
                # _VALID_URL is usually a string but occasionally a tuple of
                # alternative patterns; join them so the dialog can display
                # and copy one blob.
                if isinstance(valid_url, (list, tuple)):
                    valid_url = " | ".join(str(p) for p in valid_url)
                else:
                    valid_url = str(valid_url)
                extractors.append({
                    "name": name,
                    "description": description if isinstance(description, str) else "",
                    "url_pattern": valid_url,
                    "hostname": _extractor_hostname(valid_url),
                })
    finally:
        _captured = _stderr_capture.getvalue()
        if _captured:
            _kept = [
                line for line in _captured.splitlines()
                if "does not have attribute WORKING" not in line
            ]
            if _kept:
                try:
                    sys.stderr.write("\n".join(_kept) + "\n")
                    sys.stderr.flush()
                except Exception:  # noqa: BLE001 - never let stderr re-emission crash the extractor walk
                    pass

    extractors.sort(key=lambda e: e["name"].lower())
    _EXTRACTOR_CACHE = extractors
    return extractors



def extractors_for_host(hostname: str, extractors: Optional[list] = None) -> list:
    """Every extractor whose inferred hostname is `hostname` or a
    subdomain of it. `extractors` may be a pre-fetched list (from a
    cached call to list_yt_dlp_extractors) or None (fetch fresh — the
    first call is heavy, so callers on the GUI thread should pass a
    cached list)."""
    if not hostname:
        return []
    if extractors is None:
        extractors = list_yt_dlp_extractors()
    normalized = hostname.lower().strip(".").rstrip(".")
    if normalized.startswith("www."):
        normalized = normalized[4:]
    matches = []
    for extractor in extractors:
        extractor_host = (extractor.get("hostname") or "").strip(".")
        if not extractor_host:
            continue
        if normalized == extractor_host or normalized.endswith("." + extractor_host):
            matches.append(extractor)
    return matches



# Short user-facing hint per categorize_error category. Only the
# categories a user can meaningfully act on have entries; anything else
# falls through to "" (no hint appended to the card, no banner
# beyond the existing error message).
_SITE_SUPPORT_HINTS = {
    "unsupported": (
        "yt-dlp has no specific extractor for this URL. "
        "Browse the full list under Tools \u2192 Supported Sites to "
        "check whether the site is supported at all."
    ),
    "login": (
        "This link requires a login. Save cookies for the site via "
        "the cookie profile manager, then pick the profile in "
        "Advanced options \u2192 Authentication."
    ),
    "region": (
        "This content is blocked in your region. A VPN or proxy may "
        "help \u2014 configure one in Advanced options \u2192 Network."
    ),
    "unavailable": (
        "The video has been removed or made private. Re-check the "
        "URL, or try a different source."
    ),
}



def site_support_hint(url: str, error_message: str) -> str:
    """One-line user-facing diagnostic for a failed link check, or ""
    when the failure isn't one of the categories users can act on.

    Used by the Download page to augment the raw yt-dlp error text
    with an explanation of *why* the site is failing and *what to do
    about it*. The hostname is only used for the "unsupported" case:
    we mention it so the user can see the exact host they pasted,
    which catches typos and unsupported-regional-variants that look
    right at a glance."""
    category = categorize_error(error_message or "").get("category")
    hint = _SITE_SUPPORT_HINTS.get(category or "", "")
    if not hint:
        return ""
    if category == "unsupported":
        try:
            host = (urlparse(url).hostname or "").lower()
        except (ValueError, AttributeError):
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if host:
            return (
                f"yt-dlp has no specific extractor for {host}. "
                f"Browse the full list under Tools \u2192 Supported "
                f"Sites to check whether the site is supported at all."
            )
    return hint
