"""Inventory of the programs bundled into a release (FFmpeg, FFprobe, aria2c, Deno).

  python tools/binary_inventory.py write bin packaging/binaries.json   record tool, version, SHA-256, size
  python tools/binary_inventory.py check bin packaging/binaries.json   fail if a bundled file differs from the record,
                                                                      or an entry lacks its source or licence

The record also names where each tool comes from and its licence, which a person fills in once per tool in
`packaging/binaries.sources.json`. A release should not ship a program nobody has recorded."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

TOOLS = ("ffmpeg", "ffprobe", "aria2c", "deno")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find(folder: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for name in TOOLS:
        for extension in ("", ".exe"):
            candidate = folder / (name + extension)
            if candidate.is_file():
                found[name] = candidate
    return found


def version_of(path: Path) -> str:
    flag = "-version" if path.stem in ("ffmpeg", "ffprobe") else "--version"
    try:
        out = subprocess.run([str(path), flag], capture_output=True, text=True, timeout=20, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return (out.strip().splitlines() or ["unknown"])[0][:120]


def build(folder: Path, sources: dict[str, dict[str, str]], probe=version_of) -> dict[str, dict[str, object]]:
    record: dict[str, dict[str, object]] = {}
    for name, path in find(folder).items():
        info = sources.get(name, {})
        record[name] = {
            "file": path.name,
            "version": probe(path),
            "sha256": sha256(path),
            "size": path.stat().st_size,
            "source": info.get("source", ""),
            "licence": info.get("licence", ""),
        }
    return record


def problems(folder: Path, record: dict[str, dict[str, object]]) -> list[str]:
    out: list[str] = []
    present = find(folder)
    for name in present:
        if name not in record:
            out.append(f"{name}: bundled but not recorded")
    for name, entry in record.items():
        if name not in present:
            out.append(f"{name}: recorded but not bundled")
            continue
        if sha256(present[name]) != entry.get("sha256"):
            out.append(f"{name}: file differs from the record (SHA-256)")
        for field in ("source", "licence"):
            if not entry.get(field):
                out.append(f"{name}: no {field} recorded")
    return out


def _sources(record_path: Path) -> dict[str, dict[str, str]]:
    path = record_path.with_name("binaries.sources.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] not in ("write", "check"):
        print(__doc__)
        return 2
    folder, record_path = Path(argv[2]), Path(argv[3])
    if argv[1] == "write":
        record_path.write_text(
            json.dumps(build(folder, _sources(record_path)), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"wrote {record_path}")
        return 0
    found = problems(folder, json.loads(record_path.read_text(encoding="utf-8")))
    for line in found:
        print("PROBLEM", line)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
