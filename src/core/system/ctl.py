"""``mdu ctl``: control a running Media Downloader (the app or ``serve``) from a script, over the Local API.

    python src/ui/main.py --ctl add https://example.com/a.mp4 --wait --timeout 600
    python src/ui/main.py --ctl wait ID1 ID2 --timeout 120
    python src/ui/main.py --ctl status

Contract (schema 1, stable): every command prints exactly one JSON document on stdout and nothing else there.

    success  {"schema": 1, "ok": true,  "command": "wait", "result": {...}}
    failure  {"schema": 1, "ok": false, "command": "wait", "error": {"code": "...", "message": "..."}}

Error codes: ``usage``, ``unreachable`` (app not running or Local API off), ``unauthorized`` (no or wrong token),
``not_found``, ``rate_limited``, ``bad_request``, ``server_error``. Exit status: 0 success, 1 a download failed or was
canceled (or the API refused the request), 2 usage error, 3 timed out while waiting, 4 app unreachable or token
rejected. The operation IDs are the download IDs that ``add`` returns; pass them to ``get``, ``wait``, ``pause`` ...
Progress and warnings go to stderr, never stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any, TextIO
from urllib.parse import quote

from core.system.integration import (
    FINISHED_STATUSES,
    WAIT_DEFAULT_SECONDS,
    WAIT_MAX_SECONDS,
    ApiClient,
    ApiRequestError,
    _read_token,
    wait_for_download,
)

SCHEMA = 1
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_TIMEOUT, EXIT_UNREACHABLE = 0, 1, 2, 3, 4

_ERROR_CODES = {400: "bad_request", 401: "unauthorized", 403: "unauthorized", 404: "not_found", 429: "rate_limited"}


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse would print to stderr and exit; we answer in JSON instead
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="mdu ctl", description="Control a running Media Downloader over the Local API (JSON output).")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="queue counts, version, whether the queue is paused")
    listing = sub.add_parser("list", help="list downloads")
    listing.add_argument("--status", default="", help="only this status (for example Downloading, Done, Failed)")
    for name, helptext in (
        ("get", "one download"),
        ("explain", "why it failed or waits"),
        ("activity", "its timeline"),
    ):
        sub.add_parser(name, help=helptext).add_argument("id")
    add = sub.add_parser("add", help="queue links; the result lists the download IDs")
    add.add_argument("urls", nargs="+")
    add.add_argument("--folder", default="")
    add.add_argument("--allow-duplicates", action="store_true")
    add.add_argument("--wait", action="store_true", help="then wait for every queued download")
    add.add_argument("--timeout", type=int, default=WAIT_DEFAULT_SECONDS, help="seconds to wait with --wait")
    wait = sub.add_parser("wait", help="wait until downloads are Done, Failed or Canceled")
    wait.add_argument("ids", nargs="+")
    wait.add_argument("--timeout", type=int, default=WAIT_DEFAULT_SECONDS, help=f"seconds, at most {WAIT_MAX_SECONDS}")
    for name in ("pause", "resume", "cancel", "retry", "remove"):
        sub.add_parser(name, help=f"{name} one download").add_argument("id")
    queue = sub.add_parser("queue", help="act on the whole queue")
    queue.add_argument("action", choices=["pause", "resume", "cancel", "retry-failed"])
    history = sub.add_parser("history", help="search finished downloads")
    history.add_argument("--query", default="")
    history.add_argument("--limit", type=int, default=20)
    sub.add_parser("stats", help="combined speed, running downloads and queue counts")
    sub.add_parser("show-window", help="bring the app window to the front")
    sub.add_parser("projects", help="list saved site-grabber projects")
    project = sub.add_parser("project", help="the links a saved site-grabber project found")
    project.add_argument("id", type=int)
    project.add_argument("--kind", default="")
    project.add_argument("--limit", type=int, default=500)
    sub.add_parser("project-run", help="scan a saved site-grabber project again (up to two minutes)").add_argument(
        "id", type=int
    )
    return p


def _emit(out: TextIO, command: str, *, result: Any = None, error: tuple[str, str] | None = None) -> None:
    doc: dict[str, Any] = {"schema": SCHEMA, "ok": error is None, "command": command}
    if error is None:
        doc["result"] = result
    else:
        doc["error"] = {"code": error[0], "message": error[1]}
    out.write(json.dumps(doc, ensure_ascii=False) + "\n")
    out.flush()


def _fail(out: TextIO, command: str, exc: ApiRequestError) -> int:
    if exc.status is None:
        _emit(out, command, error=("unreachable", str(exc)))
        return EXIT_UNREACHABLE
    code = _ERROR_CODES.get(exc.status, "server_error" if exc.status >= 500 else "bad_request")
    _emit(out, command, error=(code, str(exc)))
    return EXIT_UNREACHABLE if code == "unauthorized" else EXIT_FAILED


def wait_many(
    api: Any,
    ids: list[str],
    timeout: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait for several downloads within one shared time limit. ``all_done`` is true when every one is Done."""
    timeout = max(1.0, min(float(timeout), float(WAIT_MAX_SECONDS)))
    deadline = clock() + timeout
    items = []
    for item_id in ids:
        remaining = max(1.0, deadline - clock()) if clock() < deadline else 1.0
        items.append(wait_for_download(api, item_id, remaining, sleep=sleep, clock=clock))
    return {
        "items": items,
        "timed_out": any(i.get("timed_out") for i in items),
        "all_done": all(i.get("status") == "Done" for i in items),
    }


