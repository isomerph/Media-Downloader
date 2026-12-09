# Accessibility checklist

What is checked automatically, what was checked by hand, and what still needs a person with a screen reader.
Related: [UX_PLAN.md](UX_PLAN.md) item U13, ROADMAP item 10.

## Checked automatically (runs in the test suite)

| Check | Test |
|-------|------|
| Every control in the main window (all pages and popovers) and the Queues dialog has an accessible name | `tests/test_accessibility.py` |
| Text, muted text, accent, success, warning and error colours reach WCAG AA (4.5:1) on every surface, in all colour presets, light and dark; accent text on the accent colour too | `tests/test_theme_contrast.py` |
| No new hard-coded colours in the interface (baseline 47, may only go down) | `tests/test_theme_contrast.py` |
| Keyboard: every shortcut can be changed, conflicts are refused, cards open with Enter and Space | `tests/test_shortcuts.py`, `tests/test_ui_download_tools_pages.py` |
| Pages build with every string 40% longer and bracketed (pseudo-language), no clipped buttons | `tests/test_pseudo_locale.py` (run the app with `MDU_PSEUDO_LOCALE=1` to look yourself) |

Status glyphs next to colour, and reduced motion, exist in the app (see UX_PLAN "What already works") but have no dedicated test yet.

Result of the last contrast run: one failure was found and fixed (Porcelain muted text on the sidebar, 4.2:1, now 4.9:1).

## Checked by looking at screenshots (Linux, offscreen)

Six pages, light and dark, 1100 x 720 and 700 x 520, in `tests/screenshot_baselines/`. Findings:

| Page | Finding | State |
|------|---------|-------|
| Settings at 700 px | The right-hand page needs a horizontal scroll bar | open |
| All pages at 700 px | The rail collapses to icons; labels only appear as tooltips | by design, check with a screen reader |

## Not checked yet (needs a person and the real systems)

- NVDA and Windows Narrator on the six pages and the main dialogs (reading order, names, announcements of toasts).
- Windows high-contrast themes and forced colours.
- Text size at 200% on Windows (125%, 150% and 200% display scaling).
- Focus order in every dialog (the tab order is the creation order; nobody has walked it with a keyboard on Windows).
- Dark theme on Windows with Mica or acrylic (this needs Windows).

Failing items go in the issue tracker with the label `accessibility`.
