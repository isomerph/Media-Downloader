"""Helpers for the release workflow (run by .github/workflows/release.yml, tested in tests/test_release_tools.py).

python release_tools.py version                      prints __version__ from src/core/constants.py (used to name the files)
python release_tools.py check-version v0.2.0        fails unless the tag matches __version__ in src/core/constants.py
python release_tools.py notes v0.2.0 [OUTPUT.md]    release notes taken from Changelog.md
python release_tools.py checksums DIR OUTPUT        SHA256SUMS for the files in DIR (zip and tar.gz files)
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_NOTES = 60000  # GitHub allows 125 000 characters in a release body
TAG = re.compile(r"^v(\d+\.\d+\.\d+(?:[-.][0-9A-Za-z.]+)?)$")


def version_of_source(base_py: Path) -> str | None:
    found = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', base_py.read_text(encoding="utf-8"), re.M)
    return found.group(1) if found else None


def check_version(tag: str, base_py: Path) -> str:
    """Return "" when the tag matches the source version, else a message saying what is wrong."""
    match = TAG.match(tag)
    if not match:
        return f"The tag {tag!r} must look like v1.2.3."
    source = version_of_source(base_py)
    if source is None:
        return f"No __version__ found in {base_py}."
    if match.group(1) != source:
        return f"The tag is {tag} but __version__ in the source is {source}. Change one so they match, then tag again."
    return ""


def _section(text: str, heading_start: str) -> str | None:
    """The body under the first '## ' heading that starts with heading_start, up to the next '## ' heading."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().lower().startswith(heading_start.lower()):
            body = []
            for follow in lines[index + 1 :]:
                if follow.startswith("## "):
                    break
                body.append(follow)
            while body and body[-1].strip() in ("", "---"):
                body.pop()
            while body and body[0].strip() in ("", "---"):
                body.pop(0)
            return "\n".join(body)
    return None


def release_notes(tag: str, changelog: str, repo_url: str = "") -> str:
    """The Changelog section for this version, else the 'Unreleased' one; truncated if huge."""
    version = tag[1:] if tag.startswith("v") else tag
    body = _section(changelog, version)
    if not body or "Initial release" in body and len(body) < 400:
        unreleased = _section(changelog, "Unreleased")
        body = unreleased or body or ""
    body = body.strip()
    if len(body) > MAX_NOTES:
        body = body[:MAX_NOTES].rsplit("\n", 1)[0] + "\n\n…truncated. See Changelog.md for the full list."
    footer = f"\n\nFull history: {repo_url}/blob/main/Changelog.md" if repo_url else ""
    return (body or "See Changelog.md.") + footer + "\n"


def checksums(folder: Path) -> str:
    rows = []
    for path in sorted([*folder.glob("*.zip"), *folder.glob("*.tar.gz"), *folder.glob("*.cdx.json")]):
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        rows.append(f"{digest.hexdigest()}  {path.name}")
    return "\n".join(rows) + ("\n" if rows else "")


def main(argv: list) -> int:
    if len(argv) == 2 and argv[1] == "version":
        found = version_of_source(ROOT / "src" / "core" / "constants.py")
        if not found:
            print("::error::No __version__ found in src/core/constants.py.", file=sys.stderr)
            return 1
        print(found)
        return 0
    if len(argv) < 3:
        print(__doc__)
        return 2
    command = argv[1]
    if command == "check-version":
        message = check_version(argv[2], ROOT / "src" / "core" / "constants.py")
        if message:
            print(f"::error::{message}")
            return 1
        print(f"Tag {argv[2]} matches the source version.")
        return 0
    if command == "notes":
        text = release_notes(
            argv[2], (ROOT / "Changelog.md").read_text(encoding="utf-8"), "" if len(argv) < 5 else argv[4]
        )
        if len(argv) > 3:
            Path(argv[3]).write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0
    if command == "checksums":
        text = checksums(Path(argv[2]))
        if not text:
            print("::error::No packages to checksum.")
            return 1
        Path(argv[3]).write_text(text, encoding="utf-8")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
