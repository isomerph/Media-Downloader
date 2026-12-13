"""Fail a CI run when a unittest log shows more skipped tests than expected.

GitHub treats a skipped unittest test as a pass, so a test that quietly stops running would never turn the
build red. Every test is meant to run on the CI machine; the only allowed skips are the ones listed here.

Usage: python check_test_log.py LOG [MAX_SKIPS]
"""

import re
import sys
from pathlib import Path


def main(argv) -> int:
    log = Path(argv[1]).read_text(encoding="utf-8", errors="replace")
    allowed = int(argv[2]) if len(argv) > 2 else 0
    ran = re.findall(r"^Ran (\d+) tests? in ", log, flags=re.M)
    if not ran:
        print("check_test_log: no 'Ran N tests' line found; the suite did not finish.")
        return 1
    skipped = sum(int(n) for n in re.findall(r"skipped=(\d+)", log))
    print(f"check_test_log: {ran[-1]} tests ran, {skipped} skipped (allowed: {allowed}).")
    for line in re.findall(r"^.* \.\.\. skipped .*$", log, flags=re.M):
        print("  " + line)
    return 1 if skipped > allowed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
