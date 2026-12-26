"""Write docs/openapi.json from the route table in docs/API.md.

    python tools/make_openapi.py            # rewrite docs/openapi.json
    python tools/make_openapi.py --check    # exit 1 when the file is out of date

The route table in docs/API.md is the single source (tests/test_api_docs.py keeps it equal to the routes the service
answers); tests/test_openapi.py keeps this file equal to what this script makes."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_MD = ROOT / "docs" / "API.md"
OUT = ROOT / "docs" / "openapi.json"
METHODS = ("GET", "POST", "PUT", "DELETE")
_ROUTE = re.compile(r"(?:(GET|POST|PUT|DELETE)\s+)?(/v1/[^\s`?]*|[a-z][a-z-]*)")

# Routes that take a JSON body, with a short note of its shape (the details are in docs/API.md).
BODY_ROUTES = {
    ("POST", "/v1/downloads"): "Links to queue, with optional folder, queue name, checksum and mirrors.",
    ("PUT", "/v1/queues"): "The named-queue rules.",
    ("POST", "/v1/torrents"): "Torrent sources and options.",
    ("PUT", "/v1/torrents/settings"): "The torrent settings to change.",
    ("POST", "/v1/torrents/{id}/{action}"): "The action's own fields, if it has any.",
}
# Rows whose description begins with a JSON example get a plain summary instead.
SUMMARIES = {
    ("GET", "/v1/health"): "Health check (no token needed)",
    ("POST", "/v1/downloads"): "Queue links",
    ("PUT", "/v1/queues"): "Replace the named-queue rules",
    ("POST", "/v1/torrents"): "Add torrents",
    ("POST", "/v1/torrents/{id}/{action}"): "Act on one torrent (pause, resume, limits, files, trackers, ...)",
}
# Documented in their own section of docs/API.md, not in the table.
PAIRING = [
    ("GET", "/v1/pair", "List paired devices (never their tokens). Needs the main token."),
    ("POST", "/v1/pair", 'Make a pairing token for a phone; {"read_only": true} limits it to reading.'),
    ("DELETE", "/v1/pair/{id}", "End one paired device. Needs the main token."),
]


def parse_rows(markdown: str) -> list[tuple[str, str, list[str], str]]:
    """(method, path, query parameter names, description) for every route in the table, in table order."""
    rows: list[tuple[str, str, list[str], str]] = []
    for line in markdown.splitlines():
        if not line.startswith("| `"):
            continue
        cells = line.split("|")
        first, second = cells[1], "|".join(cells[2:-1]) if len(cells) > 3 else cells[2]
        second = second.replace("\\|", "|").strip()
        method = base = None
        for part in (p.strip().strip("`").strip() for p in first.split("·")):
            route, _, query = part.partition("?")
            m = _ROUTE.fullmatch(route.strip())
            if not m:
                continue
            verb, target = m.groups()
            names = [q.split("=")[0] for q in query.split("&") if q] if query else []
            if target.startswith("/v1/"):
                method = verb or method or "GET"
                base = target
                rows.append((method, target, names, second))
            elif base and method:
                rows.append((method, base.rsplit("/", 1)[0] + "/" + target, [], second))
    return rows


def _summary(text: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", text)
    first = re.split(r"(?<=[.;])\s", text, maxsplit=1)[0].strip().rstrip(";")
    return first[:200]


def build(markdown: str) -> dict:
    paths: dict[str, dict] = {}
    entries = [(m, p, q, d) for m, p, q, d in parse_rows(markdown)] + [(m, p, [], d) for m, p, d in PAIRING]
    for method, path, query, text in entries:
        op: dict = {"summary": SUMMARIES.get((method, path)) or _summary(text), "description": re.sub(r"`", "", text)}
        params = [
            {"name": n, "in": "path", "required": True, "schema": {"type": "string"}}
            for n in re.findall(r"\{(\w+)\}", path)
        ]
        params += [{"name": n, "in": "query", "required": False, "schema": {"type": "string"}} for n in query]
        if params:
            op["parameters"] = params
        if (method, path) in BODY_ROUTES:
            op["requestBody"] = {
                "required": method == "POST" and path != "/v1/torrents/{id}/{action}",
                "description": BODY_ROUTES[(method, path)],
                "content": {"application/json": {"schema": {"type": "object"}}},
            }
        if path == "/v1/health":
            op["security"] = []
        op["responses"] = {
            "200": {"description": "Done. The body is JSON."},
            **{
                code: {"$ref": "#/components/responses/Error"}
                for code in ("400", "401", "403", "404", "413", "429", "500")
            },
        }
        paths.setdefault(path, {})[method.lower()] = op
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Media Downloader Ultra local API",
            "version": "v1",
            "description": "Generated from the route table in docs/API.md. Listens on 127.0.0.1 (port 8765 by default). "
            "Send the token as `Authorization: Bearer <token>`.",
        },
        "servers": [{"url": "http://127.0.0.1:8765"}],
        "security": [{"bearerAuth": []}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}},
            "responses": {
                "Error": {
                    "description": "An error: 400 bad input, 401 token, 403 host or origin, 404, 413, 429 a limit "
                    "(with Retry-After), 500.",
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {"error": {"type": "string"}, "retry_after": {"type": "number"}},
                                "required": ["error"],
                            }
                        }
                    },
                }
            },
        },
    }


def render() -> str:
    return json.dumps(build(API_MD.read_text(encoding="utf-8")), indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("docs/openapi.json is out of date: run python tools/make_openapi.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
