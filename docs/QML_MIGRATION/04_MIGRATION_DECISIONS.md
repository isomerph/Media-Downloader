# 04 — Migration decisions

Based on the generated audit (`01`–`03`) and on what was actually built in earlier batches.

## What the audit found
- **0 import cycles**, and **`src/core` never imports `src/ui`**. The backend is already separable; this is the
  strongest reason the migration is safe.
- 13 mixed UI/backend modules hold ~22,000 lines. The big ones: `ui.main` (8.7k), `ui.dialogs` (3.0k),
  `ui.queue_widget` (2.3k), `ui.options_panel` (1.8k), `ui.history_widget` (1.4k).
- The heuristic classifier does not flag `ui.video_tab` / `ui.link_card` (they hold workflow decisions but fewer
  threads/persistence calls). They are treated as mixed anyway in the plan below.

## Rules (adopted)
1. Python stays the source of truth; QML holds **no business rules**.
2. Reuse `core.*` as-is. Bridges expose capabilities, not internal classes.
3. Collections (queue, history) reach QML through `QAbstractListModel`s.
4. The widget UI keeps working until each QML page passes its tests; both UIs call the **same controllers**.
5. New code lives beside the old: `src/bridge/`, `src/ui_qml/`, `src/application/`. No file under `src/ui` is deleted.

## Module decisions

| Existing module | Decision | Notes |
|---|---|---|
| `ui.accessibility` | Keep; expose via `bridge.AccessibilityBridge` | Done in this batch |
| `ui.theme` / `core.constants.THEMES` / `core.design_tokens` | Keep as the palette source; expose via `bridge.ThemeBridge` | Done in this batch; QML `Theme` singleton reads it |
| `ui.fonts`, `ui.icons` | Reuse font files / icon mapping; QML loads the same TTFs | Next |
| `ui.main` | Split: workflow methods → `application/*` controllers; window/page orchestration replaced by `Main.qml` | Largest task; do per-feature |
| `ui.video_tab`, `ui.link_card`, `ui.options_panel` | Extract "build options from widget state" into `application.download_controller`; rebuild controls in QML | Needs a read of `build_media_options` |
| `ui.queue_widget` | Expose `QueueManager` through a `QueueModel`; QML draws cards | Model must be thread-safe (use existing Event signals) |
| `ui.history_widget` + `core.library` | `core.library` already holds filtering/tags/storage logic; add a `HistoryModel` | Library work (batch 15) was done Qt-free on purpose |
| `ui.dialogs`, `ui.format_dialog`, `ui.link_info_dialog`, … | Migrate individually after the Download page | |
| `ui.browser_login` | Keep as a widget window (QtWebEngine) and open it from QML via a bridge slot | Not worth rewriting |
| `ui.stats_charts` | Rebuild with QtQuick Canvas / Shapes | Late |
| `core.*` | Unchanged | |

## Phases and status

| # | Phase | Status |
|---|---|---|
| 0 | Baseline (git commit, branch, record tests) | Yours to do locally: `git switch -c feature/qml-migration` |
| 1 | Architecture audit | **Done** (these documents; regenerate with `python tools/audit_modules.py`) |
| 2 | QML environment check | **Script ready** (`python tools/qml_env_check.py`) — run it on your Windows machine |
| 3 | Design system | **Started**: theme singleton, glass card/button/icon button/nav item/search/progress/dialog, ambient glow |
| 4 | Application shell | **Started**: window, sidebar, header, 5 placeholder pages, page transitions |
| 5 | Backend extraction | **Done** for the main flow: `application/` has queue, options (shared `core.download_service.build_media_options`), analyse + duplicate checks, history/library, settings and tools services. Remaining widget-only logic (batch URL import, clipboard watcher, scheduler, post-download rules runner, auto subscription timer) is wired in the classic window and moves in Phase 7 |
| 6 | Bridges | **Done**: accessibility, theme, queue, history, analyze, settings, tools (QAbstractListModel where lists are large) |
| 7–9 | Pages, effects, packaging | Not started |

## Known risks
- Your earlier error `QtQuick/Controls/qtquickcontrols2plugin.dll: module could not be found` means the Qt Quick
  Controls plugin or one of its DLLs is not loadable on that machine. Run `tools/qml_env_check.py` first; do not build
  further until it passes.
- Python 3.13 with a very new PySide6 occasionally lags on Windows wheels; the check script prints versions.
- Intel integrated graphics: the shell defaults to the **Balanced** rendering profile and offers Full / Reduced.
