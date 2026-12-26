"""Sorting an error message into a category with advice and retry hints (split out of core.utils)."""

import re

from core.base import (
    ERROR_CATEGORIES,
    RETRY_CATEGORY_KEYS,
)

# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


# Matched against the whole error message before categorization, so a
# user's own filename or a URL embedded in the error can't supply the
# trigger word that decides the category. Before M1, "Error opening


# Matched against the whole error message before categorization, so a
# user's own filename or a URL embedded in the error can't supply the
# trigger word that decides the category. Before M1, "Error opening
# input file /home/user/My Network Video.mp4" was classified as a
# network error because of the word "Network" in the filename, and
# "blocked.example.com/some/url" would have matched region's bare
# "blocked" pattern. Runs on the un-lowercased text so path letters
# still match; the caller lowercases afterwards.
_CLASSIFY_STRIP_RE = re.compile(
    r"[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s\"']+"  # any URL scheme
    r"|[A-Za-z]:[\\/][^\s\"']*"  # Windows drive path
    r"|\\\\[^\s\"']+"  # UNC \\server\share\...
    r"|/(?:[^\s/\"':]+/)+[^\s/\"':]*"  # POSIX multi-segment path
)


def _sanitize_for_classification(text: str) -> str:
    return _CLASSIFY_STRIP_RE.sub(" <path> ", text or "")


