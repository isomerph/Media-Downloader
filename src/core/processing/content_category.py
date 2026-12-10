"""Guessing what kind of media a video is (music, podcast, tutorial...) from its metadata (split out of core.utils)."""

import re

# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


# Keyword sets used by detect_content_category() when the extractor
# doesn't report an explicit category. Deliberately small and
# lowercase - a false positive just routes a download to "Other"
# instead of "Music", which is recoverable; a false negative is not.
# The extractor's own `categories`/`category` field is preferred when
# available.
# C1: keyword lists are matched with \b word-boundary regexes, not
# substring `in`. The old substring match scored false positives on:
#
#   "ost"    in "Most popular tips", "Post office hours"
#   "single" in "Single player game"
#   "ep."    in "step." (as part of "step by step")
#
# Substring matching meant a cooking video called "Most popular tips"
# went to the Music folder. Word-boundary matching eliminates the
# inside-a-word cases ("Most", "Post", "step") without needing to
# enumerate every affix.
#
# "single" is additionally dropped entirely: even \bsingle\b matches
# "Single player game", which is not a music signal at all. The loss
# is that a title like "Taylor Swift - new single" no longer
# auto-classifies as music unless another keyword fires; a false
# negative (goes to "Other" folder) is much cheaper than a false
# positive (a game review goes to the Music folder).
#
# Trailing spaces / periods in the old list ("learn ", "ep.",
# " feat. ") were there to prevent substring matches; word
# boundaries handle that more precisely, so those are now bare
# words. "feat." and "ft." both match with \bfeat\b / \bft\b
# (word char followed by non-word period or space is a boundary).
# C5: "ep" and "ft" used to be bare keywords here. Bare word-boundary
# matching made both fire in contexts where the word is a completely
# different thing:
#
#   * "ep"  matches "New EP" (a music release) and "Debut EP", routing
#           them to Podcasts. Podcast episode-number titles use a
#           different shape ("Ep. 42", "Ep 12") - a bare "ep" is far
#           more likely to be a music EP.
#   * "ft"  matches "6 ft tall shelf" (a measurement), routing it to
#           Music. Featuring credits use a period ("ft. Drake") or the
#           spelled-out "feat" - a bare "ft" with no period is far
#           more likely to be a feet measurement.
#
# Both are now matched via the contextual patterns below instead of
# via this tuple. The "feat" keyword here still covers spelled-out
# featuring credits ("feat. Drake", "feat Drake"), and the "episode"
# keyword still covers spelled-out episode titles.
_MUSIC_KEYWORDS = (
    "official audio",
    "official video",
    "music video",
    "lyric video",
    "lyrics video",
    "feat",
    "remix",
    "remastered",
    "album",
    "soundtrack",
    "ost",
)


_PODCAST_KEYWORDS = (
    "episode",
    "podcast",
    "interview",
    "talk show",
    "conversation",
)


_TUTORIAL_KEYWORDS = (
    "how to",
    "tutorial",
    "guide",
    "walkthrough",
    "step by step",
    "masterclass",
    "course",
    "lesson",
    "learn",
    "explainer",
)


# Contextual patterns for words that are too ambiguous to match on
# their own. Each pattern is applied to the RAW (non-lowercased)
# title, because two of them rely on case to disambiguate.
#
#   * `\bft\.[\s(]+[A-Z]` — featuring credit. Requires the period
#     (distinguishes "Artist ft. Drake" from "6 ft tall") AND a
#     following capital letter (the featured artist's name,
#     distinguished from a lowercase measurement adjective such as
#     "tall"). "6 Ft. Tall Shelf" (title-case measurement) is the
#     one residual false positive this pattern still permits; it is
#     far rarer than lowercase "6 ft tall" and the consequence
#     (misfiled into Music/) is minor. "Artist ft. drake" (all
#     lowercase) falls through, but so does any case-stripped
#     measurement, so at least one of the two competing interpretations
#     is always chosen consistently.
#
#   * `\bnew\s+single\b(?!...)` — music-release phrasing. The
#     negative lookahead filters out the game-context false
#     positive ("new single player mode", "new single game") that
#     was the reason C2 dropped bare "single" in the first place.
#
#   * `\(\s*single\s*\)` — parenthesised music tag ("Song (Single)",
#     "Track ( single )"). Parenthesised tags are essentially never
#     used for game genres, so this needs no lookahead.
_CONTEXTUAL_MUSIC_PATTERNS = (
    re.compile(r"\bft\.[\s(]+[A-Z]"),
    re.compile(
        r"\bnew\s+single\b"
        r"(?!\s*-?\s*(?:player|mode|game|track|piece|family|story|"
        r"unit|lane|row|home|room|core|thread|task|page|file|"
        r"source|seat|sign|line))",
        re.IGNORECASE,
    ),
    re.compile(r"\(\s*single\s*\)", re.IGNORECASE),
)


