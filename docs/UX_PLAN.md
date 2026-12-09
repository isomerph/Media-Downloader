# UI and UX plan

What to improve in the interface, in priority order. The first group comes from looking at the real window (screenshots
in [ux-audit/](ux-audit/)); the rest are known gaps from [ROADMAP.md](../ROADMAP.md) (items 9, 10 and 47) and ideas that
make the app simpler for new users while keeping the advanced controls. Related: [FEATURE_PLAN.md](FEATURE_PLAN.md) and
[UPGRADE_PLAN.md](UPGRADE_PLAN.md).

Effort: S = days · M = 1-2 weeks · L = several weeks.
Rule for every item: it ships with a before/after screenshot in `docs/ux-audit/` and a test where behaviour changes;
visual-only changes also get a note in `Changelog.md`.

## How this was checked, and its limits

I rendered the main window offscreen (Qt, Linux, 1100 x 720, light theme, reduced motion) and looked at each page:
Download, Queue, Torrents, History, Tools and Settings. That is evidence, not a full audit. **Not covered yet:** dark
theme, the other colour presets, 125-200% display scaling, narrow windows, Windows rendering (blur, fonts, title bar),
dialogs, and the first-run tour. Item U8 covers those. In the screenshots the left rail highlights "Download" on every
page because my script switched pages without going through the rail; that is not a bug in the app. The two history
rows are sample data from the test environment.

## What already works (keep it)

- Simple / Advanced switch on the Download page (Simple is the default), Settings search, command palette (Ctrl+K), a
  keyboard-shortcut list under Settings > General, reduced-motion and colour-blind-safe status glyphs.
- A good empty state on the Queue page ("Your queue is empty", with what to do next).
- The rail with icons, the "Paste link" button on every page, filter chips on the Torrents page, cards or table views
  for queue and history.

## Findings from the screenshots

| Page | What I saw | Why it matters | Fix (item) |
|------|------------|----------------|------------|
| Queue | Four rows of controls before the list: Parallel, Site limit, Speed limit, folder and bin icons, "Start at" with raw hint text, two notification checkboxes, icon-only pause/resume/cancel, More, Cards/Table, then a Filter row. The list starts about 330 px down. | Everyday actions (pause, filter) are buried among rarely changed settings; the icon-only buttons have no visible label. | U1 |
| Torrents | Ten buttons of equal weight in two rows (Add, Create, Resume, Pause, Stop seeding, Force start, Remove, Recheck, Alt speed, RSS, Settings) with no primary action. The empty list shows only a table header; the details pane says "Select a torrent". | A new user cannot tell where to start. Compare the Queue page's empty state. | U2 |
| History | Four rows of filters (search, status and website, type/date/length/tag/favourites, watch later/saved searches) above two items. Header buttons ("Download again", "More") look active with nothing selected. | The list is pushed down by filters most people never use at once. | U3 |
| Settings | Eight or more tabs that overflow with scroll arrows; the page title "Settings" and the tab "General" and then another "General" heading repeat. | Tabs that scroll hide sections; the repeated heading wastes space. | U4 |
| Download | The same hint appears twice (placeholder and a line under the box). The Download button looks disabled with no reason given. Package name and Private download sit in the bottom bar even in Simple mode. "Add links" and "Save location" use the old boxed-caption style, while Tools and History use card headers. | Simple mode should show only what a first download needs. Mixed styles look unfinished. | U5 |
| Tools | Cards have different widths and wrap raggedly; every card has its own "Open" button. | The whole card should be the target; a regular grid is easier to scan. | U6 |
| All | Icon-only buttons appear on several pages (queue top row, history rows). | Needs tooltips and accessible names; the automatic naming pass may already cover names but not visible labels. | U1, U13 |

## Priority 1: fix what the audit found

