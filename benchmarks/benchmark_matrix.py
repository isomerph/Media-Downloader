"""Repeatable download benchmark matrix (roadmap Q05).

    python benchmarks/benchmark_matrix.py                       # every scenario, 3 trials, every tool found
    python benchmarks/benchmark_matrix.py --scenarios drops --trials 5 --size 64
    python benchmarks/benchmark_matrix.py --tools mdu-16 curl aria2c

What it does
- Starts a local HTTP server in its OWN process (a server in the same process would fight the client for the GIL) that
  can throttle each connection, drop connections, answer 429, add latency or slow the first part of the file.
- Downloads the same file with each tool that is installed (this app, curl, aria2c), in a random order each round,
  into a fresh folder, and checks the SHA-256 of every result. A wrong or missing file counts as a failure, not a speed.
- Prints a Markdown table with the median, the spread (min to max) and the failures, plus the machine it ran on, and
  writes it to ``benchmarks/last_matrix.md``.

Read the numbers correctly
- Everything runs on 127.0.0.1. A localhost number says how well a tool uses a server that behaves a certain way. It is
  NOT the speed to expect on the internet; on a real link with a server that already gives one connection your full
  speed, extra connections gain nothing.
- "mdu-default" uses the app's default politeness cap (8 connections per server). "mdu-16" raises it to 16 for the test.
- aria2c is started with ``-x16 -s16 -k1M`` ("aria2c-16") and curl uses one connection. Neither is tuned further.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import random
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
SEED = 20261222

# name -> (description, server options). rate is MiB/s per connection (0 = unthrottled).
SCENARIOS: dict[str, tuple[str, dict]] = {
    "clean": ("Unthrottled localhost (a measure of overhead, not of the internet)", {"rate": 0}),
    "throttle": ("Every connection limited to 4 MiB/s", {"rate": 4}),
    "drops": ("3 MiB/s per connection, 2% of 64 KiB blocks end the connection", {"rate": 3, "drop": 0.02}),
    "limit429": ("4 MiB/s per connection; more than 4 at once get 429 + Retry-After", {"rate": 4, "max_conn": 4}),
    "latency": ("4 MiB/s per connection plus 150 ms before every response", {"rate": 4, "latency": 0.15}),
    "slowtail": (
        "4 MiB/s per connection; the request for the first bytes of the file runs at a quarter of that",
        {
            "rate": 4,
            "slow_first": 0.25,
        },
    ),
}


# ----------------------------------------------------------------------------------------------------------------
# server (runs in its own process: ``python benchmark_matrix.py --serve ...``)
# ----------------------------------------------------------------------------------------------------------------
def make_data(size_mib: int) -> bytes:
    return random.Random(SEED).randbytes(size_mib * MIB)


def serve(port: int, size_mib: int, rate: float, drop: float, max_conn: int, latency: float, slow_first: float) -> None:
    data = make_data(size_mib)
    size = len(data)
    lock = threading.Lock()
    live = [0]
    rnd = random.Random(SEED + 1)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _head(self, status, length, extra=None):
            self.send_response(status)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"bench"')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def do_HEAD(self):
            self._head(200, size)

        def do_GET(self):
            start, end, status, extra = 0, size - 1, 200, None
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                a, _, b = rng[6:].partition("-")
                start = int(a or 0)
                end = min(int(b), size - 1) if b else size - 1
                status, extra = 206, {"Content-Range": f"bytes {start}-{end}/{size}"}
            with lock:
                live[0] += 1
                over = bool(max_conn) and live[0] > max_conn
            try:
                if over:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if latency:
                    time.sleep(latency)
                self._head(status, end - start + 1, extra)
                block = 64 * 1024
                factor = slow_first if (slow_first and start == 0 and status == 206) else 1.0
                pause = block / (rate * MIB * factor) if rate else 0.0
                for i in range(start, end + 1, block):
                    if drop:
                        with lock:
                            hit = rnd.random() < drop
                        if hit:
                            self.close_connection = True
                            self.connection.close()
                            return
                    self.wfile.write(data[i : min(i + block, end + 1)])
                    if pause:
                        time.sleep(pause)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with lock:
                    live[0] -= 1

    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


# ----------------------------------------------------------------------------------------------------------------
# tools
# ----------------------------------------------------------------------------------------------------------------
def _mdu(url: str, out: Path, cap: int, connections: int = 16) -> None:
    sys.path[:0] = [str(ROOT / "src")]
    from core.downloads import services
    from core.utils import HOST_LIMITER

    HOST_LIMITER.set_default_cap(cap)
    HOST_LIMITER._penalty.clear()
    HOST_LIMITER._in_use.clear()
    r = services.DirectDownloader(url, out.parent, filename=out.name, connections=connections, backoff=0.2).run()
    if r.path != out:
        shutil.move(str(r.path), str(out))


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)


TOOLS = {
    "mdu-default": (lambda: True, lambda url, out: _mdu(url, out, cap=8)),
    "mdu-16": (lambda: True, lambda url, out: _mdu(url, out, cap=16)),
    "curl": (lambda: bool(shutil.which("curl")), lambda url, out: _run(["curl", "-sS", "-f", "-o", str(out), url])),
    "aria2c-16": (
        lambda: bool(shutil.which("aria2c")),
        lambda url, out: _run(
            ["aria2c", "-x16", "-s16", "-k1M", "--console-log-level=error", "-d", str(out.parent), "-o", out.name, url]
        ),
    ),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(MIB), b""):
            h.update(block)
    return h.hexdigest()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def machine() -> str:
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
        ram_text = f"{ram:.0f} GiB RAM"
    except (ValueError, OSError, AttributeError):
        ram_text = "RAM unknown"
    return f"{platform.platform()}, {os.cpu_count()} CPUs, {ram_text}, Python {platform.python_version()}"


# ----------------------------------------------------------------------------------------------------------------
def trial(tool: str, url: str, expected: str) -> tuple[float | None, str]:
    work = Path(tempfile.mkdtemp(prefix="mdu-bench-"))
    out = work / "bench.bin"
    t = time.perf_counter()
    try:
        TOOLS[tool][1](url, out)
        seconds = time.perf_counter() - t
        if not out.is_file():
            return None, "no file"
        if sha256(out) != expected:
            return None, "wrong checksum"
        return seconds, "ok"
    except Exception as exc:  # noqa: BLE001 - any failure is a result
        return None, f"{type(exc).__name__}"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serve", nargs=7, metavar=("PORT", "SIZE", "RATE", "DROP", "MAXCONN", "LATENCY", "SLOWFIRST"))
    ap.add_argument("--scenarios", nargs="*", default=list(SCENARIOS))
    ap.add_argument("--tools", nargs="*", default=list(TOOLS))
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--size", type=int, default=32, help="file size in MiB")
    args = ap.parse_args()
    if args.serve:
        p, size, rate, drop, mc, lat, sf = args.serve
        serve(int(p), int(size), float(rate), float(drop), int(mc), float(lat), float(sf))
        return 0

    sys.path[:0] = [str(ROOT / "src")]
    from core.downloads import services  # noqa: F401  (imported now so start-up time is not counted in a trial)

    tools = [t for t in args.tools if t in TOOLS and TOOLS[t][0]()]
    skipped = [t for t in args.tools if t not in tools]
    lines = [
        "# Download benchmark matrix",
        "",
        f"Machine: {machine()}",
        f"File: {args.size} MiB of seeded random data; {args.trials} trials per tool, random order each round; SHA-256 checked.",
        "All traffic is on 127.0.0.1: these numbers describe behaviour against a modelled server, not internet speed.",
        f"Tools run: {', '.join(tools)}." + (f" Not installed or unknown: {', '.join(skipped)}." if skipped else ""),
        "",
        "| Scenario | Tool | Median MiB/s | Min-max MiB/s | Failures |",
        "|---|---|---|---|---|",
    ]
    for name in args.scenarios:
        desc, opts = SCENARIOS[name]
        port = free_port()
        srv = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--serve",
                str(port),
                str(args.size),
                str(opts.get("rate", 0)),
                str(opts.get("drop", 0)),
                str(opts.get("max_conn", 0)),
                str(opts.get("latency", 0)),
                str(opts.get("slow_first", 0)),
            ]
        )
        try:
            time.sleep(2.0 + args.size / 64)  # the server builds the data first
            url = f"http://127.0.0.1:{port}/bench.bin"
            expected = hashlib.sha256(make_data(args.size)).hexdigest()
            results: dict[str, list[float]] = {t: [] for t in tools}
            fails: dict[str, list[str]] = {t: [] for t in tools}
            for _ in range(args.trials):
                order = list(tools)
                random.shuffle(order)
                for tool in order:
                    secs, note = trial(tool, url, expected)
                    if secs is None:
                        fails[tool].append(note)
                    else:
                        results[tool].append(args.size / secs)
                    print(f"{name:9} {tool:12} {note}" + (f" {args.size / secs:.1f} MiB/s" if secs else ""), flush=True)
        finally:
            srv.kill()
            srv.wait(10)
        lines.append(f"| **{name}**: {desc} | | | | |")
        for tool in tools:
            r = results[tool]
            if r:
                lines.append(
                    f"| | {tool} | {statistics.median(r):.1f} | {min(r):.1f}-{max(r):.1f} | {len(fails[tool])} of {args.trials} |"
                )
            else:
                lines.append(
                    f"| | {tool} | - | - | {len(fails[tool])} of {args.trials} ({', '.join(set(fails[tool]))}) |"
                )
    text = "\n".join(lines) + "\n"
    print("\n" + text)
    (ROOT / "benchmarks" / "last_matrix.md").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
