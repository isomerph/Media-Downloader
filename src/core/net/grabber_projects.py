"""Saved site-grabber projects: the address, the scan settings and the links found, kept in the app database.

Qt-free. A project remembers *what to scan and what it found*, never a secret: sign-in details stay in the login
store (``core.net.logins``, matched by host), and addresses are saved without ``user:password@``. ``run_project``
scans again with the saved settings and tells what is new and what is gone since the last run.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from core.base import db_session, open_db
from core.net import grabber as G
from core.net.logins import strip_url_credentials

MAX_PROJECTS = 200
MAX_SAVED_LINKS = 20000
MAX_NAME_CHARS = 120

# The only settings a project keeps, with their allowed types; anything else (headers, cookies, proxy) is dropped.
_SETTING_TYPES = {
    "depth": int,
    "max_pages": int,
    "same_host_only": bool,
    "stay_under_path": bool,
    "respect_robots": bool,
    "render": bool,
    "workers": int,
    "delay": float,
}
DEFAULT_SETTINGS = {
    "depth": 1,
    "max_pages": 50,
    "same_host_only": True,
    "stay_under_path": False,
    "respect_robots": True,
    "render": False,
    "workers": 1,
    "delay": 0.5,
}

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS grab_projects ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, url TEXT NOT NULL, settings TEXT NOT NULL,"
    " created REAL NOT NULL, last_run REAL, last_report TEXT);"
    "CREATE TABLE IF NOT EXISTS grab_results ("
    " project_id INTEGER NOT NULL, pos INTEGER NOT NULL, url TEXT NOT NULL, text TEXT, kind TEXT, extension TEXT,"
    " same_host INTEGER, source TEXT, size INTEGER, first_seen REAL NOT NULL, PRIMARY KEY (project_id, url));"
)


class ProjectError(Exception):
    pass


@dataclass
class Project:
    id: int
    name: str
    url: str
    settings: dict
    created: float
    last_run: float | None = None
    last_report: dict = field(default_factory=dict)


@dataclass
class RunResult:
    links: list
    report: G.CrawlReport
    new: int = 0
    gone: int = 0


def clean_settings(raw: dict | None) -> dict:
    """The known settings with safe types and ranges; everything unknown is dropped."""
    out = dict(DEFAULT_SETTINGS)
    for key, kind in _SETTING_TYPES.items():
        if not raw or key not in raw:
            continue
        value = raw[key]
        try:
            if kind is bool:
                if not isinstance(value, bool):
                    continue
                out[key] = value
            else:
                out[key] = kind(value)
        except (TypeError, ValueError):
            continue
    out["depth"] = max(1, min(out["depth"], G.MAX_CRAWL_DEPTH))
    out["max_pages"] = max(1, min(out["max_pages"], G.MAX_CRAWL_PAGES))
    out["workers"] = max(1, min(out["workers"], G.MAX_CRAWL_WORKERS))
    out["delay"] = max(0.0, min(out["delay"], 30.0))
    return out


def _check_url(url: str) -> str:
    url = strip_url_credentials((url or "").strip())
    if not url.lower().startswith(("http://", "https://")):
        raise ProjectError("A project needs a web address that starts with http:// or https://")
    return url


def _ensure(conn) -> None:
    for statement in _SCHEMA.split(";"):  # executescript would end the caller's transaction
        if statement.strip():
            conn.execute(statement)


def _row_to_project(row) -> Project:
    try:
        settings = clean_settings(json.loads(row[3]))
    except ValueError:
        settings = dict(DEFAULT_SETTINGS)
    try:
        report = json.loads(row[6]) if row[6] else {}
    except ValueError:
        report = {}
    return Project(
        int(row[0]), row[1], row[2], settings, float(row[4]), row[5], report if isinstance(report, dict) else {}
    )


def create_project(name: str, url: str, settings: dict | None = None) -> Project:
    url = _check_url(url)
    name = (name or "").strip()[:MAX_NAME_CHARS] or url[:MAX_NAME_CHARS]
    clean = clean_settings(settings)
    with db_session(True) as conn:
        _ensure(conn)
        if conn.execute("SELECT COUNT(*) FROM grab_projects").fetchone()[0] >= MAX_PROJECTS:
            raise ProjectError(f"At most {MAX_PROJECTS} projects can be saved. Delete one first.")
        now = time.time()
        cursor = conn.execute(
            "INSERT INTO grab_projects (name, url, settings, created) VALUES (?, ?, ?, ?)",
            (name, url, json.dumps(clean), now),
        )
        return Project(int(cursor.lastrowid or 0), name, url, clean, now)


def list_projects() -> list[Project]:
    conn = open_db()
    try:
        _ensure(conn)
        rows = conn.execute(
            "SELECT id, name, url, settings, created, last_run, last_report FROM grab_projects ORDER BY id DESC"
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_project(r) for r in rows]


def get_project(project_id: int) -> Project:
    for project in list_projects():
        if project.id == int(project_id):
            return project
    raise ProjectError("That project no longer exists.")


def update_project(project_id: int, name: str | None = None, url: str | None = None, settings: dict | None = None):
    project = get_project(project_id)
    new_name = (name.strip()[:MAX_NAME_CHARS] if name is not None else project.name) or project.name
    new_url = _check_url(url) if url is not None else project.url
    new_settings = clean_settings({**project.settings, **(settings or {})})
    with db_session(True) as conn:
        _ensure(conn)
        conn.execute(
            "UPDATE grab_projects SET name = ?, url = ?, settings = ? WHERE id = ?",
            (new_name, new_url, json.dumps(new_settings), project.id),
        )
    return get_project(project.id)


def delete_project(project_id: int) -> None:
    with db_session(True) as conn:
        _ensure(conn)
        conn.execute("DELETE FROM grab_results WHERE project_id = ?", (int(project_id),))
        conn.execute("DELETE FROM grab_projects WHERE id = ?", (int(project_id),))


def load_results(project_id: int) -> list[G.GrabbedLink]:
    """The links saved by the last run, in the order they were found."""
    conn = open_db()
    try:
        _ensure(conn)
        rows = conn.execute(
            "SELECT url, text, kind, extension, same_host, source, size FROM grab_results"
            " WHERE project_id = ? ORDER BY pos",
            (int(project_id),),
        ).fetchall()
    finally:
        conn.close()
    return [G.GrabbedLink(r[0], r[1] or "", r[2] or "other", r[3] or "", bool(r[4]), r[5] or "a", r[6]) for r in rows]


def save_results(project_id: int, links: list[G.GrabbedLink], report: G.CrawlReport | None = None) -> tuple[int, int]:
    """Replace the saved links with ``links``; returns ``(new, gone)`` compared with what was saved before.

    A link that was already saved keeps its sizes (a size probe is not repeated) and its first-seen time."""
    links = links[:MAX_SAVED_LINKS]
    now = time.time()
    with db_session(True) as conn:
        _ensure(conn)
        if conn.execute("SELECT 1 FROM grab_projects WHERE id = ?", (int(project_id),)).fetchone() is None:
            raise ProjectError("That project no longer exists.")
        old = {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                "SELECT url, size, first_seen FROM grab_results WHERE project_id = ?", (int(project_id),)
            )
        }
        conn.execute("DELETE FROM grab_results WHERE project_id = ?", (int(project_id),))
        seen: set[str] = set()
        rows = []
        for pos, link in enumerate(links):
            url = strip_url_credentials(link.url)
            if url in seen:
                continue
            seen.add(url)
            size = link.size if link.size is not None else old.get(url, (None, now))[0]
            rows.append(
                (
                    int(project_id),
                    pos,
                    url,
                    link.text[:500],
                    link.kind,
                    link.extension,
                    int(link.same_host),
                    link.source,
                    size,
                    old.get(url, (None, now))[1],
                )
            )
        conn.executemany("INSERT INTO grab_results VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        report_json = json.dumps(
            {
                "pages_read": report.pages_read,
                "pages_failed": report.pages_failed,
                "blocked_by_robots": report.blocked_by_robots,
                "stopped_at_limit": report.stopped_at_limit,
            }
            if report
            else {}
        )
        conn.execute(
            "UPDATE grab_projects SET last_run = ?, last_report = ? WHERE id = ?", (now, report_json, int(project_id))
        )
    return len(seen - set(old)), len(set(old) - seen)


def run_project(
    project_id: int, options: dict | None = None, should_stop=None, on_progress=None, crawl=None
) -> RunResult:
    """Scan the project's address again with its saved settings and save the outcome.

    A stopped run saves nothing, so a half-finished scan never replaces a complete one. ``crawl`` replaces
    ``crawl_site`` (for tests)."""
    project = get_project(project_id)
    s = project.settings
    links, report = (crawl or G.crawl_site)(
        project.url,
        options,
        depth=s["depth"],
        max_pages=s["max_pages"],
        same_host_only=s["same_host_only"],
        stay_under_path=s["stay_under_path"],
        respect_robots=s["respect_robots"],
        delay=s["delay"],
        should_stop=should_stop,
        on_progress=on_progress,
        render=s["render"],
        workers=s["workers"],
    )
    if should_stop is not None and should_stop():
        return RunResult(links, report)
    new, gone = save_results(project.id, links, report)
    return RunResult(links, report, new, gone)
