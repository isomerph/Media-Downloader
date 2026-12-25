"""Run every test file in its own process and print one combined log.

    python tests/run_suite.py [--dev-flags "-X dev"] [name ...]

Why not one `unittest discover`: the suite builds Qt windows, local servers and a torrent engine. In one long-lived
process on Windows and macOS those interact and the interpreter crashes at a random later test (an access violation or
"Fatal Python error: Aborted" in code that has nothing to do with the cause). One process per file keeps every file
independent, the way the tests are run during development, and a crash names the file that caused it.

A file that fails is run once more, for diagnosis only: if it passes the second time the log says "FLAKY", but the
file still counts as FAILED and the run fails. A flaky test is a defect to fix (or to quarantine openly in tests/quarantine.json, see tests/quarantine.py: an owner,
a reason and an expiry date, the file still runs and a failure is still printed), not a pass.

Exit status: 0 when every file passed, 1 otherwise. The log has the usual "Ran N tests" and "skipped=N" lines, so
.github/scripts/check_test_log.py still works on it.
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import quarantine  # noqa: E402

FILE_TIMEOUT = 900  # seconds; the slowest file takes a few minutes


def test_files(names: list[str]) -> list[Path]:
    if names:
        return [TESTS / (n if n.endswith(".py") else n + ".py") for n in names]
    return sorted(p for p in TESTS.glob("test_*.py") if p.name != "test_support.py")


MARKERS = ("QT-MESSAGE: ", "UNHANDLED-EXCEPTION: ")  # printed by tests/_testkit.py, see there


def marker_lines(output: str) -> list[str]:
    """Qt messages and escaped exceptions a test file printed. Any of them fails the file (warning budget: zero)."""
    # unittest -v prints a test's name before its output on one line, so look inside the line, not at its start
    found = []
    for line in output.splitlines():
        for marker in MARKERS:
            if marker in line:
                found.append(line[line.index(marker) :])
                break
    return found


def run_file(path: Path, flags: list[str]) -> tuple[bool, str, float]:
    """(passed, combined output, seconds) for one test file run as its own unittest process."""
    command = [sys.executable, *flags, "-m", "unittest", "discover", "-s", str(TESTS), "-p", path.name, "-v"]
    started = time.monotonic()
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FILE_TIMEOUT
        )
        output = (done.stdout or "") + (done.stderr or "")
        ok = done.returncode == 0 and re.search(r"^Ran \d+ tests? in ", output, re.M) is not None
        noise = marker_lines(output)
        if ok and noise:
            ok = False
            output += (
                "\nWARNING BUDGET EXCEEDED (zero allowed): "
                + path.name
                + " printed:\n  "
                + "\n  ".join(noise[:20])
                + "\n"
            )
        if done.returncode != 0 and not re.search(r"^Ran \d+ tests? in ", output, re.M):
            output += f"\nPROCESS CRASHED: {path.name} exited with status {done.returncode} before finishing.\n"
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout or b""
        output = (
            partial.decode("utf-8", "replace") if isinstance(partial, bytes) else partial
        ) + f"\nTIMED OUT: {path.name} ran longer than {FILE_TIMEOUT} seconds.\n"
        ok = False
    return ok, output, time.monotonic() - started


def main(argv: list[str]) -> int:
    flags = ["-X", "dev"]
    names: list[str] = []
    args = list(argv[1:])
    while args:
        item = args.pop(0)
        if item == "--dev-flags":
            flags = args.pop(0).split()
        else:
            names.append(item)
    failed: list[str] = []
    excused: list[str] = []
    entries = quarantine.load()
    today = dt.date.today()
    total = 0
    started_all = time.monotonic()
    files = test_files(names)
    flaky: list[str] = []
    for path in files:
        ok, output, seconds = run_file(path, flags)
        if not ok:
            print(f"===== {path.name}: FAILED, running it once more to diagnose =====", flush=True)
            print("\n".join(output.splitlines()[-60:]), flush=True)
            retry_ok, retry_output, seconds = run_file(path, flags)
            if retry_ok:
                flaky.append(path.name)  # the first failure still counts; this line only tells you it is intermittent
            else:
                output = retry_output
        ran = re.findall(r"^Ran (\d+) tests? in ", output, re.M)
        total += sum(int(n) for n in ran)
        print(f"===== {path.name}: {'ok' if ok else 'FAILED'} ({seconds:.0f}s) =====", flush=True)
        print(
            output
            if not ok
            else "\n".join(
                line
                for line in output.splitlines()
                if line.startswith(("Ran ", "OK", "skipped")) or "... skipped" in line
            ),
            flush=True,
        )
        if not ok:
            entry = quarantine.active(entries, path.name, today)
            if entry:
                print(
                    f"QUARANTINED FAILURE: {path.name} (owner {entry['owner']}, until {entry['expires']}): {entry['reason']}"
                )
                excused.append(path.name)
            else:
                failed.append(path.name)
    print(f"\nRan {total} tests in {time.monotonic() - started_all:.0f}s over {len(files)} files.")
    print(quarantine.report(entries, today))
    if excused:
        print("QUARANTINED (failed, not counted): " + ", ".join(excused))
    if flaky:
        print("FLAKY (failed once, passed on the second run; counted as FAILED): " + ", ".join(flaky))
    if failed:
        print("FAILED FILES: " + ", ".join(failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
