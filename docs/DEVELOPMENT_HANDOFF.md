# Development handoff

- Source: PySide6 + yt-dlp, `src/core` (net, downloads, processing, system, history, theme) and `src/ui` (window + controllers, dialogs, pages, queue_view, toolkit). mypy covers `src/core`.
- Gate: run each test file in its own process with `QT_QPA_PLATFORM=offscreen python -X dev -W error -m pytest`; ruff check/format; `python -m mypy`. CI "Tests" job takes ~25 min; Windows CI allows at most 6 skips.
- Workflow: commit to `unstable`, release PR to `main`; the maintainer merges and tags. No version bump without a release.
- Plans: `ROADMAP.md` (active work) and `docs/ROADMAP_BACKLOG.md` (inherited-ID ledger).
- Current priority: the UI redesign track (`ROADMAP.md`, "UI. Desktop redesign track"); UI-0 audit is `docs/UI_AUDIT.md`. Phases ship as small PRs; the core download path must keep working at every step.
- Not verifiable from the agent sandbox: Windows/macOS runs, the in-app signature prompt (needs a release after 0.1.3), Windows frozen build, screen readers, real phones, real torrent swarms.
- Constraints: never disable TLS verification; downloaded files are untrusted; do not tune libtorrent from the unreproduced 1–2 vs 5 MB/s report.
