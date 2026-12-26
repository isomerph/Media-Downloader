"""Write docs/ERROR_CODES.md from core.history.error_classify.error_code_table().

python tools/make_error_codes.py            # rewrite the file
python tools/make_error_codes.py --check    # exit 1 when it is out of date"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / "docs" / "ERROR_CODES.md"

HEAD = """# Error codes

Every failed download gets one category code. It decides the advice shown (title and suggestion), and whether the
queue may try again by itself. This file is made from `error_code_table()` in `src/core/history/error_classify.py` by
`python tools/make_error_codes.py`; a test keeps it current.

- **Retry** says whether the category is retryable at all: `yes`, `no`, or `by status` (an HTTP failure is retried only
  for server-side status codes, never for 404 or 403).
- **Setting** is the Settings switch that must also be on for the queue to retry (and the number of tries is the retry
  limit). An empty cell means the category is never retried by itself.
- **Source** says who picks the code: `message` (the text of the error), `app` (the app sets it directly, for example
  after a failed checksum or a virus-scan hit) or `fallback`.

| Code | Title | Retry | Setting | Source |
|---|---|---|---|---|
"""


def render() -> str:
    from core.history.error_classify import error_code_table

    rows = [
        f"| `{r['code']}` | {r['title']} | {r['retry']} | {('`' + r['setting'] + '`') if r['setting'] else ''} | {r['source']} |"
        for r in error_code_table()
    ]
    return HEAD + "\n".join(rows) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("docs/ERROR_CODES.md is out of date: run python tools/make_error_codes.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
