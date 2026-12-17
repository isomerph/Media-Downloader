# UI-0 audit: what the desktop app has today

Date: 2026-12-17, branch `unstable` at commit 3e59de7. Part of the UI redesign track in [ROADMAP.md](../ROADMAP.md).
This is an inventory made by reading the code. It is not a design. Its job is to make sure no page, shortcut or
control disappears by accident when the shell is rebuilt, and to list what the redesign has to decide.
Statements about how the screens look are not made here: nobody has reviewed screenshots for this audit.

## 1. Navigation today

One left rail (`NavRailList` with `NavRailDelegate`, `ui/toolkit/sidebar_nav.py`), collapsible to icons, remembered in
the `nav_collapsed` setting. Six destinations, defined once in `_NAV_ITEMS` (`ui/window/main_helpers.py`):

| Route | Label | Shortcut | Page builder |
|-------|-------|----------|--------------|
| `download` | Download | Ctrl+1 | `_build_download_page` (`controllers/pages.py`) |
| `queue` | Queue | Ctrl+2 | `_build_queue_page` |
| `torrents` | Torrents | Ctrl+3 | `_build_torrents_page` (`ui/pages/torrents.py`) |
| `history` | History | Ctrl+4 | `_build_history_page` |
| `tools` | Tools | Ctrl+5 | `controllers/links.py` (cards in sections) |
| `settings` | Settings | Ctrl+6 | `controllers/links.py` (tabs, search box) |

Routes and shortcuts are generated from the same tuple (`go.<route>`), so a new destination gets a "Go to" shortcut
automatically. Pages are switched with `_show_page(name)`, which sets the rail row.

Other global shortcuts (`core/shortcuts.py`, editable in Help > Keyboard shortcuts, stored in `shortcuts`):
Ctrl+N focus link box, Ctrl+D focus Download button, Ctrl+F focus the page filter, Ctrl+K command palette,
Ctrl+Shift+D drop zone, F1 shortcuts, F5 dependency check. Fixed keys: Escape (clear filter, then selection), Ctrl+Q,
Ctrl+O import links, Ctrl+S export links, Delete, Space, and the standard edit keys.

Also present: a command palette (`ui/pages/command_palette.py`), a drop zone (`ui/window/controllers/dropzone.py`),
a tray icon with a tooltip for active and verifying counts, a menu bar (`controllers/pages.py`), a status bar.

## 2. Differences from the plan's proposed destinations

| Plan destination | Today | Note |
|------------------|-------|------|
| Overview | none | The first page is Download (paste, analyse, options). A summary landing page would be new. |
| Downloads | Queue | Same job; the name and the "Download" page for adding are different words for different things. Decide the final names once. |
| History | History | Exists. |
| Torrents | Torrents | Exists, and RSS feeds are managed from this page. |
| Feeds | inside Torrents | RSS feeds now also carry video and audio, so a torrent-only home no longer fits. Decide: own destination or a section. |
| Tools | Tools | Exists, grouped into Diagnostics, Cookie Profiles, Media and further sections of cards. |
| Settings | Settings | Exists, with tabs, a search box that marks matching tabs, per-tab reset buttons. |

The plan says a new destination should not be created for every small feature, and that the activity timeline belongs
in the selected download's detail view. Today that view is `ActivityDialog` (`ui/dialogs/activity_dialog.py`), opened
from the right-click menu.

## 3. Pages in detail

**Download (add and analyse).** Link box, media type, preset combo, folder, Download and related buttons, link cards
(`queue_view/lists_link_card.py`), playlist page (`ui/pages/playlist_page.py`), options panel with Simple and Advanced
modes (`ui/pages/options_panel.py`, `simple_panel.py`, `video_tab.py`), format dialog, advanced options dialog,
link info dialog. Decisions still asked by dialogs: large playlist, WebM thumbnail, dry run, free space, invalid folder
(roadmap item 24). "No links" and "still checking" are notices.

**Queue.** Card or row list with drag reorder, selection (click again or empty space clears it), a filter box (title,
URL, destination folder), Speed graph button, queue settings popover (parallelism, speed, presets), per-item menu (open
file, show in folder, retry with..., properties, activity, clean up partial files), import and export, undo for
cancelled items. Code: `queue_view/lists_queue_*.py`.

