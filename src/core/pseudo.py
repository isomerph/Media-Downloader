"""Pseudo-language for finding layout problems before any real translation exists.

With ``MDU_PSEUDO_LOCALE=1`` every string that goes through ``tr()`` is wrapped in brackets and made about 40% longer
(real translations are often that much longer). Text that is clipped, overlapped or glued together from pieces then
shows up immediately. Placeholders such as ``{count}`` are kept intact so formatting still works."""

from __future__ import annotations

import os
import re

_PLACEHOLDER = re.compile(r"(\{[^{}]*\}|%[sd]|&)")


def pseudo(text: str) -> str:
    if not text:
        return text
    parts = _PLACEHOLDER.split(text)
    visible = sum(len(p) for i, p in enumerate(parts) if i % 2 == 0)
    pad = "~" * max(1, round(visible * 0.4))
    return "[" + "".join(parts) + pad + "]"


def enabled() -> bool:
    return os.environ.get("MDU_PSEUDO_LOCALE", "").strip().lower() in ("1", "true", "yes", "on")


def install() -> bool:
    """Route tr() through the pseudo-language when the environment asks for it."""
    if not enabled():
        return False
    from core.base import set_translator

    set_translator(lambda text, _context: pseudo(text))
    return True