# Podcast episode-number pattern. Requires a digit after the "ep" or
# "ep." so it matches "Ep. 42", "ep 12", "EP 5" but not "New EP",
# "Debut EP", "step. by step" (which wouldn't match anyway).
_CONTEXTUAL_PODCAST_PATTERNS = (re.compile(r"\b[Ee][Pp]\.?\s*\d"),)


def _contextual_match(raw_title: str, patterns: tuple) -> bool:
    """True when any of the compiled regex `patterns` matches
    `raw_title`. Used for the ambiguous keywords handled above,
    where matching the *shape* the word appears in is what
    distinguishes the correct category from a false positive."""
    for pattern in patterns:
        if pattern.search(raw_title):
            return True
    return False


def detect_content_category(info: dict | None) -> str:
    """Return one of CONTENT_CATEGORIES ("music", "podcast",
    "tutorial", "other") for a yt-dlp info dict.

    Preference order:

      1. The extractor's own `categories` / `category` field - the
         most reliable signal because the site itself declared it.
      2. Title-based keyword match for music and tutorials. These
         keywords are strong: "Official music video" almost never
         appears in a podcast.
      3. Duration heuristic for podcasts: a >=30-minute video without
         music/tutorial keywords and with "episode" / "podcast" in the
         title is a podcast. A >=30-minute video with no other signal
         is more likely a podcast than anything else - the alternative
         is "other", which is what a first-time user would prefer to
         see when they've watched a 45-minute interview.
      4. "other" as the catch-all.

    Never raises. Returns "other" for None or empty input.
    """
    if not info:
        return "other"
    # Extractor-reported category wins outright.
    raw_category = info.get("categories") or info.get("category") or ""
    if isinstance(raw_category, list):
        category_text = " ".join(str(c) for c in raw_category).lower()
    else:
        category_text = str(raw_category).lower()

    if category_text:
        if "music" in category_text:
            return "music"
        if "podcast" in category_text:
            return "podcast"
        if "education" in category_text or "tutorial" in category_text:
            return "tutorial"

    # Contextual patterns need the original case to distinguish, e.g.,
    # "ft. Drake" (featuring credit) from "ft. tall" (measurement), so
    # keep both the raw title and a lowercased version.
    raw_title = str(info.get("title") or "")
    title = raw_title.lower()
    if title:
        if _keyword_match(title, _MUSIC_KEYWORDS) or _contextual_match(raw_title, _CONTEXTUAL_MUSIC_PATTERNS):
            return "music"
        if _keyword_match(title, _TUTORIAL_KEYWORDS):
            return "tutorial"
        if _keyword_match(title, _PODCAST_KEYWORDS) or _contextual_match(raw_title, _CONTEXTUAL_PODCAST_PATTERNS):
            return "podcast"

    # C2: a bare long duration is NOT a podcast signal. A 2-hour
    # movie, documentary, or livestream used to fall into this branch
    # and land under Podcasts/. Only classify as podcast when there's
    # an additional hint beyond duration - a podcast-related word in
    # the title (already checked above), the uploader, the channel,
    # or the beginning of the description. Otherwise the file goes
    # to Other/ where the user can move it (or rename their Other
    # folder in Settings → Downloads) without an unexpected trip
    # through the Podcasts/ folder first.
    try:
        duration = float(info.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration >= 1800:  # 30 minutes
        # Cheap concatenation of the three fields a podcast would
        # plausibly name itself in. Description is capped so a huge
        # metadata blob doesn't dominate the match cost.
        combined = " ".join(
            [
                str(info.get("uploader") or ""),
                str(info.get("channel") or ""),
                str(info.get("description") or "")[:200],
            ]
        ).lower()
        if combined and _keyword_match(
            combined,
            ("podcast", "episode", "radio show", "talk show"),
        ):
            return "podcast"

    return "other"


def _keyword_match(text: str, keywords: tuple) -> bool:
    """Case-insensitive word-boundary match for any keyword.

    Callers pass already-lowercased text. Each keyword is compiled as
    \\b<keyword>\\b, so "ost" matches "The OST" but not "Most" or
    "Post". Multi-word phrases work: "how to" matches "How to bake"
    but not "show total".
    """
    for kw in keywords:
        if re.search(r"\b" + re.escape(kw) + r"\b", text):
            return True
    return False