| # | Change | Effort | Done when |
|---|--------|--------|-----------|
| U1 | **Queue page: put the list first.** Keep one toolbar row: labelled Pause all, Resume all, Cancel, "More", Filter box, Cards/Table. Move Parallel, Site limit, Speed limit, Start at and the two notification options into a "Queue settings" popover (one button with a summary, e.g. "2 at a time · unlimited"). Replace the raw "HH:MM (optional)..." text with a tooltip. Add text or tooltips to every icon-only button. | M | The first card is visible within 140 px of the page top at 720 px height; every button has a name for screen readers; same settings still reachable in two clicks. |
| U2 | **Torrents page: one primary action and a real empty state.** "Add torrent" is the filled button; Resume, Pause, Remove and Force start stay visible and are disabled until something is selected; Create, Recheck, Stop seeding, Alt speed, RSS and Settings go into a "More" menu. Empty list shows an icon, "No torrents yet", and buttons "Add magnet link" and "Open .torrent file", plus the drop hint. | M | Screenshot shows at most five visible buttons; empty state matches the Queue page's style. |
| U3 | **History: search plus a Filters button.** Search stays; a "Filters" button opens a panel (status, website, type, date, length, tag, favourites, watch later, saved searches). Active filters show as removable chips under the search. Header buttons are disabled with no selection and say what they act on ("Download again (2)"). | M | List starts within 150 px; any filter reachable in two clicks; chips clear individually. |
| U4 | **Settings: category list on the left, one heading.** Replace overflowing tabs with a vertical list (General, Downloads, Network, Authentication, Appearance, Automation, Notifications, Privacy, ...). Show the category once. Add "Reset this group" and show a dot on groups changed from the defaults. Settings search keeps working and jumps to the right group and highlights the control. | M | No scroll arrows at 1100 px or 700 px width; search result highlights the control. |
| U5 | **Download page: simpler Simple mode.** Remove the duplicate hint. Disabled Download button gets the reason ("Add a link to start") as its label or tooltip. In Simple mode, move Package name into "More options" (it appears automatically when more than one link is pasted); Private download stays. Use the same card-header style as Tools and History in place of boxed captions. | S-M | Simple mode shows: link box, Download as, quality summary, save location, Download. Everything else is under one "More options" row. |
| U6 | **Tools page: uniform grid.** Fixed card width (two or three columns by window width), whole card clickable, keyboard focus ring on the card. Group order by how often people use them: Diagnostics, Authentication, then the rest. | S | All cards the same size; Enter on a focused card opens it. |
| U7 | **Link card inline on the Download page.** When a link is pasted, show the preview (title, thumbnail, duration, detected type chip: video, playlist, file, torrent) and the quality summary below the box, and show errors there with a "Fix" button (use cookies, try file download) instead of a dialog. (Part of this exists in the link card; check what is shown today first.) | M | A pasted link shows a preview within two seconds, or a clear reason and one suggested fix. |

## Priority 2: consistency, comfort and trust

| # | Change | Effort | Done when |
|---|--------|--------|-----------|
| U8 | **Finish the redesign (ROADMAP item 47).** Review every page in dark theme and in all colour presets; add the motion pass (hover, press, page change, list insert and remove; all off with reduced motion); Windows pass (Mica or acrylic where available with a solid fallback, title bar colours, DPI at 125%, 150%, 200%); dialogs and the first-run tour get the same card style. Update the "Next:" list in the ROADMAP row, which is out of date. | L | Screenshot set for light and dark at three sizes is reviewed and attached; no hard-coded colours outside the design tokens (add a lint check). |
| U9 | **Actionable notifications and undo.** Finished toast: "Open file", "Show in folder". Several finishes in a short time group into "5 downloads finished". Removing or cancelling a queue item shows "Undo" for ten seconds (history clearing already has Undo). | M | Undo restores the item with its options; grouped toast respects the "only notify once" setting. |
| U10 | **Language readiness (engineering side of FEATURE_PLAN F19).** Even while translations are on hold: no sentences built by joining pieces, plural forms through one helper, locale-aware dates, sizes and numbers, a pseudo-language test (`xx`: wraps every string in brackets and lengthens it by 40%) that shows clipped text, and an RTL screenshot review. | M | Pseudo-language run produces no clipped or overlapping text on the six main pages. |
| U11 | **Errors in plain words with one suggested fix on the card.** Map the common failures (login needed, link expired, no space, blocked by site rule, network, scanner) to a one-line reason and a button. Links to the per-download report (FEATURE_PLAN F10) for details. | M | The ten most common failures each have text, a fix button and a test. |
| U12 | **Keyboard: customisable shortcuts and palette extras.** Today about nine shortcuts exist. Let users rebind them (Settings > General > Keyboard shortcuts), show shortcuts next to menu entries and in the palette, and have the palette list recent actions first. | S-M | Conflicts are refused with a message; the list is saved in settings and exported with them. |
| U13 | **Accessibility pass to completion (ROADMAP item 10).** Test with NVDA and Windows Narrator on the six pages and the main dialogs; focus order tests; visible focus ring on every control; text scale to 200% without clipping; contrast check of all presets in light and dark against WCAG AA with the colour validator; no information by colour alone (status glyphs already help). | M | A checklist in `docs/ACCESSIBILITY.md` with the result per page; failing items opened as issues. |

