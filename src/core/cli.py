"""
Command-line interface for headless batch downloads.

    python src/ui/main.py --cli --url URL [--url URL ...] --folder PATH
                   [--profile NAME | --profile-id ID]
                   [--dry-run] [--quiet] [--timeout SECONDS]

Exit codes: 0 = all succeeded, 1 = at least one failed, 2 = argument error,
3 = the --timeout ran out before every download finished.
`QT_QPA_PLATFORM=offscreen` is set by main.py before QApplication is created
when any of these flags is present.
"""
import argparse
import sys
from pathlib import Path
from typing import Optional, Tuple

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_TIMEOUT = 0, 1, 2, 3


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number")
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more (0 = no timeout)")
    return value


def find_profile(profile_id: str, name: str, custom_profiles: list,
                 builtin_profiles: dict) -> Tuple[Optional[dict], str]:
    """Resolve --profile-id / --profile (the id wins).

    Returns (profile, warning). `warning` is non-empty when a profile was
    asked for but does not exist, so the caller can say so instead of
    silently downloading with default settings."""
    if profile_id:
        if profile_id.startswith("builtin:"):
            profile = builtin_profiles.get(profile_id.split(":", 1)[1])
        else:
            profile = next((p for p in custom_profiles if p.get("id") == profile_id), None)
        if profile is None:
            return None, f"no download profile with id {profile_id!r}; using the saved settings"
        return profile, ""
    if name:
        needle = name.casefold()
        profile = next((p for p in custom_profiles
                        if str(p.get("name", "")).casefold() == needle), None)
        if profile is None:
            profile = next((p for p in builtin_profiles.values()
                            if str(p.get("name", "")).casefold() == needle), None)
        if profile is None:
            return None, f"no download profile named {name!r}; using the saved settings"
        return profile, ""
    return None, ""


def exit_code(failures, timed_out: bool) -> int:
    """3 when the timeout cut the run short, else 1 on any failure, else 0."""
    if timed_out:
        return EXIT_TIMEOUT
    return EXIT_FAILED if failures else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mdu",
        description="Media Downloader Ultra — headless batch download",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python main.py --cli --url https://x.test/v --folder ~/Downloads\n"
            "  python main.py --cli --urls-file urls.txt --profile-id builtin:archive\n"
        ),
    )
    p.add_argument("--cli", action="store_true",
                   help="Run headless (implied by --url / --urls-file)")
    p.add_argument("--url", action="append", default=[],
                   help="URL to download; may be repeated")
    p.add_argument("--urls-file", metavar="PATH", default="",
                   help="Text file with one URL per line; # starts a comment")
    p.add_argument("--folder", metavar="PATH", default="",
                   help="Destination folder (default: from settings)")
    p.add_argument("--profile-id", metavar="ID", default="",
                   help="Download profile id (custom:<hex> or builtin:<name>)")
    p.add_argument("--profile", metavar="NAME", default="",
                   help="Download profile display name (case-insensitive)")
    p.add_argument("--quiet", action="store_true",
                   help="Suppress per-item progress on stderr")
    p.add_argument("--dry-run", action="store_true",
                   help="Print what would be queued; do not download")
    p.add_argument("--timeout", type=_non_negative_int, default=0, metavar="SECONDS",
                   help="Overall timeout in seconds (0 = no timeout); remaining "
                        "downloads are cancelled and the exit code is 3")
    return p


def urls_from_args(args) -> list:
    urls = list(args.url or [])
    if args.urls_file:
        try:
            text = Path(args.urls_file).read_text(
                encoding="utf-8-sig", errors="ignore",
            )
        except OSError as e:
            print(f"mdu: cannot read --urls-file: {e}", file=sys.stderr)
            return []
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls