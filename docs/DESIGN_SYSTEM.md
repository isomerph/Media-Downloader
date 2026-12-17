# Design system (UI-1)

What the interface is built from. Everything here already exists in code; this page names it so new screens use it
instead of inventing styles. Part of the UI redesign track in [ROADMAP.md](../ROADMAP.md).

## Where it lives

| Piece | File |
|-------|------|
| Spacing, radii, type scale, elevation, motion durations | `src/core/theme/design_tokens.py` |
| Colour presets, contrast helper | `src/core/theme/presets.py` |
| Palettes (`light`, `dark`) and dynamic colour | `core/base.py` (`THEMES`), `src/core/theme/dynamic_color.py` |
| The application stylesheet (one function) | `src/ui/toolkit/theme.py` (`build_stylesheet`, `apply_density`) |
| Reduced motion, tweens | `src/ui/toolkit/motion.py` |
| Translucency and the "glass" strength | `src/ui/toolkit/glass.py` |
| Shared widgets | `src/ui/toolkit/kit*.py`, `surfaces.py`, `status_widgets.py`, `card_nav.py`, `sidebar_nav.py` |
| Component gallery (developer tool) | `src/ui/toolkit/ui_gallery.py` |

Rule: a colour, size or radius comes from a token. Style a widget by setting a **property** the stylesheet already
knows (`role`, `variant`), not with `setStyleSheet` on the widget. Dynamic exceptions (a status colour computed at
run time) read the palette through `ui_kit.palette()`.

## Tokens

- **Spacing (4-pt grid):** xxs 2, xs 4, sm 8, md 12, lg 16, xl 24, xxl 32, huge 48.
- **Radii:** xs 4, sm 8, md 12, lg 16, xl 28 (dialogs, sheets), pill. A Qt stylesheet does not clamp a huge radius, so
  pills use `QSS_PILL` per control (button 16, icon 14, chip 8, tab 14, nav 16) and custom painters use height / 2.
- **Type (points):** display small 27, headline 21, title large 16.5, title medium 12, body large 11.5, body 10.5,
  label large 10.5 (semi-bold), label medium 9 (semi-bold). The four legacy keys (caption 9, body 10.5, title 12,
  header 22) scale with the font-size setting. Labels pick a style with `setProperty("role", ...)`: `muted`,
  `caption`, `subtitle`, `header`, `title`, `displaySmall`, `headline`, `titleLarge`, `bodyLarge`, `label`, `mono`,
  `chip`, `emptyIcon`, `emptyTitle`.
- **Elevation:** levels 0 to 3 as (blur, y offset, alpha). Use on containers, dialogs and popovers, never on every row
  of a long list. In dark palettes lift the surface tone instead (`surface_container_*`).
- **Motion:** instant 0, fast 100, standard 200, emphasized 350, spring 450 ms. Everything honours reduced motion.
- **Surfaces (low to high):** `bg`, `surface`, `surface_container_lowest` to `surface_container_highest`,
  `surface_dim`, `surface_bright`; popovers and dialogs use the elevated levels.
- **Semantic colours:** `accent`/`primary`, `success`, `warning`, `danger`/`error`, `muted`, each with an `on_*`
  partner. Status is never colour alone: pair it with text or an icon.

## Colour presets

Six presets: obsidian, graphite, midnight, stone, expressive (the default) and porcelain, each with light and dark
palettes. `tests/test_theme_contrast.py` checks WCAG AA for text, accent and status colours on every surface of every
preset, and caps the number of hard-coded colours in the interface. The reference for visual review is the dark
palette of the owner's chosen preset (see the open question in `docs/UI_AUDIT.md`).

## Controls

- **Buttons** (`QPushButton`, `QToolButton`) use `variant`: `accent` (the one primary action on a screen), `tonal`
  (secondary), `text` (quiet), `icon` (icon only, needs a tooltip and an accessible name), `danger` (destructive).
  Each has hover, focus and disabled states in the stylesheet. One `accent` button per screen.
- **Focus:** every interactive control shows a visible focus ring from the stylesheet. Custom widgets must draw one
  (the rail does it for keyboard focus only).
- **Navigation rail:** `NavRailList` draws one sliding pill; the delegate draws the row content.
- **Cards:** `QFrame[queueCard]`, tool cards (`#toolCard`), link cards. The queue should move to compact rows in UI-4;
  cards stay for tools and link results.
- **Feedback patterns:** inline notices, status bar messages, tray notices (throttled), empty states (`emptyIcon`,
  `emptyTitle`), toasts through the status bar. Undo is offered for cancelled items.

## Density

`ui_density` (`comfortable` or `compact`) already exists as a setting and `apply_density` shrinks padding by 30 percent.
The owner's decision is one compact design with no density setting. Removing the setting is a separate, small change
in UI-7 (it would also need a settings migration); until then both values work.

## Gaps for UI-2 onwards

1. Page headers have no shared widget yet; each page builds its own title row.
2. The component gallery shows widgets but not every variant side by side in both palettes; add a "variants" section
   before UI-2 screens are migrated.
3. No documented rule for empty, loading and error states beyond the existing label roles.
4. Remaining inline styles (about 16 `setStyleSheet` calls: the history card chips, browser login, command palette
   status, a few transparent-background fixes) should move to properties as those screens are migrated.