def _wait_exit(result: dict[str, Any]) -> int:
    if any(i.get("status") in FINISHED_STATUSES and i.get("status") != "Done" for i in result["items"]):
        return EXIT_FAILED
    return EXIT_TIMEOUT if result["timed_out"] else EXIT_OK


def run(args: argparse.Namespace, api: Any, out: TextIO) -> int:
    cmd: str = args.command
    q = lambda value: quote(str(value), safe="")  # noqa: E731 - a one-line path-segment quoter
    if cmd == "status":
        _emit(out, cmd, result=api.request("GET", "/status"))
    elif cmd == "list":
        _emit(out, cmd, result=api.request("GET", "/downloads" + (f"?status={q(args.status)}" if args.status else "")))
    elif cmd == "get":
        _emit(out, cmd, result=api.request("GET", f"/downloads/{q(args.id)}"))
    elif cmd in ("explain", "activity"):
        _emit(out, cmd, result=api.request("GET", f"/downloads/{q(args.id)}/{cmd}"))
    elif cmd == "add":
        body: dict[str, Any] = {"urls": args.urls}
        if args.folder:
            body["folder"] = args.folder
        if args.allow_duplicates:
            body["allow_duplicates"] = True
        entries = api.request("POST", "/downloads", body)
        entries = entries if isinstance(entries, list) else []
        ids = [e["id"] for e in entries if isinstance(e, dict) and e.get("id")]
        rejected = [e for e in entries if isinstance(e, dict) and not e.get("id")]
        result: dict[str, Any] = {"ids": ids, "items": [e for e in entries if e.get("id")], "rejected": rejected}
        if not args.wait:
            _emit(out, cmd, result=result)
            return EXIT_FAILED if rejected and not ids else EXIT_OK
        waited = wait_many(api, ids, args.timeout) if ids else {"items": [], "timed_out": False, "all_done": False}
        result["wait"] = waited
        _emit(out, cmd, result=result)
        return _wait_exit(waited) if ids else EXIT_FAILED
    elif cmd == "wait":
        waited = wait_many(api, args.ids, args.timeout)
        _emit(out, cmd, result=waited)
        return _wait_exit(waited)
    elif cmd in ("pause", "resume", "cancel", "retry"):
        _emit(out, cmd, result=api.request("POST", f"/downloads/{q(args.id)}/{cmd}"))
    elif cmd == "remove":
        _emit(out, cmd, result=api.request("DELETE", f"/downloads/{q(args.id)}"))
    elif cmd == "queue":
        _emit(out, cmd, result=api.request("POST", f"/queue/{args.action}"))
    elif cmd == "stats":
        _emit(out, cmd, result=api.request("GET", "/stats"))
    elif cmd == "show-window":
        _emit(out, cmd, result=api.request("POST", "/window/show", {}))
    elif cmd == "projects":
        _emit(out, cmd, result=api.request("GET", "/grab/projects"))
    elif cmd == "project":
        extra = f"&kind={q(args.kind)}" if args.kind else ""
        _emit(out, cmd, result=api.request("GET", f"/grab/projects/{args.id}?limit={max(1, args.limit)}{extra}"))
    elif cmd == "project-run":
        _emit(out, cmd, result=api.request("POST", f"/grab/projects/{args.id}/run", {}, timeout=150.0))
    elif cmd == "history":
        _emit(out, cmd, result=api.request("GET", f"/history?q={q(args.query)}&limit={max(1, int(args.limit))}"))
    return EXIT_OK


def ctl_main(argv: list[str], api: Any = None, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    command = next((a for a in argv if not a.startswith("-")), "")
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        _emit(out, command or "ctl", error=("usage", str(exc)))
        return EXIT_USAGE
    except SystemExit as exc:  # --help: argparse already printed the help text
        return int(exc.code or 0)
    if api is None:
        token = _read_token()
        if not token:
            _emit(
                out,
                args.command,
                error=("unauthorized", "No API token: set MDU_API_TOKEN, or start the app once with Local API on."),
            )
            return EXIT_UNREACHABLE
        base = os.environ.get("MDU_API_URL") or f"http://127.0.0.1:{os.environ.get('MDU_API_PORT', '8765')}"
        api = ApiClient(base, token, timeout=15.0, client="ctl")
    try:
        return run(args, api, out)
    except ApiRequestError as exc:
        return _fail(out, args.command, exc)
