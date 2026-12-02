"""Fail when mypy reports more errors than the recorded baseline.

The code base was not type-annotated from the start, so a strict gate would be red on day one. Instead the number of
errors may only go down: fix some, then lower BASELINE here in the same commit.

Usage: python check_mypy_count.py MYPY_OUTPUT_FILE
"""
import re
import sys
from pathlib import Path

BASELINE = 128


def main(argv) -> int:
    text = Path(argv[1]).read_text(encoding="utf-8", errors="replace")
    found = re.search(r"Found (\d+) errors?", text)
    count = int(found.group(1)) if found else (0 if "Success: no issues found" in text else None)
    if count is None:
        print("check_mypy_count: no summary line found; mypy did not finish.")
        return 1
    print(f"check_mypy_count: {count} errors (baseline {BASELINE}).")
    if count > BASELINE:
        print("New type errors were added. Fix them (or, if the check is wrong, discuss before raising the baseline).")
        return 1
    if count < BASELINE:
        print(f"Fewer errors than the baseline: lower BASELINE to {count} in {Path(__file__).name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
