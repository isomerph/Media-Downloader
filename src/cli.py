"""
Command-line interface for headless batch downloads.

    python main.py --cli --url URL [--url URL ...] --folder PATH
                   [--profile NAME | --profile-id ID]
                   [--dry-run] [--quiet] [--timeout SECONDS]

Exit codes: 0 = all succeeded, 1 = at least one failed, 2 = argument error.
`QT_QPA_PLATFORM=offscreen` is set by main.py before QApplication is created
when any of these flags is present.
"""
import argparse
import sys
from pathlib import Path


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
    p.add_argument("--timeout", type=int, default=0, metavar="SECONDS",
                   help="Overall timeout (0 = no timeout)")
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