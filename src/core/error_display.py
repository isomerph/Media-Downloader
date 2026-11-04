"""
Translations for the error categories utils.categorize_error() returns.

utils.py is Qt-free, so categorize_error() returns each category's
title/suggestion as plain English, keyed by a stable category id
(constants.ERROR_CATEGORIES' keys). Anything that shows that data to
the user translates it here, keyed off the id rather than the English
text, so a later wording tweak in constants.py can't desync from it.

Built fresh on every call so it reflects whatever language is active
right now, not whichever was active when this module was first imported.
"""

from core.i18n import tr


def translated_error_text(error_info: dict) -> tuple:
    """(title, suggestion) for an error_info dict from categorize_error().
    Falls back to error_info's own English text for "unknown" or any
    category id not listed below."""
    translations = {
        "unsupported": (
            tr("Unsupported URL", "ErrorCategories"),
            tr("This site or URL format is not supported by yt-dlp.", "ErrorCategories"),
        ),
        "network": (
            tr("Network Error", "ErrorCategories"),
            tr("Check your internet connection and try again.", "ErrorCategories"),
        ),
        "login": (
            tr("Login Required", "ErrorCategories"),
            tr("This content requires authentication. Try providing cookies.", "ErrorCategories"),
        ),
        "unavailable": (
            tr("Video Unavailable", "ErrorCategories"),
            tr("This video has been removed or is no longer available.", "ErrorCategories"),
        ),
        "region": (
            tr("Region Restricted", "ErrorCategories"),
            tr("This content is not available in your region. A VPN may help.", "ErrorCategories"),
        ),
        "ffmpeg": (
            tr("FFmpeg Error", "ErrorCategories"),
            tr("FFmpeg is missing or failed. Check the Dependencies dialog.", "ErrorCategories"),
        ),
        "extraction": (
            tr("Extraction Error", "ErrorCategories"),
            tr("Failed to extract video info. The site may have changed.", "ErrorCategories"),
        ),
        "disk": (
            tr("Disk Error", "ErrorCategories"),
            tr("Check disk space and permissions for the download folder.", "ErrorCategories"),
        ),

        "verification": (
            tr("Verification Failed", "ErrorCategories"),
            tr(
                "The downloaded file failed the post-download decode check. "
                "The source may be corrupt, or the download may have been "
                "truncated.", "ErrorCategories",
            ),
        ),

        # Item 8: stalled-download category.
        "stalled": (
            tr("Download Stalled", "ErrorCategories"),
            tr(
                "The download stopped making progress for too long. "
                "Retrying usually resolves a stalled connection - "
                "partial data is kept so the retry resumes where it "
                "left off.", "ErrorCategories",
            ),
        ),

        "unknown": (
            tr("Unknown Error", "ErrorCategories"),
            tr("An unexpected error occurred. Check the log for details.", "ErrorCategories"),
        ),
    }
    translated = translations.get(error_info.get("category", ""))
    if translated:
        return translated
    # BUG-51: categories without a translation entry (timeout, rate_limit,
    # http, fragment, drm, age_restricted, expired_url, postprocessing)
    # used to come back as an empty title, giving "Failed: " in History.
    title = error_info.get("title") or ""
    suggestion = error_info.get("suggestion") or ""
    if not title:
        from core.constants import ERROR_CATEGORIES
        entry = ERROR_CATEGORIES.get(error_info.get("category", ""), {})
        title = entry.get("title", "")
        suggestion = suggestion or entry.get("suggestion", "")
    return title, suggestion


def translated_error_title(category: str, fallback_title: str = "") -> str:
    """Just the title, for call sites (history_widget.py) that only
    stored the category id, not the full error_info dict."""
    title, _ = translated_error_text({"category": category, "title": fallback_title, "suggestion": ""})
    return title