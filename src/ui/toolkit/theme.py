"""Visual design system: tokens (spacing, radii, type) and the application-wide (split out of kit.py)."""

import atexit
import re
import shutil
import tempfile
from pathlib import Path

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
import ui.toolkit.fonts as fonts
from core.base import FONT_PT, QSS_PILL, RADIUS, THEMES, TYPE_SCALE
from ui.toolkit.kit_input import (  # noqa: F401  (re-exported: other modules use these through kit)
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)

# ============================================================================
# theme - Visual design system: tokens (spacing, radii, type) and the application-wide
# ============================================================================

# L20: use a per-run, per-user temp directory. The old path
# (gettempdir() / "media_downloader_ultra_theme") was predictable and
# shared between users on multi-seat systems, so another local user
# could pre-create it and plant SVG assets that the stylesheet would
# then load — control-image subversion without code execution, but
# still an attack surface. mkdtemp() creates a unique 0o700 directory
# per run; atexit cleans it up on clean exit (a crash leaves it in
# TMPDIR, where the OS's own cleanup handles it).
_ASSET_ROOT = Path(tempfile.mkdtemp(prefix="mdu_theme_"))
atexit.register(shutil.rmtree, str(_ASSET_ROOT), ignore_errors=True)


def _font_family() -> str:
    # Qt/Fontconfig falls back through this list on whatever platform
    # is running. Windows, macOS, and the three common Linux defaults
    # (Ubuntu, Cantarell, DejaVu) are all covered before falling back
    # to the font-agnostic `sans-serif`.
    # Bundled Inter first (same look on every OS), then the old system stack.
    return fonts.ui_font_stack()


def _mix(foreground: str, background: str, amount: float) -> str:
    """Blend two #RRGGBB colours; amount is the share of `foreground`."""
    f = [int(foreground[i : i + 2], 16) for i in (1, 3, 5)]
    b = [int(background[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(fc * amount + bc * (1 - amount)):02X}" for fc, bc in zip(f, b, strict=False))


def level_colors(theme_name: str) -> dict:
    """{level: (background, accent, text)} for banners and toasts."""
    t = THEMES[theme_name]
    return {
        "info": (t["secondary_container"], t["accent"], t["on_secondary_container"]),
        "success": (_mix(t["success"], t["bg"], 0.16), t["success"], t["fg"]),
        "warning": (_mix(t["warning"], t["bg"], 0.18), t["warning"], t["fg"]),
        "error": (_mix(t["danger"], t["bg"], 0.16), t["danger"], t["fg"]),
    }


# --- Generated control images ---------------------------------------------
# Qt style sheets can only draw dropdown arrows, check boxes and radio
# buttons from image files, so write small SVGs for the active palette.


def _svg(body: str, size: int = 18) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 {size} {size}">{body}</svg>'
    )


def _write_assets(theme_name: str) -> dict:
    t = THEMES[theme_name]
    folder = _ASSET_ROOT / theme_name
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    def chevron(path: str, color: str) -> str:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
            f'fill="none" stroke="{color}" stroke-width="2.5" stroke-linecap="round" '
            f'stroke-linejoin="round"><path d="{path}"/></svg>'
        )

    def tick(color: str) -> str:
        return (
            f'<path d="M5 9.4l2.7 2.7L13 6.6" fill="none" stroke="{color}" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
        )

    def box(fill: str, stroke: str, marked: bool, mark: str) -> str:
        shape = (
            f'<rect x="1" y="1" width="16" height="16" rx="5" fill="{fill}"/>'
            if marked
            else f'<rect x="1.5" y="1.5" width="15" height="15" rx="4.5" fill="none" stroke="{stroke}" stroke-width="1.5"/>'
        )
        return _svg(shape + (tick(mark) if marked else ""))

    def radio(color: str, marked: bool) -> str:
        ring = f'<circle cx="9" cy="9" r="7.5" fill="none" stroke="{color}" stroke-width="{1.8 if marked else 1.5}"/>'
        return _svg(ring + (f'<circle cx="9" cy="9" r="4" fill="{color}"/>' if marked else ""))

    files = {
        "chevron-down": chevron("m6 9 6 6 6-6", t["muted"]),
        "chevron-up": chevron("m18 15-6-6-6 6", t["muted"]),
        "check-off": box("", t["muted"], False, ""),
        "check-on": box(t["accent"], "", True, t["accent_fg"]),
        "check-off-disabled": box("", t["border"], False, ""),
        "check-on-disabled": box(t["border"], "", True, t["bg"]),
        "radio-off": radio(t["muted"], False),
        "radio-on": radio(t["accent"], True),
        "radio-off-disabled": radio(t["border"], False),
        "radio-on-disabled": radio(t["border"], True),
    }
    urls = {}
    for name, markup in files.items():
        path = folder / f"{name}.svg"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != markup:
                path.write_text(markup, encoding="utf-8")
        except OSError:
            pass  # unwritable temp dir: controls fall back to Qt's native look
        urls[name] = f'url("{path.as_posix()}")'
    return urls


COMPACT_PADDING_SCALE = 0.7


def apply_density(qss: str, density: str) -> str:
    """ "compact" shrinks every ``padding: ...`` shorthand by 30% so lists
    and forms fit more rows. Longhand rules (``padding-right`` reserved for
    dropdown arrows) are left alone. Any other value returns ``qss``
    unchanged."""
    if density != "compact":
        return qss

    def shrink(match):
        values = re.sub(
            r"(\d+)px",
            lambda m: f"{max(1, round(int(m.group(1)) * COMPACT_PADDING_SCALE))}px",
            match.group(2),
        )
        return f"{match.group(1)}padding: {values};"

    return re.sub(r"(?m)^(\s*)padding:\s*([^;]+);", shrink, qss)


def build_stylesheet(theme_name: str, font_scale: float = 1.0) -> str:
    t = THEMES[theme_name]
    font = _font_family()
    a = _write_assets(theme_name)
    lv = level_colors(theme_name)
    rs, rm, rl = RADIUS["sm"], RADIUS["md"], RADIUS["lg"]
    rb, ric, rc, rt, rn = (
        QSS_PILL[k] for k in ("button", "icon", "chip", "tab", "nav")
    )  # pill radii (Qt won't clamp 999px)
    # Softer hairline for card / list / menu borders: structure comes from
    # surface tones, the border only hints at the edge.
    soft = _mix(t["border"], t["bg"], 0.55)
    mono = fonts.mono_font_stack()
    # Item 13: font-size scaling. When the scale is exactly 1.0 the
    # raw FONT_PT dict is used verbatim, so the generated QSS is
    # byte-identical to what it was before this feature existed -
    # existing golden-file / snapshot style tests stay stable.
    # Fractional values round to 2 decimal places, which is more than
    # enough precision for pt sizes in a QSS sheet.
    if font_scale == 1.0:
        pt = FONT_PT
    else:
        pt = {k: round(v * font_scale, 2) for k, v in FONT_PT.items()}
    # Material 3 type scale for the new text roles, scaled by the same setting.
    ts = {k: (round(size * font_scale, 2), weight) for k, (size, weight) in TYPE_SCALE.items()}

    def level_rules(kind: str) -> str:
        return "\n".join(
            f'QFrame[{kind}="true"][level="{name}"] {{ background: {bg}; border: 1px solid {bg}; '
            f"border-left: 4px solid {accent}; }}\n"
            f'QFrame[{kind}="true"][level="{name}"] QLabel {{ color: {text}; }}'
            for name, (bg, accent, text) in lv.items()
        )

    return f"""
    * {{
        font-family: {font};
        font-size: {pt["body"]}pt;
        color: {t["fg"]};
    }}

    /* ---- Surfaces ---------------------------------------------------- */
    QMainWindow, QDialog, QMessageBox, QWidget#pageRoot {{
        background: {t["bg"]};
    }}
    QScrollArea {{
        background: {t["bg"]};
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}

    QFrame[card="true"] {{
        background: {t["surface_container_low"]};
        border: 1px solid {soft};
        border-radius: {rl}px;
    }}
    QFrame[card="true"][interactive="true"]:hover {{
        border: 1px solid {t["accent"]};
    }}
    QFrame[card="true"][selected="true"] {{
        background: {t["container"]};
        border: 1px solid {t["accent"]};
    }}
    QFrame[card="true"][elevated="true"] {{
        border: 1px solid transparent;
    }}
    QFrame[card="true"] QLabel, QFrame[banner="true"] QLabel, QFrame[toast="true"] QLabel {{
        background: transparent;
    }}

    QFrame[banner="true"] {{
        border-radius: {rm}px;
    }}
    {level_rules("banner")}
    QFrame[toast="true"] {{
        border-radius: {rm}px;
    }}
    {level_rules("toast")}

    /* ---- Text -------------------------------------------------------- */
    QLabel {{
        background: transparent;
        color: {t["fg"]};
    }}
    QLabel[role="muted"] {{
        color: {t["muted"]};
        font-size: {pt["caption"]}pt;
    }}
    QLabel[role="caption"] {{
        color: {t["muted"]};
        font-size: {pt["caption"]}pt;
    }}
    QLabel[role="subtitle"] {{
        color: {t["muted"]};
        font-size: {pt["body"]}pt;
    }}
    QLabel[role="header"] {{
        font-size: {pt["header"]}pt;
        font-weight: 700;
    }}
    QLabel[role="title"] {{
        font-size: {pt["title"]}pt;
        font-weight: 600;
    }}
    QLabel[role="displaySmall"] {{
        font-size: {ts["display_small"][0]}pt;
        font-weight: {ts["display_small"][1]};
    }}
    QLabel[role="headline"] {{
        font-size: {ts["headline_medium"][0]}pt;
        font-weight: {ts["headline_medium"][1]};
    }}
    QLabel[role="titleLarge"] {{
        font-size: {ts["title_large"][0]}pt;
        font-weight: {ts["title_large"][1]};
    }}
    QLabel[role="bodyLarge"] {{
        font-size: {ts["body_large"][0]}pt;
        font-weight: {ts["body_large"][1]};
    }}
    QLabel[role="label"] {{
        font-size: {ts["label_medium"][0]}pt;
        font-weight: {ts["label_medium"][1]};
        color: {t["muted"]};
    }}
    QLabel[role="mono"] {{
        font-family: {mono};
    }}
    QLabel[role="chip"] {{
        background: {t["secondary_container"]};
        color: {t["on_secondary_container"]};
        border-radius: {rc}px;
        padding: 3px 10px;
        font-weight: 600;
        font-size: {pt["caption"]}pt;
    }}
    QLabel[role="emptyIcon"] {{
        color: {t["muted"]};
        font-size: 28pt;
    }}
    QLabel[role="emptyTitle"] {{
        font-size: {pt["title"] + 2}pt;
        font-weight: 600;
    }}
    QLabel[role="linkThumb"] {{
        background: {t["surface_high"]};
        border: 1px solid {t["border"]};
        border-radius: {rs}px;
    }}

    /* ---- Group boxes ------------------------------------------------- */
    QGroupBox {{
        background: {t["surface_container_low"]};
        border: 1px solid {soft};
        border-radius: {rl}px;
        margin-top: 30px;
        padding: 16px 14px 14px 14px;
        font-weight: 600;
    }}
    QGroupBox#toolCard {{ margin-top: 0; padding-top: 14px; }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 2px;
        padding: 0 0 8px 0;
        color: {t["fg"]};
        font-size: {pt["title"]}pt;
        font-weight: 700;
    }}

    /* ---- Buttons ----------------------------------------------------- */
    QPushButton, QToolButton {{
        background: {t["surface_container_high"]};
        color: {t["fg"]};
        border: 1px solid {soft};
        border-radius: {rb}px;
        padding: 8px 16px;
        min-height: 18px;       /* Qt draws square corners when the radius exceeds half the height */
        font-weight: 600;
    }}
    QPushButton:hover, QToolButton:hover {{
        background: {t["secondary_container"]};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background: {t["container"]};
    }}
    QPushButton:disabled, QToolButton:disabled {{
        background: {t["surface"]};
        color: {t["muted"]};
        border: 1px solid {t["border"]};
    }}
    QPushButton:focus, QToolButton:focus {{
        outline: none;
        border: 1px solid {t["accent"]};
    }}
    QToolButton[popupMode="1"], QToolButton[popupMode="2"] {{
        padding-right: 28px;
    }}
    QToolButton::menu-indicator {{
        image: {a["chevron-down"]};
        subcontrol-origin: padding;
        subcontrol-position: center right;
        right: 9px;
        width: 14px;
        height: 14px;
    }}

    QPushButton[variant="accent"] {{
        background: {t["accent"]};
        color: {t["accent_fg"]};
        border: 1px solid {t["accent"]};
        padding: 10px 22px;
        font-size: {pt["body"]}pt;
        font-weight: 700;
    }}
    QPushButton[variant="accent"]:hover {{
        background: {t["accent_hover"]};
        border: 1px solid {t["accent_hover"]};
    }}
    QPushButton[variant="accent"]:focus {{
        border: 1px solid {t["fg"]};
    }}
    QPushButton[variant="accent"]:disabled {{
        background: {t["surface_high"]};
        color: {t["muted"]};
        border: 1px solid {t["surface_high"]};
    }}

    QPushButton[variant="tonal"], QToolButton[variant="tonal"] {{
        background: {t["secondary_container"]};
        color: {t["on_secondary_container"]};
        border: 1px solid {t["secondary_container"]};
        padding: 9px 18px;
    }}
    QPushButton[variant="tonal"]:hover, QToolButton[variant="tonal"]:hover {{
        background: {t["container"]};
        border: 1px solid {t["container"]};
    }}

    QPushButton[variant="danger"] {{
        background: {t["danger"]};
        color: {t["bg"]};
        border: 1px solid {t["danger"]};
    }}
    QPushButton[variant="danger"]:hover {{
        background: {t["danger_hover"]};
        border: 1px solid {t["danger_hover"]};
    }}

    QPushButton[variant="text"], QToolButton[variant="text"] {{
        background: transparent;
        color: {t["accent"]};
        border: 1px solid transparent;
        padding: 7px 12px;
    }}
    QPushButton[variant="text"]:hover, QToolButton[variant="text"]:hover {{
        background: {t["secondary_container"]};
    }}
    QPushButton[variant="text"]:focus, QToolButton[variant="text"]:focus {{
        border: 1px solid {t["accent"]};
    }}

    QPushButton[variant="icon"], QToolButton[variant="icon"] {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {ric}px;
        padding: 7px;
    }}
    QPushButton[variant="icon"]:hover, QToolButton[variant="icon"]:hover {{
        background: {t["secondary_container"]};
    }}
    QPushButton[variant="icon"]:focus, QToolButton[variant="icon"]:focus {{
        border: 1px solid {t["accent"]};
    }}

    /* ---- Inputs ------------------------------------------------------ */
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QAbstractSpinBox {{
        background: {t["surface_container_highest"]};
        color: {t["fg"]};
        border: 1px solid {soft};
        border-radius: {rm}px;
        padding: 7px 11px;
        selection-background-color: {t["container"]};
        selection-color: {t["on_container"]};
    }}
    QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {{
        border: 1px solid {t["muted"]};
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
        border: 2px solid {t["accent"]};
        padding: 6px 10px;
    }}
    QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{
        background: {t["surface"]};
        color: {t["muted"]};
    }}

    /* Invalid input state: any QLineEdit the widget marks with
       setProperty("invalid", True) gets a red border. Used by the
       custom-speed field (queue_widget) when its text can't be parsed,
       so the user sees the problem while it's still editable rather
       than discovering it silently did nothing. Padding is kept the
       same as the valid state so toggling the property doesn't shift
       the field's contents by a pixel. */
    QLineEdit[invalid="true"] {{
        border: 1px solid {t["danger"]};
    }}
    QLineEdit[invalid="true"]:focus {{
        border: 2px solid {t["danger"]};
        padding: 6px 10px;
    }}    

    QComboBox {{
        padding-right: 30px;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        border: none;
        width: 28px;
    }}
    QComboBox::down-arrow {{
        image: {a["chevron-down"]};
        width: 14px;
        height: 14px;
    }}
    QComboBox QAbstractItemView {{
        background: {t["surface"]};
        color: {t["fg"]};
        border: 1px solid {t["border"]};
        padding: 4px;
        selection-background-color: {t["container"]};
        selection-color: {t["on_container"]};
        outline: none;
    }}
    QComboBox QAbstractItemView::item {{
        padding: 6px 10px;
        min-height: 22px;
        border-radius: {rs}px;
    }}

    QSpinBox, QAbstractSpinBox {{
        padding-right: 26px;
    }}
    QAbstractSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 24px;
        border: none;
        background: transparent;
        margin: 2px 2px 0 0;
    }}
    QAbstractSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 24px;
        border: none;
        background: transparent;
        margin: 0 2px 2px 0;
    }}
    QAbstractSpinBox::up-arrow {{
        image: {a["chevron-up"]};
        width: 11px;
        height: 11px;
    }}
    QAbstractSpinBox::down-arrow {{
        image: {a["chevron-down"]};
        width: 11px;
        height: 11px;
    }}

    QCheckBox, QRadioButton {{
        background: transparent;
        spacing: 9px;
        padding: 4px 2px;
    }}
    QCheckBox:disabled, QRadioButton:disabled {{
        color: {t["muted"]};
    }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 18px;
        height: 18px;
    }}
    QCheckBox::indicator:unchecked {{ image: {a["check-off"]}; }}
    QCheckBox::indicator:checked {{ image: {a["check-on"]}; }}
    QCheckBox::indicator:unchecked:disabled {{ image: {a["check-off-disabled"]}; }}
    QCheckBox::indicator:checked:disabled {{ image: {a["check-on-disabled"]}; }}
    QRadioButton::indicator:unchecked {{ image: {a["radio-off"]}; }}
    QRadioButton::indicator:checked {{ image: {a["radio-on"]}; }}
    QRadioButton::indicator:unchecked:disabled {{ image: {a["radio-off-disabled"]}; }}
    QRadioButton::indicator:checked:disabled {{ image: {a["radio-on-disabled"]}; }}
    QCheckBox:focus, QRadioButton:focus {{
        outline: none;
        color: {t["accent"]};
    }}

    /* ---- Tabs -------------------------------------------------------- */
    QTabWidget::pane {{
        border: none;
        background: transparent;
        top: 6px;
    }}
    QTabBar {{
        qproperty-drawBase: 0;
        background: transparent;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {t["muted"]};
        padding: 8px 14px;
        margin: 0 2px 0 0;
        border-radius: {rt}px;
        font-weight: 600;
    }}
    QTabBar::tab:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}
    QTabBar::tab:hover:!selected {{
        background: {t["secondary_container"]};
    }}
    QTabBar::tab:focus {{
        border: 1px solid {t["accent"]};
    }}
    QTabBar QToolButton {{
        padding: 4px;
        border-radius: {rs}px;
    }}

    /* ---- Lists and trees ---------------------------------------------- */
    QTreeWidget, QTreeView, QListWidget, QListView, QTableWidget, QTableView {{
        background: {t["surface"]};
        alternate-background-color: {t["surface"]};
        color: {t["fg"]};
        border: 1px solid {soft};
        border-radius: {rm}px;
        outline: none;
    }}
    QTreeWidget:focus, QTreeView:focus, QListWidget:focus, QListView:focus {{
        border: 1px solid {t["accent"]};
    }}
    QTreeWidget::item, QListWidget::item {{
        padding: 7px 4px;
        border-radius: {rs}px;
    }}
    QTreeWidget::item:hover, QListWidget::item:hover {{
        background: {t["secondary_container"]};
    }}
    QTreeWidget::item:selected, QListWidget::item:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}
    QHeaderView::section {{
        background: {t["surface"]};
        color: {t["muted"]};
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid {t["border"]};
        font-weight: 600;
    }}

    /* ---- Progress, scrolling ------------------------------------------ */
    QProgressBar {{
        background: {t["secondary_container"]};
        border: none;
        border-radius: 4px;
        min-height: 8px;
        max-height: 8px;
        text-align: center;
        color: transparent;
    }}
    QProgressBar::chunk {{
        background: {t["accent"]};
        border-radius: 4px;
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 2px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {t["border"]};
        border-radius: 3px;
        min-height: 36px;
    }}
    QScrollBar::handle:horizontal {{
        background: {t["border"]};
        border-radius: 3px;
        min-width: 36px;
    }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
        background: {t["muted"]};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        width: 0;
        height: 0;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent;
    }}

    /* ---- Menus, status bar, tooltips ----------------------------------- */
    QMenuBar {{
        background: {t["bg"]};
        color: {t["fg"]};
        padding: 0px 6px;
    }}
    QMenuBar::item {{
        background: transparent;
        padding: 4px 10px;
        margin: 3px 2px;
        border-radius: {rs}px;
    }}
    QMenuBar::item:selected {{
        background: {t["secondary_container"]};
    }}
    QMenu {{
        background: {t["surface_container"]};
        color: {t["fg"]};
        border: 1px solid {soft};
        border-radius: {rl}px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 8px 26px 8px 14px;
        border-radius: {rm}px;
    }}
    QMenu::item:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}
    QMenu::item:disabled {{
        color: {t["muted"]};
    }}
    QMenu::separator {{
        height: 1px;
        background: {t["border"]};
        margin: 5px 8px;
    }}

    QStatusBar {{
        background: {t["surface"]};
        color: {t["muted"]};
        border-top: 1px solid {t["border"]};
    }}
    QStatusBar::item {{
        border: none;
    }}

    QToolTip {{
        background: {t["inverse_surface"]};
        color: {t["inverse_on_surface"]};
        border: 1px solid {t["inverse_surface"]};
        padding: 6px 10px;
    }}

    QSplitter::handle {{
        background: transparent;
    }}
    QSplitter::handle:vertical {{
        image: none;
        border-top: 4px solid transparent;
        border-bottom: 4px solid transparent;
        background: {t["border"]};
        background-clip: content;
        margin: 0;
    }}
    QSplitter::handle:horizontal {{
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        background: {t["border"]};
        background-clip: content;
    }}
    QSplitter::handle:hover, QSplitter::handle:pressed {{
        background: {t["primary"]};
        background-clip: content;
    }}

    /* ---- App-specific hooks (kept stable for existing screens) ------------ */
    #logBox {{
        background: {t["surface_container_low"]};
        border: 1px solid {soft};
        border-radius: {rm}px;
        font-family: {mono};
    }}

    #undoBar {{
        background: {t["tertiary"]};
        border-radius: {rm}px;
    }}
    #undoBar QLabel {{
        color: {t["on_tertiary"]};
    }}

    #sidebar {{
        background: {t["surface_container_low"]};
        border-right: 1px solid {soft};
    }}
    #sidebar QLabel[role="title"] {{
        padding: 4px 6px;
    }}
    #sidebar QListWidget {{
        background: transparent;
        border: none;
        outline: none;
    }}
    #sidebar QListWidget::item {{
        padding: 11px 14px;
        border-radius: {rn}px;
        margin: 2px 0;
        color: {t["muted"]};
        font-weight: 600;
    }}
    #sidebar QListWidget::item:hover {{
        background: {t["secondary_container"]};
    }}
    #sidebar QListWidget::item:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}

    #downloadLinkList {{
        background: transparent;
        border: none;
        outline: none;
    }}
    #downloadLinkList::item {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
        padding: 8px 10px;
        margin: 3px 2px;
    }}
    #downloadLinkList::item:hover {{
        background: {t["secondary_container"]};
    }}
    #downloadLinkList::item:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
        border: 1px solid {t["accent"]};
    }}

    #settingsNavigation {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
        outline: none;
    }}
    #settingsNavigation::item {{
        padding: 9px 10px;
        border-radius: {rs}px;
        margin: 2px 4px;
        color: {t["muted"]};
        font-weight: 600;
    }}
    #settingsNavigation::item:hover {{
        background: {t["secondary_container"]};
    }}
    #settingsNavigation::item:selected {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}

    /* ---- Phase 2: top bar + tighter nav rows -------------------------- */
    #topBar {{
        background: {t["surface"]};
        border-bottom: 1px solid {t["border"]};
    }}
    #topBar QLabel[role="subtitle"] {{
        color: {t["muted"]};
    }}
    QToolButton#navToggle {{
        border: none;
        background: transparent;
        border-radius: 18px;
        padding: 0;
        min-width: 36px;
        max-width: 36px;
        min-height: 36px;
        max-height: 36px;
    }}
    QToolButton#navToggle:hover {{
        background: rgba(127, 127, 127, 40);
    }}
    #toolCard:focus {{
        border: 2px solid {t["accent"]};
        border-radius: 10px;
    }}
    #sidebar QListWidget#navList::item {{
        padding-top: 10px;
        padding-bottom: 10px;
        padding-left: 12px;
        padding-right: 12px;
        margin: 1px 0;
    }}
    /* The rail paints its own sliding pill; a QSS background under it shows as
       a rectangle when density changes the item box. */
    #sidebar QListWidget#navList::item:selected {{
        background: transparent;
    }}

    /* ---- Phase 3: Download page sticky bar ---------------------------- */
    #downloadStickyBar {{
        background: {t["surface"]};
        border-top: 1px solid {t["border"]};
    }}
    #downloadStickyBar QCheckBox {{
        padding: 4px 2px;
    }}

    /* ---- Phase 4: Queue page ---------------------------------------- */
    #queueCardsScroll {{
        background: transparent;
        border: none;
    }}
    #queueCardsScroll > QWidget > QWidget {{
        background: transparent;
    }}
    QFrame[queueCard="true"] {{
        background: {t["surface_container"]};
        border: 1px solid {soft};
        border-left: 3px solid {t["muted"]};
        border-radius: {rl}px;
    }}
    QFrame[queueCard="true"]:hover {{
        background: {t["surface_container_high"]};
        border: 1px solid {t["accent"]};
        border-left: 3px solid {t["accent"]};
    }}
    QFrame[queueCard="true"][selected="true"] {{
        background: {t["container"]};
        border: 1px solid {t["accent"]};
        border-left: 3px solid {t["accent"]};
    }}
    QFrame[queueCard="true"][status="downloading"] {{
        border-left: 3px solid {t["accent"]};
    }}
    QFrame[queueCard="true"][status="done"] {{
        border-left: 3px solid {t["success"]};
    }}
    QFrame[queueCard="true"][status="failed"] {{
        border-left: 3px solid {t["danger"]};
    }}
    QFrame[queueCard="true"][status="canceled"] {{
        border-left: 3px solid {t["warning"]};
    }}
    QFrame[queueCard="true"][status="paused"] {{
        border-left: 3px solid {t["warning"]};
    }}
    QFrame[queueCard="true"] QLabel {{
        background: transparent;
    }}
    #queueCardThumb {{
        background: {t["surface_high"]};
        border: 1px solid {t["border"]};
        border-radius: {rs}px;
    }}
    QFrame[groupHeader="true"] {{
        background: {t["secondary_container"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
    }}
    QFrame[groupHeader="true"] QLabel {{
        color: {t["on_secondary_container"]};
        background: transparent;
    }}
    #queueViewToggle {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
    }}
    #queueViewToggle QToolButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {rm - 2}px;
        padding: 5px 12px;
        color: {t["muted"]};
        font-weight: 600;
    }}
    #queueViewToggle QToolButton:hover {{
        background: {t["surface_high"]};
    }}
    #queueViewToggle QToolButton:checked {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}
    /* ---- Phase 5: History, Tools, Settings --------------------------- */
    #historyCardsScroll {{
        background: transparent;
        border: none;
    }}
    #historyCardsScroll > QWidget > QWidget {{
        background: transparent;
    }}
    QFrame[historyCard="true"] {{
        background: {t["surface_container"]};
        border: 1px solid {soft};
        border-radius: {rl}px;
    }}
    QFrame[historyCard="true"]:hover {{
        background: {t["surface_container_high"]};
        border: 1px solid {t["accent"]};
    }}
    QFrame[historyCard="true"][selected="true"] {{
        background: {t["container"]};
        border: 1px solid {t["accent"]};
    }}
    QFrame[historyCard="true"] QLabel {{
        background: transparent;
    }}

    QFrame[toolSection="true"] {{
        background: transparent;
        border: none;
    }}

    #historyViewToggle {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
    }}
    #historyViewToggle QToolButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {rm - 2}px;
        padding: 5px 12px;
        color: {t["muted"]};
        font-weight: 600;
    }}
    #historyViewToggle QToolButton:hover {{
        background: {t["surface_high"]};
    }}
    #historyViewToggle QToolButton:checked {{
        background: {t["container"]};
        color: {t["on_container"]};
    }}
    /* ---- Phase 7: focus rings -----------------------------------------
       Every interactive element carries a visible focus indicator.
       Buttons already swap border colour at 1px width with no layout
       shift (see the button block above); the rules below round out the
       remaining controls, plus a 3px halo on Cards and Queue/History
       cards that had no focus style at all. The halo uses the outline
       properties so it doesn't perturb layout. */
    QPushButton:focus, QToolButton:focus {{
        outline: none;
        border: 1px solid {t["accent"]};
        background: {t["secondary_container"]};
    }}
    QPushButton[variant="accent"]:focus {{
        background: {t["accent_hover"]};
        border: 1px solid {t["fg"]};
    }}
    QPushButton[variant="danger"]:focus {{
        background: {t["danger_hover"]};
        border: 1px solid {t["fg"]};
    }}
    QPushButton[variant="text"]:focus, QToolButton[variant="text"]:focus {{
        border: 1px solid {t["accent"]};
        background: {t["secondary_container"]};
    }}
    QCheckBox:focus, QRadioButton:focus {{
        outline: none;
        border: 1px solid {t["accent"]};
        border-radius: {rs}px;
        padding: 3px 1px;
    }}
    QFrame[card="true"][interactive="true"]:focus {{
        border: 1px solid {t["accent"]};
        background: {t["secondary_container"]};
    }}
    QFrame[queueCard="true"]:focus, QFrame[historyCard="true"]:focus {{
        border: 1px solid {t["accent"]};
    }}
    QComboBox:focus, QSpinBox:focus, QAbstractSpinBox:focus {{
        border: 2px solid {t["accent"]};
    }}
    QTreeWidget:focus, QListWidget:focus, QTreeView:focus, QListView:focus {{
        border: 2px solid {t["accent"]};
    }}
    /* ---- Statistics dashboard ---------------------------------------- */
    QFrame[kpiCard="true"] {{
        background: {t["surface"]};
        border: 1px solid {t["border"]};
        border-radius: {rm}px;
    }}
    QFrame[kpiCard="true"] QLabel[role="header"] {{
        font-size: 22pt;
        font-weight: 700;
        color: {t["fg"]};
    }}
    QFrame[kpiCard="true"] QLabel[role="muted"] {{
        color: {t["muted"]};
    }}
    /* Range chips: checkable tonal buttons. The default tonal button
       has a solid background; when checked, it flips to the accent so
       the "current range" is unambiguous at a glance. */
    QPushButton[variant="tonal"]:checked {{
        background: {t["accent"]};
        color: {t["accent_fg"]};
        border: 1px solid {t["accent"]};
        font-weight: 700;
    }}
    QPushButton[variant="tonal"]:checked:hover {{
        background: {t["accent_hover"]};
        border: 1px solid {t["accent_hover"]};
    }}
    """


# Row-status colors used by queue_widget.py when tagging tree items.
# (QSS can't target arbitrary per-item foreground colors the way ttk
# tag_configure did, so these are applied directly via QTreeWidgetItem
# .setForeground() - kept here so both light/dark stay in one place.)
def status_colors(theme_name: str) -> dict:
    t = THEMES[theme_name]
    return {
        "queued": t["muted"],
        "downloading": t["accent"],
        "done": t["success"],
        "failed": t["danger"],
        "canceled": t["warning"],
        "paused": t["warning"],
    }