## Priority 3: scale, reach and guardrails

| # | Change | Effort | Done when |
|---|--------|--------|-----------|
| U14 | **Large queue and history.** Measure with 2,000 queue items and 50,000 history rows: scrolling, filter typing, startup. If slow: virtualise the card list (only build visible cards), throttle progress updates to about 4 per second, load thumbnails lazily with a placeholder. | M | Typing in Filter stays under 100 ms with 2,000 items; numbers recorded in the benchmark table (FEATURE_PLAN F9). |
| U15 | **Web console on a phone.** Single column, large touch targets, same states and empty messages as the window, dark theme follows the system. | M | Usable at 360 px width; adding a link and pausing an item need no zoom. |
| U16 | **Screenshot gate.** Turn the script used for this audit into `tests/screenshots.py`: render each page in light and dark at 1100 x 720 and 700 x 520, compare against stored baselines with a tolerance, and attach the images to the CI run (informational first, blocking after two clean weeks). Include the UI gallery page. | M | A visual change shows up in CI as an image diff; baselines are updated in the same commit as the intended change. |
| U17 | **Help where it is needed.** A "?" next to advanced controls opens the matching section of USAGE.md; the first-run tour can be replayed from Help; an "Explain this setting" line under rarely understood options (site limit, request pacing, proxy rotation). | S-M | Every Advanced-only control has a one-line explanation or link. |

## Suggested order

1. U1, U2, U3 (the three busiest pages), then U4 and U5.
2. U6, U7.
3. U16 (so later visual work is reviewed as images), then U8.
4. U9, U11, U12.
5. U13, U10, U14, U15, U17.

## Decisions needed from you

| # | Question | My default if you do not answer |
|---|----------|----------------------------------|
| E1 | Queue settings in a popover (U1): OK to hide Parallel, Site limit and Speed limit behind one button? | yes, with a summary on the button |
| E2 | Settings as a left list (U4) instead of tabs: OK? | yes |
| E3 | Should Simple mode hide Package name and Private download behind "More options" (U5)? | hide Package name, keep Private |
| E4 | Is the screenshot gate allowed to block merges once it is stable (U16)? | informational only |

## Progress

Audit done (screenshots in `docs/ux-audit/`; the `*-after.png` files show the result of U1-U7).

| # | Status | What changed, and what differs from the plan |
|---|--------|-----------------------------------------------|
| U1 | done | Queue list now starts about 125 px below the page top (was about 330). One toolbar: labelled Pause all, Resume all, Cancel all, More, Queue settings, Filter, Cards/Table. Parallel, Site limit, Speed limit, Start at, Queues and both notification options sit in a popover; its button shows a summary such as "Queue settings: 2 at a time · Unlimited". |
| U2 | done | "Add torrent" is the filled button; Resume, Pause and Remove act on the selection and stay disabled without one. Force start moved into More (the plan listed it twice, as visible and as at most five buttons). Empty state with "Add magnet link" and "Open .torrent file". |
| U3 | done | Search plus a Filters button (shows the active count); removable chips; "Download again (n)" disabled with no selection. |
| U4 | partly | Category list on the left, no scroll arrows, search still marks categories. A dot marks a category changed from the defaults. **Not done: "Reset this group".** Many controls write their value only when the app closes, so resetting saved values would be overwritten by the controls; it needs each page to load values back into its controls first. |
| U5 | done | One hint (the placeholder), Download button tooltip gives the reason, Package name hidden in Simple mode until two or more links, same card heading as Tools and History. No separate "More options" row: the Simple/Advanced switch already does that job. |
| U6 | done | All cards 270 x 120, whole card clickable, Tab/Enter/Space work, focus ring. The per-card Open buttons are gone. Section order was already Diagnostics, Authentication, Media. |
| U7 | partly | The link card already showed preview, quality chip, error text and a fix button; it now also shows a Video / Playlist / File chip. Not done: a "try as file download" fix, and torrent links still use their own button. |

