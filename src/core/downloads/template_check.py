"""Custom output templates (D15): one place that turns what the user typed into a safe yt-dlp template."""

from __future__ import annotations

import re

MAX_TEMPLATE_LENGTH = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_EXT_AT_END = re.compile(r"%\(ext\)s$")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_custom_template(text: str, default: str) -> str:
    """The template to use for ``text``, or ``default`` when nothing usable is left.

    - control characters (NUL, newlines) are removed
    - ``..`` and both path separators are removed, so the file always lands in the chosen folder
    - a drive prefix such as ``C:name`` (drive-relative on Windows) loses its colon
    - a name that is a Windows device name (CON, NUL, COM1 ...) gets a leading underscore
    - the template is cut to 200 characters and always ends with ``%(ext)s``, so the extension is the real one
      for the downloaded media (a trailing ``.exe`` or ``.bat`` typed by the user cannot become the extension)
    The ``%(field)s`` parts are left alone: yt-dlp fills them in and already replaces path characters in their values."""
    text = _CONTROL.sub("", text or "").strip()
    text = text.replace("..", "").replace("/", "_").replace("\\", "_")
    if len(text) >= 2 and text[1] == ":":
        text = text[0] + "_" + text[2:]
    text = text[:MAX_TEMPLATE_LENGTH].rstrip(". ")
    if not text:
        return default
    if text.split(".")[0].strip().lower() in _RESERVED:  # CON, NUL, COM1...: Windows device names
        text = "_" + text
    if _EXT_AT_END.search(text):
        return text
    # Keep the dot only when the template has no extension placeholder already near the end.
    return (text if text.endswith(".") else text + ".") + "%(ext)s"
