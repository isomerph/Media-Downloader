"""
Export the current queue state as a report.

Three formats:
  * JSON  - machine-readable, one object per queue item
  * CSV   - spreadsheet-friendly, one row per item
  * HTML  - self-contained page with inline styles, one table

Report contents are deliberately limited to fields every item has
regardless of its lifecycle stage. Adding "added_at" or
"completed_at" would require tracking those on every queue item,
which is out of scope for this item (see persistence.save_queue_state
for what's already persisted).
"""

import csv
import html
import io
import json
import time
from typing import Dict, List, Optional


def _item_row(item_id: str, item: Dict) -> Dict:
    """Flatten one queue item to a report-friendly row.

    All strings are coerced and truncated to keep the CSV sane.
    Errors are capped at 500 chars - enough to identify the failure
    without a paragraph of yt-dlp internals in every cell.
    """
    return {
        "id": item_id,
        "title": str(item.get("title", "") or ""),
        "url": str(item.get("url", "") or ""),
        "website": str(item.get("website", "") or ""),
        "status": str(item.get("status", "") or ""),
        "priority": str(item.get("priority", "Normal") or "Normal"),
        "folder": str(item.get("folder", "") or ""),
        "file_path": str(item.get("file_path", "") or ""),
        "file_size_bytes": int(item.get("file_size_bytes", 0) or 0),
        "percentage": round(float(item.get("percentage", 0) or 0), 1),
        "retry_count": int(item.get("retry_count", 0) or 0),
        "error_category": str(item.get("error_category", "") or ""),
        "error_title": str(item.get("error_title", "") or ""),
        "error": str(item.get("error", "") or "")[:500],
        "group_id": str(item.get("group_id", "") or ""),
        "group_title": str(item.get("group_title", "") or ""),
    }

# C3: characters Excel interprets as the start of a formula when they
# appear as the first character of a cell.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _csv_safe_cell(value):
    """Prefix formula-trigger strings with ' so Excel treats them as
    literal text.

    Non-strings pass through unchanged - a numeric cell can't be a
    formula. Empty strings pass through too, since prefixing them
    would produce a one-character cell that Excel shows as a stray
    apostrophe.
    """
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _CSV_FORMULA_PREFIXES or value[0] in "\t\r":
        return "'" + value
    return value

def generate_report(queue_items: Dict[str, Dict], fmt: str = "json") -> str:
    """Render the queue as a report string.

    fmt is one of: "json", "csv", "html". Case-insensitive.
    Returns "" for an empty queue in CSV/HTML (no headers to write);
    JSON always returns a valid `{"items": []}` object.

    Private items are excluded: they never appear in history or stats,
    and a report exported while one is in the queue would otherwise
    leak its title and URL to whatever the user shared the report
    with. Same contract as persistence.save_queue_state's
    private-item filter.
    """
    fmt = (fmt or "json").lower()
    rows = [
        _item_row(i, it) for i, it in queue_items.items()
        if not it.get("private")
    ]
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S")

    if fmt == "json":
        return json.dumps(
            {"generated_at": generated_at, "items": rows},
            indent=2,
        )

    if fmt == "csv":
        if not rows:
            return ""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        # C3: prefix formula-trigger cells with an apostrophe. Excel
        # interprets a cell whose first character is '=', '+', '-',
        # or '@' as a formula, so a malicious title like
        #   =HYPERLINK("http://evil","click")
        # becomes a live hyperlink when the CSV is opened. The leading
        # apostrophe tells Excel "this is literal text" and is
        # stripped in the displayed value; every other CSV reader
        # (Python csv, pandas, LibreOffice) treats it as a harmless
        # leading character.
        #
        # Non-string values (ints for size, floats for percentage)
        # are left untouched - a plain number can't start with a
        # formula trigger. csv.writer converts them to strings itself.
        for row in rows:
            writer.writerow({
                key: _csv_safe_cell(value) for key, value in row.items()
            })
        return buf.getvalue()

    if fmt == "html":
        esc = html.escape
        parts = [
            "<!DOCTYPE html><html><head><meta charset='utf-8'>",
            "<title>Queue report</title>",
            "<style>",
            "body{font-family:sans-serif;margin:1em;}",
            "table{border-collapse:collapse;font-size:90%;}",
            "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left;}",
            "th{background:#eee;}",
            "tr:nth-child(even){background:#f8f8f8;}",
            "</style></head><body>",
            "<h1>Queue report</h1>",
            f"<p>Generated {esc(generated_at)}</p>",
        ]
        if not rows:
            parts.append("<p><em>Queue is empty.</em></p>")
        else:
            headers = list(rows[0].keys())
            parts.append("<table><thead><tr>")
            parts.extend(f"<th>{esc(h)}</th>" for h in headers)
            parts.append("</tr></thead><tbody>")
            for row in rows:
                parts.append("<tr>")
                parts.extend(
                    f"<td>{esc(str(row[h]))}</td>" for h in headers
                )
                parts.append("</tr>")
            parts.append("</tbody></table>")
        parts.append("</body></html>")
        return "".join(parts)

    raise ValueError(f"Unknown report format: {fmt!r}")