# Ordered classification rules for categorize_error(): (category_key,
# retryable, patterns).
#
# Kept here rather than in constants.ERROR_CATEGORIES because getting
# the *matching* wrong is a behavioural bug - wrong advice shown to the
# user, wrong auto-retry decisions for the queue - not a translation or
# presentation concern. constants still supplies the user-facing title/
# icon/suggestion text for each category, so strings stay in one place;
# see the fallback lookup at the top of categorize_error for how the
# two are combined.
#
# Order matters (first match wins), and every pattern below is anchored
# to at least one diagnostic word - a bare "network", "removed" or
# "blocked" would swallow half the other categories, which is exactly
# what M1 was. The tests in test_utils.py (test_categorize_error_*) are
# table-driven against this table's expectations and exist to keep that
# from regressing.
_CATEGORY_RULES: tuple[tuple[str, bool, tuple[str, ...]], ...] = (
    # -- Disk: fail-fast, non-retryable. Only match write-side failures;
    # "permission denied" alone is too broad (it's also how some network
    # fetches fail, and it appears in file paths the sanitizer misses).
    (
        "disk",
        False,
        (
            "no space left on device",
            "disk full",
            "not enough space",
            "read-only file system",
        ),
    ),
    # -- Proxy: the proxy itself refused or could not be reached. Before "login" and "network" so a proxy that is down is not
    # blamed on the site. Retried with the next proxy when several are configured.
    (
        "proxy",
        True,
        (
            "unable to connect to proxy",
            "cannot connect to proxy",
            "proxyerror",
            "proxy error",
            "tunnel connection failed",
            "proxy authentication required",
            "proxy server",
            "socks5 proxy",
            "sockserror",
            "proxyconnectionerror",
        ),
    ),
    # -- Age-restricted: content that exists but is gated behind an
    # age-check. Must come BEFORE "login" because YouTube's message
    # ("Sign in to confirm your age") contains "sign in to confirm",
    # which the login rule would otherwise swallow and misclassify.
    (
        "age_restricted",
        False,
        (
            "age-restricted",
            "age restricted",
            "age-gated",
            "age gated",
            "inappropriate for some users",
            "confirm your age",
            "you must be 18",
            "18 or older",
        ),
    ),
    # -- DRM: the file exists but the site won't let yt-dlp download
    # it without a decryption path it doesn't have. Non-retryable -
    # retrying won't produce a licence. Distinct from "login" because
    # the fix is different (find a non-DRM source), not "provide
    # cookies".
    (
        "drm",
        False,
        (
            "protected by drm",
            "drm-protected",
            "drm protected",
            "widevine",
            "playready",
            "encrypted media",
            "digital rights management",
        ),
    ),
    # -- Expired URL: signed URLs whose token has timed out. Non-
    # retryable with the same URL; the user must re-check the link to
    # get a fresh token. Patterns are specific enough not to catch
    # "certificate has expired" (network) or "subscription has
    # expired" (login).
    (
        "expired_url",
        False,
        (
            "url has expired",
            "link has expired",
            "video has expired",
            "session has expired",
            "token has expired",
            "signature has expired",
        ),
    ),
    # -- Login: 401-style content-auth failures. Distinct from region -
    # "sign in to confirm you're not a bot" and "this video is private"
    # both mean "authenticate", not "you're in the wrong country".
    (
        "login",
        False,
        (
            "login required",
            "sign in to confirm",
            "sign in to view",
            "authentication required",
            "private video",
            "members-only",
            "members only",
            "this video is private",
            "you need to log in",
            "cookies are required",
        ),
    ),
    # -- Region: geo-restrictions. Placed before "unavailable" because
    # the messages almost always contain "not available in your country",
    # which unavailable's older bare "not available" pattern used to
    # swallow.
    (
        "region",
        False,
        (
            "not available in your country",
            "not available in your region",
            "not available in your location",
            "blocked in your country",
            "blocked in your region",
            "geo-restricted",
            "geo restricted",
            "geoblocked",
            "geo-blocked",
            "available in your country",
            "blocked it in your country",
            "not available in your area",
        ),
    ),
    # -- Unavailable: content gone, copyright, or 404-as-content. Every
    # pattern requires more than a bare word, so a filename like
    # "removed-video.mp4" no longer matches and a copyright block is no
    # longer misclassified as region.
    (
        "unavailable",
        False,
        (
            "video unavailable",
            "has been removed",
            "video was removed",
            "video is no longer available",
            "this video is not available",
            "this video has been deleted",
            "video does not exist",
            "no longer available",
            "blocked on copyright grounds",
            "copyright grounds",
            "removed for violating",
            "removed by the uploader",
            "account associated with this video has been terminated",
        ),
    ),
    # -- Unsupported: shapes yt-dlp has no extractor for at all. NOT the
    # same as "user picked an unavailable format" - that's the "format"
    # rule below, which is user-actionable by picking a different
    # resolution.
    (
        "unsupported",
        False,
        (
            "unsupported url",
            "unsupported site",
            "no suitable extractor",
            "is not a valid url",
            "not supported",
        ),
    ),
    # -- Format: the chosen format/quality isn't offered by the source.
    # Its own category because the fix is "pick a different format",
    # and retrying with an identical selector will fail identically.
    # Non-retryable for that reason. Uses _EXTRA_CATEGORY_META below,
    # not constants.ERROR_CATEGORIES.
    (
        "format",
        False,
        (
            "requested format is not available",
            "requested format not available",
            "no video formats found matching",
            "no formats found matching",
            "format not available",
        ),
    ),
    # -- Postprocessing pipeline: before ffmpeg so its own messages
    # aren't swallowed by the more generic ffmpeg patterns. Transient
    # (a retry re-runs the postprocessor from the downloaded file).
    (
        "postprocessing",
        True,
        (
            "postprocessing:",
            "postprocessing failed",
            "post-processor",
            "postprocessor",
        ),
    ),
    # -- FFmpeg / postprocessor binary failures. The "error opening
    # input file" family are ffmpeg's own strings when its arg parser
    # rejects the downloaded file - non-retryable, because the same
    # input will fail the same way. This rule must come before the
    # network rule so "/home/user/My Network Video.mp4" (whose filename
    # contains "network") is classified by the error string, not by the
    # file's name.
    (
        "ffmpeg",
        False,
        (
            "ffmpeg not found",
            "ffprobe not found",
            "error opening input file",
            "error opening input files",
            "invalid data found when processing input",
            "moov atom not found",
            "could not find codec parameters",
            "conversion failed",
            "remux failed",
            "merge failed",
        ),
    ),
    # -- Fragment / DASH / HLS chunk failures: transient by nature.
    #
    # These are regexes (see the docstring on the matcher loop inside
    # categorize_error). Real yt-dlp messages embed the fragment index:
    #
    #   "fragment 12 not found, unable to continue"      (dash.py)
    #   "Unable to download fragment 5: HTTP Error 503"  (fragment.py)
    #   "Fragment 12 failed to download"
    #
    # so the previous literal patterns ("fragment not found",
    # "fragment download failed") only ever matched a message that
    # yt-dlp doesn't actually produce. Every real fragment failure
    # fell through to "unknown" (retryable=False), which is why the
    # queue never auto-retried them despite the rule being flagged
    # retryable=True right here.
    #
    # The two regexes below cover the variants with and without an
    # embedded number; the middle two stay as literal fallbacks for
    # messages that happen to use those exact word orders.
    (
        "fragment",
        True,
        (
            r"fragment(?:\s+\d+)?\s+(?:not found|failed)",
            r"(?:unable|failed) to download fragment",
            "fragment download failed",
            "dash fragment",
            "hls fragment",
            "segment not found",
        ),
    ),
    # -- Stalled: our own synthetic error text from
    # queue_manager._check_for_stalls. Matched only against the exact
    # phrasing we emit, so a yt-dlp error that happens to contain the
    # word "stall" doesn't get misclassified. Placed BEFORE the
    # generic "timeout" and "network" rules because a stall is a
    # distinct retry decision from either of those.
    ("stalled", True, ("download stalled for more than",)),
    # -- Timeout: transient.
    (
        "timeout",
        True,
        (
            "timed out",
            "timeout",
            "time-out",
        ),
    ),
    # -- Rate limit: 429 is technically an HTTP error but deserves its
    # own category so the suggestion ("wait before retrying") differs
    # from the generic "retrying may succeed". Placed before the "http"
    # rules so it wins.
    (
        "rate_limit",
        True,
        (
            "http error 429",
            "http status 429",
            "too many requests",
            "rate limit",
            "rate-limit",
            "rate limited",
            "rate-limited",
        ),
    ),
    # -- HTTP, split by status class. 4xx client errors (except 408 and
    # 429) are permanent: retrying an identical request with an
    # identical session will produce the same 401/403/404, so the queue
    # no longer burns retry attempts (and network bandwidth) on them.
    # The old single http rule flagged every one as retryable and, for
    # 403 in particular, was silently duplicating an entry that also
    # lived in extraction's pattern list.
    (
        "http",
        False,
        (
            "http error 400",
            "http error 401",
            "http error 403",
            "http error 404",
            "http error 405",
            "http error 410",
            "http error 451",
            "http status 400",
            "http status 401",
            "http status 403",
            "http status 404",
            "http status 410",
        ),
    ),
    (
        "http",
        True,
        (
            "http error 408",
            "http error 429",
            "http error 500",
            "http error 502",
            "http error 503",
            "http error 504",
            "http error 521",
            "http error 522",
            "http error 523",
            "http error 524",
            "http status 408",
            "http status 429",
            "http status 500",
            "http status 502",
            "http status 503",
            "http status 504",
            "too many requests",
        ),
    ),
    # -- Network: transport-level failures. Every pattern requires a
    # diagnostic word next to "network"/"connection" so a filename like
    # "My Network Video.mp4" or a URL like "/region/..." can't land
    # here by accident (the sanitizer also removes those, but being
    # conservative here is cheap). This is where DNS failures now live:
    # "Temporary failure in name resolution" used to fall all the way
    # through to Unknown because the old patterns only knew the literal
    # word "dns", and Unknown is non-retryable.
    # -- The host name does not exist: usually a mistyped link ("nvngx.nvng"), not a network fault. Before "network"
    # so these messages are no longer filed under it. Still retryable: with no connection at all the same message
    # appears, and the queue should keep trying then.
    (
        "host_not_found",
        True,
        (
            "failed to resolve",
            "name or service not known",
            "nodename nor servname provided",
            "temporary failure in name resolution",
            "no address associated with hostname",
            "getaddrinfo failed",
            "errno 11001",
        ),
    ),
    (
        "network",
        True,
        (
            "network is unreachable",
            "network error",
            "network failure",
            "network connection",
            "connection reset",
            "connection refused",
            "connection aborted",
            "connection error",
            "broken pipe",
            "name or service not known",
            "temporary failure in name resolution",
            "nodename nor servname provided",
            "getaddrinfo",
            "name resolution",
            "ssl certificate",
            "certificate verify failed",
            "sslerror",
            "tlsv1 alert",
            "certificate has expired",
        ),
    ),
    # -- Extraction: generic yt-dlp extractor fallbacks. Retryable
    # because most extraction failures here really are transient (page
    # changed, signature rotated, ad-hoc API hiccup). The old version
    # mixed "format", "403" and "429" into this list, which is how a
    # failed format selection and a 403 got here instead of the more
    # specific rules above.
    (
        "extraction",
        True,
        (
            "unable to extract",
            "failed to extract",
            "unable to parse",
            "failed to parse",
            "unable to download webpage",
            "unable to download video data",
            "manifest",
            "could not find player config",
        ),
    ),
)


