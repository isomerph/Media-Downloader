"""How much faster is a multi-connection download than a single one?

    python benchmarks/benchmark_downloads.py                  # local test: a server that slows every connection
    python benchmarks/benchmark_downloads.py --url https://...  # your own file on a real server

A browser uses one connection per file, so "1 connection" is the browser baseline. The local test uses a server
that gives each connection the same fixed speed, the way many file hosts do. Real servers differ: some already give
one connection your full speed, and then extra connections gain nothing. Run it with --url to see your own case.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from http.server import ThreadingHTTPServer  # noqa: E402

from core.downloads import services  # noqa: E402
from core.utils import HOST_LIMITER  # noqa: E402


def start_server(data: bytes, per_connection_bytes_per_s: int):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send_headers(self, status, length, extra=None):
            self.send_response(status)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def do_HEAD(self):
            self._send_headers(200, len(data))

        def do_GET(self):
            start, end, status, extra = 0, len(data) - 1, 200, None
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                first, _, last = rng[6:].partition("-")
                start = int(first or 0)
                end = min(int(last), len(data) - 1) if last else len(data) - 1
                status, extra = 206, {"Content-Range": f"bytes {start}-{end}/{len(data)}"}
            self._send_headers(status, end - start + 1, extra)
            chunk = 64 * 1024
            pause = chunk / per_connection_bytes_per_s
            try:
                for i in range(start, end + 1, chunk):
                    self.wfile.write(data[i : min(i + chunk, end + 1)])
                    time.sleep(pause)
            except (BrokenPipeError, ConnectionResetError):
                pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def time_download(url: str, connections: int, folder: Path) -> float:
    HOST_LIMITER._penalty.clear()
    HOST_LIMITER._in_use.clear()
    for leftover in folder.glob("*"):
        leftover.unlink()
    started = time.perf_counter()
    services.DirectDownloader(url, folder, connections=connections, min_segment=256 * 1024).run()
    return time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", help="a real file to download (default: a local test server)")
    parser.add_argument("--size-mb", type=int, default=24, help="local test file size")
    parser.add_argument("--mbps-per-connection", type=float, default=2.0, help="local test: MB/s each connection gets")
    parser.add_argument("--connections", default="1,2,4,8,16", help="connection counts to compare")
    parser.add_argument("--out", default=str(ROOT / "benchmarks" / "last_run.md"))
    args = parser.parse_args()

    folder = Path(tempfile.mkdtemp())
    httpd = None
    try:
        if args.url:
            url, label = args.url, "your server"
        else:
            data = os.urandom(args.size_mb * 1024 * 1024)
            httpd = start_server(data, int(args.mbps_per_connection * 1024 * 1024))
            url = f"http://127.0.0.1:{httpd.server_address[1]}/file.bin"
            label = f"local server, {args.size_mb} MB file, {args.mbps_per_connection:g} MB/s per connection"
        rows, baseline = [], None
        for count in [int(c) for c in args.connections.split(",")]:
            seconds = time_download(url, count, folder)
            baseline = baseline or seconds
            rows.append((count, seconds, baseline / seconds))
            print(f"{count:>2} connection(s): {seconds:6.1f} s   {baseline / seconds:4.1f}x", flush=True)
        lines = [
            f"# Download benchmark ({label})",
            "",
            "| Connections | Time (s) | Speed-up vs 1 |",
            "| --- | --- | --- |",
        ]
        lines += [f"| {c}{' (browser-like)' if c == 1 else ''} | {t:.1f} | {x:.1f}x |" for c, t, x in rows]
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\nWritten to {args.out}")
        return 0
    finally:
        if httpd:
            httpd.shutdown()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