**Torrents.** Table with state, progress, size, rates, peers, scan mark; detail panel (`torrent_detail.py`) with
sequential mode, trackers, scan state; add dialogs and RSS feed dialogs (`torrent_dialogs.py`).

**History.** Paged list with search and filters (`queue_view/lists_history*.py`), card per entry, open, show in
folder, retry, remove. Measured at 50,000 entries (`benchmarks/benchmark_history.py`); keep as the regression guard.

**Tools.** Sections of `ToolCard`s: Diagnostics (Diagnostics Center, Statistics, Supported Sites), Cookie Profiles,
Media (Media Inspector, Metadata Editor, FFprobe, Duplicate File Finder, Clean Up Partial Files, Audio Processing,
Video Processing), and further sections for URL and site tools.

**Settings.** Categories built in `controllers/links.py` (`stable_id` per tab), with `SettingsNavigation` labels, a
search box, a dot on tabs that changed, and a reset button on Downloads, Network, Authentication and Privacy.
Appearance, Automation, General and Notifications have no reset (roadmap 22b).

## 4. Dialogs (`ui/dialogs/`)

activity, advanced options, audio processing, browser login, cookies, dependencies and sites, playlist, schedule,
storage, URL tools, format, link info, grabber, logins, media tools, onboarding (first-run tour and What's new), post
rules, queues, reach (pairing), setup, shortcuts, subscriptions, video processing. Each needs an owner phase in the
redesign (most belong to UI-3, UI-4 or UI-6).

## 5. Where settings live

Global defaults: Settings tabs and the options panel (stored through `options_values.py` and
`options_settings_io.py`; a headless stand-in is `SettingsPanel` in `queue_manager.py`). Per download: the Properties
dialog and "Retry with..." (cookie profile, proxy, new link). Some per-download choices are still made in global
Settings or the options panel because that was easier; the plan wants this separated in UI-6.

## 6. Findings to act on

1. The first page is an input form, not a summary. Decide whether an Overview adds value before building it.
2. The nav highlight. The selection pill is one shape drawn by `NavRailList.paintEvent` on the viewport (a rounded
   pill, with a gradient, a light band and an accent hairline), and the delegate draws nothing for the selected row on
   the rail. A render of the real window with Qt's offscreen platform on Linux (History selected, after the slide
   animation finished) shows a clean rounded pill with no rectangular shadow. So the oval-with-rectangle defect the
   owner saw on Windows is not reproduced here and is probably specific to Windows (native style, DPI, or the
   translucent glass effect). Trace it in UI-2 from a close screenshot of the real Windows window; do not change the
   drawing blind.
3. Names: "Download" (add page) versus "Queue" (the downloads) versus the plan's "Downloads". Pick words once.
4. Feeds are hidden inside Torrents although they now feed the normal queue.
5. Details of a download open in a dialog; an inspector pane is a new layout, not a restyle.
6. Decisions still asked by dialogs (item 24) should move into the Add flow in UI-3.
7. Sidebar styling is partly inline (`setStyleSheet` on the toggle button in `controllers/pages.py`); UI-1 should move
   such styles to theme tokens.
8. A component gallery already exists (`ui/toolkit/ui_gallery.py`); UI-1 extends it instead of starting a new one.

## 7. Regression baseline for the redesign

Before UI-2, record: the test files that build the main window and pages (`tests/test_ui_*.py`), the route list and
shortcut table in section 1, the History benchmark number, startup time to the first window, and one screenshot per
page in light and dark on Windows. Only the first four can be produced from the agent workspace; screenshots of the
real Windows window must come from the owner.

## 8. Decisions (owner, 2026-12-17)

- Destinations: Add, Downloads, Torrents, Feeds, History, Tools, Settings. No Overview; the Add page gets a compact
  "active now" strip.
- Details: a hideable side pane, hidden by default, only on wide windows, after the shell and Add flow.
- Density: one compact design, no setting.
- Reference colour preset: dark (light and dark both checked); other presets get automatic contrast checks only.

Open question from the colour decision: the app has six presets (obsidian, graphite, midnight, stone, expressive,
porcelain), each with light and dark palettes, and `expressive` is the default. "Dark preset" needs a name:
obsidian, graphite or midnight? Also note `ui_density` already exists as a setting (see `docs/DESIGN_SYSTEM.md`).