# Metadata for categories that exist only in this file (not in
# constants.ERROR_CATEGORIES). Kept minimal and specific to the one
# extra category the M1 fix introduces.
_EXTRA_CATEGORY_META = {
    "proxy": {
        "icon": "\U0001f6e1",
        "title": "Proxy Problem",
        "suggestion": (
            "The proxy refused the connection or could not be reached. Check its address, user name and password "
            "with Test proxy. With several proxies listed, the next download uses another one."
        ),
    },
    "format": {
        "icon": "\U0001f6a7",
        "title": "Format Not Available",
        "suggestion": (
            "The chosen format or resolution isn't offered by this source. "
            "Try a different resolution or format in the tab's dropdown, or "
            "switch on Advanced formats to see what's actually available."
        ),
    },
}


_UNKNOWN_ERROR_META = {
    "icon": "\u2753",
    "title": "Unknown Error",
    "suggestion": "An unexpected error occurred. Check the log for details.",
}


def categorize_error(error_message: str) -> dict:
    """Map a yt-dlp/FFmpeg error message to a user-facing category.

    Classification is driven by _CATEGORY_RULES (ordered, first match
    wins) rather than constants.ERROR_CATEGORIES' pattern list: getting
    the matching wrong is a behavioural bug - wrong advice shown to the
    user, wrong auto-retry decision for the queue - not a presentation
    concern, so the patterns belong next to the matcher. The category's
    title/icon/suggestion text still comes from the constants table so
    user-facing strings live in one place.

    The message is URL- and path-stripped before matching (see
    _sanitize_for_classification) because a user's own filename or a
    URL embedded in the error can otherwise supply the trigger word
    that decides the category - "My Network Video.mp4" was the original
    report's example, and any domain containing "blocked" or "region"
    was a latent version of the same bug."""
    text = _sanitize_for_classification(error_message or "").lower()

    for category, retryable, patterns in _CATEGORY_RULES:
        for pattern in patterns:
            # Patterns are regular expressions, not literal substrings.
            # The fragment rule below is the reason: real yt-dlp
            # messages embed the fragment index ("fragment 12 not
            # found, unable to continue", "unable to download fragment
            # 5", "Fragment 12 failed to download"), so a literal
            # "fragment not found" pattern never matched the common
            # case and those errors fell through to "unknown", which is
            # non-retryable - the queue silently stopped auto-retrying
            # the one class of transient failure it exists to retry.
            #
            # Every other pattern in the table is unaffected: none of
            # them contain regex metacharacters, so re.search(pattern,
            # text) behaves identically to pattern in text for them.
            # If a future rule needs a literal "." or "(" it must
            # re.escape() it - the tests in test_utils.py's
            # CategorizeErrorTests are what catch that class of typo.
            if re.search(pattern, text):
                # A rule whose category has no metadata is a bug in this
                # table, but categorize_error runs while handling an
                # already-failed download - degrade to the unknown-error
                # display rather than raising a second failure on the
                # failure path.
                meta = ERROR_CATEGORIES.get(category) or _EXTRA_CATEGORY_META.get(category) or _UNKNOWN_ERROR_META
                return {
                    "icon": meta["icon"],
                    "title": meta["title"],
                    "suggestion": meta["suggestion"],
                    "category": category,
                    "retryable": retryable,
                }
    return {**_UNKNOWN_ERROR_META, "category": "unknown", "retryable": False}


