"""Packages: a batch of links that gets a name, its own folder and one group in the queue (no Qt)."""
import re
from pathlib import Path
from typing import Optional

MAX_PACKAGE_NAME = 80
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def clean_package_name(text: Optional[str]) -> str:
    """A name that is safe as a folder name on every system, or "" when nothing usable is left.

    Path separators, reserved characters and control characters become spaces; dots and spaces at the ends are
    dropped (Windows refuses them); device names such as ``CON`` or ``NUL.txt`` get an underscore; very long names are
    cut. A name made only of dots (``..``) can never reach outside the download folder."""
    if not isinstance(text, str):
        return ""
    name = _UNSAFE.sub(" ", text)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return ""
    name = name[:MAX_PACKAGE_NAME].rstrip(" .")
    if name.split(".")[0].strip().lower() in _RESERVED:
        name = "_" + name
    return name


def package_folder(base, name: Optional[str]) -> Path:
    """``base`` with the package's folder added; ``base`` itself when the name is empty."""
    base = Path(base)
    cleaned = clean_package_name(name)
    return base / cleaned if cleaned else base