Tests: `test_ui_queue_page.py`, `test_ui_history_page.py`, `test_ui_settings_nav.py`, `test_ui_download_tools_pages.py`, and new cases in `test_torrents.py`.

### U8-U17 (second pass)

| # | Status | What changed, and what is not done |
|---|--------|-------------------------------------|
| U8 | partly | Added the checks: contrast of every preset on every surface and a ceiling on hard-coded colours (47, may only go down). Fixed Porcelain muted text (4.2 to 4.9). Light and dark screenshots of all six pages at two sizes are in `tests/screenshot_baselines/`; found that Settings needs a horizontal scroll at 700 px. **Not done:** the motion pass, the Windows pass (Mica/acrylic, title bar, 125-200% scaling), dialogs and the first-run tour in the new card style, the other colour presets by eye, and updating the ROADMAP "Next:" row. These need Windows or a longer design pass. |
| U9 | partly | The finished-download toast now has "Show in folder" and "Open file", and several finishes within 8 seconds become one "N downloads finished" message (with "Show in Queue"). Undo for removing a queue item already existed. **Not done:** undo for cancel (a cancelled item stays in the list and can be retried, so nothing is lost). The grouped toast follows the existing "only notify once" setting because it replaces the per-item toast only while the window is visible. |
| U10 | partly | Pseudo-language (`MDU_PSEUDO_LOCALE=1`), one `plural()` helper, a test that builds the pages with it and looks for clipped buttons. **Not done:** replacing sentences built by joining pieces (about 2,800 strings go through `tr()`; the joins have not been counted), locale-aware dates and numbers, and the right-to-left review. |
| U11 | done | Network, timeout, rate-limit, proxy and stalled failures offer "Test network and proxy"; region, unavailable and unsupported offer "Open page in browser"; more geo-block wordings are recognised. A test covers eleven common failures. The per-download report (F10) is not built, so there is no link to it yet. |
| U12 | done | Settings > General > Keyboard shortcuts opens an editor for 13 actions (including Ctrl+1..6 page switching); conflicts with another action or a fixed key are refused with the name of what uses it; changes are saved in settings and travel with exported settings; the palette shows the current keys. The palette already listed recent commands first. |
| U13 | partly | See `docs/ACCESSIBILITY.md`. Contrast and naming are automatic. **Not done:** NVDA / Narrator, 200% text, Windows high contrast. |
| U14 | done | Measured: History with 2,000 rows took about 5 s per refresh; now cards load 100 at a time with "Show more" and the table is built only when shown (20,000 rows: about 165 ms). **Not measured:** the queue with 2,000 items and 50,000 history rows, and the card list virtualisation the plan mentions. |
| U15 | partly | The web console already had a phone layout and followed the system theme; added 44 px touch targets and 16 px inputs below 600 px. **Not done:** a check on a real phone at 360 px. |
| U16 | done | `tests/screenshots.py` renders the six pages in light and dark at two sizes and compares with stored baselines; a CI step uploads the images (informational, never blocks). `--update` replaces baselines, `--strict` makes it blocking (decision E4). The UI gallery page is not included yet. |
| U17 | partly | A "?" next to Parallel, Site limit, Speed limit, Request pacing and Proxy opens the matching section in the user guide (new "Settings explained" section); Help > Replay the first-run tour and Help > User guide. **Not done:** a "?" on every advanced-only control. The replayed tour is a preview; it does not change settings. |