def error_code_table() -> list[dict]:
    """Every category code the app uses, with what it means for retrying: the documented, tested list
    (``docs/ERROR_CODES.md`` is made from it by ``tools/make_error_codes.py``).

    Each row: ``code``, ``title``, ``retry`` ("yes", "no" or "by status": the HTTP rule retries only server-side
    status codes), ``setting`` (the Settings switch that allows the retry, or ""), ``source`` ("message" when
    ``categorize_error`` picks it from the error text, "app" when the app sets it directly) and ``icon``."""
    from_rules: dict[str, set[bool]] = {}
    for category, retryable, _patterns in _CATEGORY_RULES:
        from_rules.setdefault(category, set()).add(retryable)
    codes = list(dict.fromkeys([*from_rules, *ERROR_CATEGORIES, *_EXTRA_CATEGORY_META]))
    rows = []
    for code in sorted(codes):
        meta = ERROR_CATEGORIES.get(code) or _EXTRA_CATEGORY_META.get(code) or _UNKNOWN_ERROR_META
        flags = from_rules.get(code)
        retry = "no" if not flags or flags == {False} else ("yes" if flags == {True} else "by status")
        rows.append(
            {
                "code": code,
                "title": meta["title"],
                "icon": meta["icon"],
                "retry": retry,
                "setting": RETRY_CATEGORY_KEYS.get(code, ""),
                "source": "message" if code in from_rules else "app",
            }
        )
    rows.append(
        {
            "code": "unknown",
            "title": _UNKNOWN_ERROR_META["title"],
            "icon": _UNKNOWN_ERROR_META["icon"],
            "retry": "no",
            "setting": "",
            "source": "fallback",
        }
    )
    return rows


_IPV4_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


_IPV6_BRACKETED_INNER_RE = re.compile(r"^[0-9a-fA-F:]+$")
