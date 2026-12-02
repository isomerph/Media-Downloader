"""Kit: theme, fonts, icons, motion, accessibility, kit_base, kit_widgets, ui_kit, surfaces, status_widgets, card_nav, sidebar_nav, url_drop_text_edit.

Merged from separate modules; each section keeps its original name in the banner."""

import atexit
import core.base
import ctypes
import math
import os
import platform
import re
import shutil
import subprocess
import sys as _sys
import tempfile
import time
import weakref
from PySide6.QtCore import (
    QByteArray,
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
    QTextCursor,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollBar,
    QLayout,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabBar,
    QTableWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from core.base import APP_ICON_PATH, FONT_PT, QSS_PILL, RADIUS, THEMES, tr, TYPE_SCALE
from core.utils import extract_urls_from_text, normalize_url, validate_url

# Former module names. Call sites such as `icons.pixmap(...)` read the same as before the merge.
fonts = icons = motion = ui_kit = _sys.modules[__name__]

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
    f = [int(foreground[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(background[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(fc * amount + bc * (1 - amount)):02X}" for fc, bc in zip(f, b))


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
        return (f'<path d="M5 9.4l2.7 2.7L13 6.6" fill="none" stroke="{color}" stroke-width="2" '
                'stroke-linecap="round" stroke-linejoin="round"/>')

    def box(fill: str, stroke: str, marked: bool, mark: str) -> str:
        shape = (f'<rect x="1" y="1" width="16" height="16" rx="5" fill="{fill}"/>' if marked else
                 f'<rect x="1.5" y="1.5" width="15" height="15" rx="4.5" fill="none" stroke="{stroke}" stroke-width="1.5"/>')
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
    """"compact" shrinks every ``padding: ...`` shorthand by 30% so lists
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
    rb, ric, rc, rt, rn = (QSS_PILL[k] for k in ("button", "icon", "chip", "tab", "nav"))  # pill radii (Qt won't clamp 999px)
    # Softer hairline for card / list / menu borders: structure comes from
    # surface tones, the border only hints at the edge.
    soft = _mix(t['border'], t['bg'], 0.55)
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
            f'border-left: 4px solid {accent}; }}\n'
            f'QFrame[{kind}="true"][level="{name}"] QLabel {{ color: {text}; }}'
            for name, (bg, accent, text) in lv.items()
        )

    return f"""
    * {{
        font-family: {font};
        font-size: {pt['body']}pt;
        color: {t['fg']};
    }}

    /* ---- Surfaces ---------------------------------------------------- */
    QMainWindow, QDialog, QMessageBox, QWidget#pageRoot {{
        background: {t['bg']};
    }}
    QScrollArea {{
        background: {t['bg']};
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}

    QFrame[card="true"] {{
        background: {t['surface_container_low']};
        border: 1px solid {soft};
        border-radius: {rl}px;
    }}
    QFrame[card="true"][interactive="true"]:hover {{
        border: 1px solid {t['accent']};
    }}
    QFrame[card="true"][selected="true"] {{
        background: {t['container']};
        border: 1px solid {t['accent']};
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
    {level_rules('banner')}
    QFrame[toast="true"] {{
        border-radius: {rm}px;
    }}
    {level_rules('toast')}

    /* ---- Text -------------------------------------------------------- */
    QLabel {{
        background: transparent;
        color: {t['fg']};
    }}
    QLabel[role="muted"] {{
        color: {t['muted']};
        font-size: {pt['caption']}pt;
    }}
    QLabel[role="caption"] {{
        color: {t['muted']};
        font-size: {pt['caption']}pt;
    }}
    QLabel[role="subtitle"] {{
        color: {t['muted']};
        font-size: {pt['body']}pt;
    }}
    QLabel[role="header"] {{
        font-size: {pt['header']}pt;
        font-weight: 700;
    }}
    QLabel[role="title"] {{
        font-size: {pt['title']}pt;
        font-weight: 600;
    }}
    QLabel[role="displaySmall"] {{
        font-size: {ts['display_small'][0]}pt;
        font-weight: {ts['display_small'][1]};
    }}
    QLabel[role="headline"] {{
        font-size: {ts['headline_medium'][0]}pt;
        font-weight: {ts['headline_medium'][1]};
    }}
    QLabel[role="titleLarge"] {{
        font-size: {ts['title_large'][0]}pt;
        font-weight: {ts['title_large'][1]};
    }}
    QLabel[role="bodyLarge"] {{
        font-size: {ts['body_large'][0]}pt;
        font-weight: {ts['body_large'][1]};
    }}
    QLabel[role="label"] {{
        font-size: {ts['label_medium'][0]}pt;
        font-weight: {ts['label_medium'][1]};
        color: {t['muted']};
    }}
    QLabel[role="mono"] {{
        font-family: {mono};
    }}
    QLabel[role="chip"] {{
        background: {t['secondary_container']};
        color: {t['on_secondary_container']};
        border-radius: {rc}px;
        padding: 3px 10px;
        font-weight: 600;
        font-size: {pt['caption']}pt;
    }}
    QLabel[role="emptyIcon"] {{
        color: {t['muted']};
        font-size: 28pt;
    }}
    QLabel[role="emptyTitle"] {{
        font-size: {pt['title'] + 2}pt;
        font-weight: 600;
    }}
    QLabel[role="linkThumb"] {{
        background: {t['surface_high']};
        border: 1px solid {t['border']};
        border-radius: {rs}px;
    }}

    /* ---- Group boxes ------------------------------------------------- */
    QGroupBox {{
        background: {t['surface_container_low']};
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
        color: {t['fg']};
        font-size: {pt['title']}pt;
        font-weight: 700;
    }}

    /* ---- Buttons ----------------------------------------------------- */
    QPushButton, QToolButton {{
        background: {t['surface_container_high']};
        color: {t['fg']};
        border: 1px solid {soft};
        border-radius: {rb}px;
        padding: 8px 16px;
        min-height: 18px;       /* Qt draws square corners when the radius exceeds half the height */
        font-weight: 600;
    }}
    QPushButton:hover, QToolButton:hover {{
        background: {t['secondary_container']};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background: {t['container']};
    }}
    QPushButton:disabled, QToolButton:disabled {{
        background: {t['surface']};
        color: {t['muted']};
        border: 1px solid {t['border']};
    }}
    QPushButton:focus, QToolButton:focus {{
        outline: none;
        border: 1px solid {t['accent']};
    }}
    QToolButton[popupMode="1"], QToolButton[popupMode="2"] {{
        padding-right: 28px;
    }}
    QToolButton::menu-indicator {{
        image: {a['chevron-down']};
        subcontrol-origin: padding;
        subcontrol-position: center right;
        right: 9px;
        width: 14px;
        height: 14px;
    }}

    QPushButton[variant="accent"] {{
        background: {t['accent']};
        color: {t['accent_fg']};
        border: 1px solid {t['accent']};
        padding: 10px 22px;
        font-size: {pt['body']}pt;
        font-weight: 700;
    }}
    QPushButton[variant="accent"]:hover {{
        background: {t['accent_hover']};
        border: 1px solid {t['accent_hover']};
    }}
    QPushButton[variant="accent"]:focus {{
        border: 1px solid {t['fg']};
    }}
    QPushButton[variant="accent"]:disabled {{
        background: {t['surface_high']};
        color: {t['muted']};
        border: 1px solid {t['surface_high']};
    }}

    QPushButton[variant="tonal"], QToolButton[variant="tonal"] {{
        background: {t['secondary_container']};
        color: {t['on_secondary_container']};
        border: 1px solid {t['secondary_container']};
        padding: 9px 18px;
    }}
    QPushButton[variant="tonal"]:hover, QToolButton[variant="tonal"]:hover {{
        background: {t['container']};
        border: 1px solid {t['container']};
    }}

    QPushButton[variant="danger"] {{
        background: {t['danger']};
        color: {t['bg']};
        border: 1px solid {t['danger']};
    }}
    QPushButton[variant="danger"]:hover {{
        background: {t['danger_hover']};
        border: 1px solid {t['danger_hover']};
    }}

    QPushButton[variant="text"], QToolButton[variant="text"] {{
        background: transparent;
        color: {t['accent']};
        border: 1px solid transparent;
        padding: 7px 12px;
    }}
    QPushButton[variant="text"]:hover, QToolButton[variant="text"]:hover {{
        background: {t['secondary_container']};
    }}
    QPushButton[variant="text"]:focus, QToolButton[variant="text"]:focus {{
        border: 1px solid {t['accent']};
    }}

    QPushButton[variant="icon"], QToolButton[variant="icon"] {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {ric}px;
        padding: 7px;
    }}
    QPushButton[variant="icon"]:hover, QToolButton[variant="icon"]:hover {{
        background: {t['secondary_container']};
    }}
    QPushButton[variant="icon"]:focus, QToolButton[variant="icon"]:focus {{
        border: 1px solid {t['accent']};
    }}

    /* ---- Inputs ------------------------------------------------------ */
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QAbstractSpinBox {{
        background: {t['surface_container_highest']};
        color: {t['fg']};
        border: 1px solid {soft};
        border-radius: {rm}px;
        padding: 7px 11px;
        selection-background-color: {t['container']};
        selection-color: {t['on_container']};
    }}
    QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {{
        border: 1px solid {t['muted']};
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
        border: 2px solid {t['accent']};
        padding: 6px 10px;
    }}
    QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{
        background: {t['surface']};
        color: {t['muted']};
    }}

    /* Invalid input state: any QLineEdit the widget marks with
       setProperty("invalid", True) gets a red border. Used by the
       custom-speed field (queue_widget) when its text can't be parsed,
       so the user sees the problem while it's still editable rather
       than discovering it silently did nothing. Padding is kept the
       same as the valid state so toggling the property doesn't shift
       the field's contents by a pixel. */
    QLineEdit[invalid="true"] {{
        border: 1px solid {t['danger']};
    }}
    QLineEdit[invalid="true"]:focus {{
        border: 2px solid {t['danger']};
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
        image: {a['chevron-down']};
        width: 14px;
        height: 14px;
    }}
    QComboBox QAbstractItemView {{
        background: {t['surface']};
        color: {t['fg']};
        border: 1px solid {t['border']};
        padding: 4px;
        selection-background-color: {t['container']};
        selection-color: {t['on_container']};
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
        image: {a['chevron-up']};
        width: 11px;
        height: 11px;
    }}
    QAbstractSpinBox::down-arrow {{
        image: {a['chevron-down']};
        width: 11px;
        height: 11px;
    }}

    QCheckBox, QRadioButton {{
        background: transparent;
        spacing: 9px;
        padding: 4px 2px;
    }}
    QCheckBox:disabled, QRadioButton:disabled {{
        color: {t['muted']};
    }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 18px;
        height: 18px;
    }}
    QCheckBox::indicator:unchecked {{ image: {a['check-off']}; }}
    QCheckBox::indicator:checked {{ image: {a['check-on']}; }}
    QCheckBox::indicator:unchecked:disabled {{ image: {a['check-off-disabled']}; }}
    QCheckBox::indicator:checked:disabled {{ image: {a['check-on-disabled']}; }}
    QRadioButton::indicator:unchecked {{ image: {a['radio-off']}; }}
    QRadioButton::indicator:checked {{ image: {a['radio-on']}; }}
    QRadioButton::indicator:unchecked:disabled {{ image: {a['radio-off-disabled']}; }}
    QRadioButton::indicator:checked:disabled {{ image: {a['radio-on-disabled']}; }}
    QCheckBox:focus, QRadioButton:focus {{
        outline: none;
        color: {t['accent']};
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
        color: {t['muted']};
        padding: 8px 14px;
        margin: 0 2px 0 0;
        border-radius: {rt}px;
        font-weight: 600;
    }}
    QTabBar::tab:selected {{
        background: {t['container']};
        color: {t['on_container']};
    }}
    QTabBar::tab:hover:!selected {{
        background: {t['secondary_container']};
    }}
    QTabBar::tab:focus {{
        border: 1px solid {t['accent']};
    }}
    QTabBar QToolButton {{
        padding: 4px;
        border-radius: {rs}px;
    }}

    /* ---- Lists and trees ---------------------------------------------- */
    QTreeWidget, QTreeView, QListWidget, QListView, QTableWidget, QTableView {{
        background: {t['surface']};
        alternate-background-color: {t['surface']};
        color: {t['fg']};
        border: 1px solid {soft};
        border-radius: {rm}px;
        outline: none;
    }}
    QTreeWidget:focus, QTreeView:focus, QListWidget:focus, QListView:focus {{
        border: 1px solid {t['accent']};
    }}
    QTreeWidget::item, QListWidget::item {{
        padding: 7px 4px;
        border-radius: {rs}px;
    }}
    QTreeWidget::item:hover, QListWidget::item:hover {{
        background: {t['secondary_container']};
    }}
    QTreeWidget::item:selected, QListWidget::item:selected {{
        background: {t['container']};
        color: {t['on_container']};
    }}
    QHeaderView::section {{
        background: {t['surface']};
        color: {t['muted']};
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid {t['border']};
        font-weight: 600;
    }}

    /* ---- Progress, scrolling ------------------------------------------ */
    QProgressBar {{
        background: {t['secondary_container']};
        border: none;
        border-radius: 4px;
        min-height: 8px;
        max-height: 8px;
        text-align: center;
        color: transparent;
    }}
    QProgressBar::chunk {{
        background: {t['accent']};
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
        background: {t['border']};
        border-radius: 3px;
        min-height: 36px;
    }}
    QScrollBar::handle:horizontal {{
        background: {t['border']};
        border-radius: 3px;
        min-width: 36px;
    }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
        background: {t['muted']};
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
        background: {t['bg']};
        color: {t['fg']};
        padding: 2px 6px;
    }}
    QMenuBar::item {{
        background: transparent;
        padding: 6px 10px;
        border-radius: {rs}px;
    }}
    QMenuBar::item:selected {{
        background: {t['secondary_container']};
    }}
    QMenu {{
        background: {t['surface_container']};
        color: {t['fg']};
        border: 1px solid {soft};
        border-radius: {rl}px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 8px 26px 8px 14px;
        border-radius: {rm}px;
    }}
    QMenu::item:selected {{
        background: {t['container']};
        color: {t['on_container']};
    }}
    QMenu::item:disabled {{
        color: {t['muted']};
    }}
    QMenu::separator {{
        height: 1px;
        background: {t['border']};
        margin: 5px 8px;
    }}

    QStatusBar {{
        background: {t['surface']};
        color: {t['muted']};
        border-top: 1px solid {t['border']};
    }}
    QStatusBar::item {{
        border: none;
    }}

    QToolTip {{
        background: {t['inverse_surface']};
        color: {t['inverse_on_surface']};
        border: 1px solid {t['inverse_surface']};
        padding: 6px 10px;
    }}

    QSplitter::handle {{
        background: {t['border']};
    }}

    /* ---- App-specific hooks (kept stable for existing screens) ------------ */
    #logBox {{
        background: {t['surface_container_low']};
        border: 1px solid {soft};
        border-radius: {rm}px;
        font-family: {mono};
    }}

    #undoBar {{
        background: {t['tertiary']};
        border-radius: {rm}px;
    }}
    #undoBar QLabel {{
        color: {t['on_tertiary']};
    }}

    #sidebar {{
        background: {t['surface_container_low']};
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
        color: {t['muted']};
        font-weight: 600;
    }}
    #sidebar QListWidget::item:hover {{
        background: {t['secondary_container']};
    }}
    #sidebar QListWidget::item:selected {{
        background: {t['container']};
        color: {t['on_container']};
    }}

    #downloadLinkList {{
        background: transparent;
        border: none;
        outline: none;
    }}
    #downloadLinkList::item {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
        padding: 8px 10px;
        margin: 3px 2px;
    }}
    #downloadLinkList::item:hover {{
        background: {t['secondary_container']};
    }}
    #downloadLinkList::item:selected {{
        background: {t['container']};
        color: {t['on_container']};
        border: 1px solid {t['accent']};
    }}

    #settingsNavigation {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
        outline: none;
    }}
    #settingsNavigation::item {{
        padding: 9px 10px;
        border-radius: {rs}px;
        margin: 2px 4px;
        color: {t['muted']};
        font-weight: 600;
    }}
    #settingsNavigation::item:hover {{
        background: {t['secondary_container']};
    }}
    #settingsNavigation::item:selected {{
        background: {t['container']};
        color: {t['on_container']};
    }}

    /* ---- Phase 2: top bar + tighter nav rows -------------------------- */
    #topBar {{
        background: {t['surface']};
        border-bottom: 1px solid {t['border']};
    }}
    #topBar QLabel[role="subtitle"] {{
        color: {t['muted']};
    }}
    #sidebar QListWidget#navList::item {{
        padding: 10px 12px;
        margin: 1px 0;
    }}

    /* ---- Phase 3: Download page sticky bar ---------------------------- */
    #downloadStickyBar {{
        background: {t['surface']};
        border-top: 1px solid {t['border']};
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
        background: {t['surface_container']};
        border: 1px solid {soft};
        border-left: 3px solid {t['muted']};
        border-radius: {rl}px;
    }}
    QFrame[queueCard="true"]:hover {{
        background: {t['surface_container_high']};
        border: 1px solid {t['accent']};
        border-left: 3px solid {t['accent']};
    }}
    QFrame[queueCard="true"][selected="true"] {{
        background: {t['container']};
        border: 1px solid {t['accent']};
        border-left: 3px solid {t['accent']};
    }}
    QFrame[queueCard="true"][status="downloading"] {{
        border-left: 3px solid {t['accent']};
    }}
    QFrame[queueCard="true"][status="done"] {{
        border-left: 3px solid {t['success']};
    }}
    QFrame[queueCard="true"][status="failed"] {{
        border-left: 3px solid {t['danger']};
    }}
    QFrame[queueCard="true"][status="canceled"] {{
        border-left: 3px solid {t['warning']};
    }}
    QFrame[queueCard="true"][status="paused"] {{
        border-left: 3px solid {t['warning']};
    }}
    QFrame[queueCard="true"] QLabel {{
        background: transparent;
    }}
    #queueCardThumb {{
        background: {t['surface_high']};
        border: 1px solid {t['border']};
        border-radius: {rs}px;
    }}
    QFrame[groupHeader="true"] {{
        background: {t['secondary_container']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
    }}
    QFrame[groupHeader="true"] QLabel {{
        color: {t['on_secondary_container']};
        background: transparent;
    }}
    #queueViewToggle {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
    }}
    #queueViewToggle QToolButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {rm - 2}px;
        padding: 5px 12px;
        color: {t['muted']};
        font-weight: 600;
    }}
    #queueViewToggle QToolButton:hover {{
        background: {t['surface_high']};
    }}
    #queueViewToggle QToolButton:checked {{
        background: {t['container']};
        color: {t['on_container']};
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
        background: {t['surface_container']};
        border: 1px solid {soft};
        border-radius: {rl}px;
    }}
    QFrame[historyCard="true"]:hover {{
        background: {t['surface_container_high']};
        border: 1px solid {t['accent']};
    }}
    QFrame[historyCard="true"][selected="true"] {{
        background: {t['container']};
        border: 1px solid {t['accent']};
    }}
    QFrame[historyCard="true"] QLabel {{
        background: transparent;
    }}

    QFrame[toolSection="true"] {{
        background: transparent;
        border: none;
    }}

    #historyViewToggle {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
    }}
    #historyViewToggle QToolButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: {rm - 2}px;
        padding: 5px 12px;
        color: {t['muted']};
        font-weight: 600;
    }}
    #historyViewToggle QToolButton:hover {{
        background: {t['surface_high']};
    }}
    #historyViewToggle QToolButton:checked {{
        background: {t['container']};
        color: {t['on_container']};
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
        border: 1px solid {t['accent']};
        background: {t['secondary_container']};
    }}
    QPushButton[variant="accent"]:focus {{
        background: {t['accent_hover']};
        border: 1px solid {t['fg']};
    }}
    QPushButton[variant="danger"]:focus {{
        background: {t['danger_hover']};
        border: 1px solid {t['fg']};
    }}
    QPushButton[variant="text"]:focus, QToolButton[variant="text"]:focus {{
        border: 1px solid {t['accent']};
        background: {t['secondary_container']};
    }}
    QCheckBox:focus, QRadioButton:focus {{
        outline: none;
        border: 1px solid {t['accent']};
        border-radius: {rs}px;
        padding: 3px 1px;
    }}
    QFrame[card="true"][interactive="true"]:focus {{
        border: 1px solid {t['accent']};
        background: {t['secondary_container']};
    }}
    QFrame[queueCard="true"]:focus, QFrame[historyCard="true"]:focus {{
        border: 1px solid {t['accent']};
    }}
    QComboBox:focus, QSpinBox:focus, QAbstractSpinBox:focus {{
        border: 2px solid {t['accent']};
    }}
    QTreeWidget:focus, QListWidget:focus, QTreeView:focus, QListView:focus {{
        border: 2px solid {t['accent']};
    }}
    /* ---- Statistics dashboard ---------------------------------------- */
    QFrame[kpiCard="true"] {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: {rm}px;
    }}
    QFrame[kpiCard="true"] QLabel[role="header"] {{
        font-size: 22pt;
        font-weight: 700;
        color: {t['fg']};
    }}
    QFrame[kpiCard="true"] QLabel[role="muted"] {{
        color: {t['muted']};
    }}
    /* Range chips: checkable tonal buttons. The default tonal button
       has a solid background; when checked, it flips to the accent so
       the "current range" is unambiguous at a glance. */
    QPushButton[variant="tonal"]:checked {{
        background: {t['accent']};
        color: {t['accent_fg']};
        border: 1px solid {t['accent']};
        font-weight: 700;
    }}
    QPushButton[variant="tonal"]:checked:hover {{
        background: {t['accent_hover']};
        border: 1px solid {t['accent_hover']};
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

# ============================================================================
# fonts - Bundled fonts.
# ============================================================================

FONTS_DIR: Path = APP_ICON_PATH.parent / "fonts"

_SYSTEM_FALLBACK = '"Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Noto Sans", sans-serif'
_MONO_FALLBACK = '"Cascadia Mono", Consolas, "SF Mono", Menlo, monospace'

_loaded_families: List[str] = []
_loaded = False


def load_bundled_fonts(fonts_dir: Optional[Path] = None) -> List[str]:
    """Register every font file in `fonts_dir` with Qt. Safe to call more than
    once and safe when the folder doesn't exist. Needs a QApplication."""
    global _loaded
    folder = fonts_dir or FONTS_DIR
    families: List[str] = []
    try:
        from PySide6.QtGui import QFontDatabase, QGuiApplication
        if QGuiApplication.instance() is None:
            # Fonts can only be registered once the application object exists.
            # Don't mark as loaded, so a later call still does the work.
            return []
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in (".ttf", ".otf"):
                    continue
                font_id = QFontDatabase.addApplicationFont(str(path))
                if font_id >= 0:
                    for family in QFontDatabase.applicationFontFamilies(font_id):
                        if family not in families:
                            families.append(family)
    except Exception:  # noqa: BLE001 - fonts are cosmetic; never block start-up
        families = []
    _loaded_families[:] = families
    _loaded = True
    return list(families)


def ensure_loaded() -> None:
    """Load the bundled fonts the first time they're needed."""
    if not _loaded:
        load_bundled_fonts()


def has_family(name: str) -> bool:
    ensure_loaded()
    return name in _loaded_families


def ui_font_stack() -> str:
    """CSS font-family list for the stylesheet."""
    if has_family("Inter"):
        return f"Inter, {_SYSTEM_FALLBACK}"
    return '"Segoe UI Variable Text", "Segoe UI", "SF Pro Text", Inter, "Noto Sans", sans-serif'


def mono_font_stack() -> str:
    if has_family("JetBrains Mono"):
        return f'"JetBrains Mono", {_MONO_FALLBACK}'
    return _MONO_FALLBACK

# ============================================================================
# icons - Icons for the whole UI: Google Material Symbols (outlined), drawn from path data
# ============================================================================

VIEWBOX = "0 -960 960 960"

# Old name -> Material Symbols name.
LEGACY_TO_MATERIAL = {
    'activity': 'monitoring',
    'archive': 'archive',
    'arrow-down': 'arrow_downward',
    'arrow-left': 'arrow_back',
    'arrow-up': 'arrow_upward',
    'audio-lines': 'graphic_eq',
    'badge-check': 'verified',
    'bell': 'notifications',
    'bookmark': 'bookmark',
    'bug': 'bug_report',
    'calendar-clock': 'event_upcoming',
    'captions': 'closed_caption',
    'chart-column': 'bar_chart',
    'check': 'check',
    'check-check': 'done_all',
    'chevron-down': 'keyboard_arrow_down',
    'chevron-right': 'chevron_right',
    'chevron-up': 'keyboard_arrow_up',
    'chevrons-down': 'keyboard_double_arrow_down',
    'chevrons-up': 'keyboard_double_arrow_up',
    'circle-alert': 'error',
    'circle-check': 'check_circle',
    'circle-help': 'help',
    'circle-x': 'cancel',
    'clipboard-paste': 'content_paste',
    'clock': 'schedule',
    'command': 'keyboard_command_key',
    'cookie': 'cookie',
    'copy': 'content_copy',
    'crop': 'crop',
    'download': 'download',
    'ellipsis': 'more_horiz',
    'ellipsis-vertical': 'more_vert',
    'external-link': 'open_in_new',
    'eye': 'visibility',
    'file-json': 'data_object',
    'file-text': 'description',
    'file-video': 'video_file',
    'files': 'file_copy',
    'film': 'movie',
    'filter': 'filter_alt',
    'folder': 'folder',
    'folder-open': 'folder_open',
    'gauge': 'speed',
    'globe': 'language',
    'grid-2x2': 'grid_view',
    'hard-drive': 'hard_drive',
    'headphones': 'headphones',
    'history': 'history',
    'house': 'home',
    'image': 'image',
    'inbox': 'inbox',
    'info': 'info',
    'key-round': 'key',
    'keyboard': 'keyboard',
    'languages': 'translate',
    'layers': 'layers',
    'layout-grid': 'grid_view',
    'link': 'link',
    'list': 'format_list_bulleted',
    'list-checks': 'checklist',
    'list-video': 'playlist_play',
    'lock': 'lock',
    'monitor': 'desktop_windows',
    'moon': 'dark_mode',
    'music': 'music_note',
    'package': 'package_2',
    'palette': 'palette',
    'panel-right-open': 'right_panel_open',
    'pause': 'pause',
    'pencil': 'edit',
    'play': 'play_arrow',
    'plus': 'add',
    'refresh-cw': 'refresh',
    'rotate-ccw': 'replay',
    'rotate-cw': 'rotate_right',
    'rows-3': 'table_rows',
    'save': 'save',
    'scan-search': 'image_search',
    'scissors': 'content_cut',
    'search': 'search',
    'settings': 'settings',
    'share-2': 'share',
    'shield-check': 'verified_user',
    'sliders-horizontal': 'tune',
    'sliders-vertical': 'tune',
    'smartphone': 'mobile',
    'sparkles': 'stars_2',
    'square-check': 'check_box',
    'square-pen': 'edit_square',
    'star': 'star',
    'stethoscope': 'stethoscope',
    'subtitles': 'subtitles',
    'sun': 'light_mode',
    'tags': 'sell',
    'terminal': 'terminal',
    'timer': 'timer',
    'trash-2': 'delete',
    'triangle-alert': 'warning',
    'tv': 'tv',
    'type': 'title',
    'undo-2': 'undo',
    'upload': 'upload',
    'video': 'videocam',
    'volume-2': 'volume_up',
    'wand-sparkles': 'wand_stars',
    'wifi': 'wifi',
    'wifi-off': 'wifi_off',
    'wrench': 'build',
    'x': 'close',
    'zap': 'bolt',
}


def material_name(name: str) -> str:
    """The Material Symbols name for `name` (an old name or a Material name)."""
    return LEGACY_TO_MATERIAL.get(name, name)


def has_symbol(name: str) -> bool:
    return material_name(name) in SYMBOLS


def symbol_markup(name: str, color: str, filled: bool = False) -> str:
    """Complete SVG document for an icon, filled with `color` (any CSS colour)."""
    try:
        outlined_path, filled_path = SYMBOLS[material_name(name)]
    except KeyError:
        raise KeyError(
            f"unknown icon {name!r}: add it to LEGACY_TO_MATERIAL or run "
            f"'python icons.py --regenerate --source <svg-400 folder> --extra {material_name(name)}'"
        ) from None
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="{VIEWBOX}" '
        f'fill="{color}"><path d="{filled_path if filled else outlined_path}"/></svg>'
    )


@lru_cache(maxsize=512)
def pixmap(name: str, color: str, size: int = 18, scale: int = 2, filled: bool = False) -> QPixmap:
    """Render an icon at `size` logical pixels, `scale`x oversampled so it stays
    crisp on high-DPI screens.

    When the screen's devicePixelRatio is greater than `scale`, the larger one is
    used, and the returned pixmap carries that ratio so Qt draws it at the right
    logical size."""
    try:
        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        screen_dpr = int(round(screen.devicePixelRatio())) if screen else 1
    except Exception:  # noqa: BLE001
        screen_dpr = 1
    effective_scale = max(scale, screen_dpr)

    renderer = QSvgRenderer(QByteArray(symbol_markup(name, color, filled).encode("utf-8")))
    pm = QPixmap(size * effective_scale, size * effective_scale)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter)
    painter.end()
    pm.setDevicePixelRatio(effective_scale)
    return pm


# Cached QPixmaps must be freed while the QApplication still exists; destroying them
# during interpreter shutdown, after Qt is gone, can segfault on exit.
atexit.register(pixmap.cache_clear)


def icon(name: str, color: str, size: int = 18, filled: bool = False) -> QIcon:
    return QIcon(pixmap(name, color, size, 3, filled))


# --- regenerating the data ----------------------------------------------------------
# Run this on a machine that has the npm package (the app itself never needs it):
#
#     python icons.py --regenerate --source "C:\path\to\node_modules\@material-symbols\svg-400"
#
#   --style   outlined | rounded | sharp   (default outlined)
#   --extra   comma-separated Material names to add, e.g. "swap_horiz,filter_list"
#
# Icons already in SYMBOLS and every name in LEGACY_TO_MATERIAL are always kept.

_BEGIN = "# ==== BEGIN GENERATED " + "SYMBOLS ===="
_END = "# ==== END GENERATED " + "SYMBOLS ===="


def regenerate(source: str, style: str = "outlined", extra=(), path=None) -> int:
    import re
    from pathlib import Path

    folder = Path(source) / style
    if not folder.is_dir():
        print(f"error: {folder} does not exist. Point --source at the svg-400 folder.")
        return 2
    path_re = re.compile(r'<path\s+d="([^"]+)"')

    def read(svg: Path) -> str:
        text = svg.read_text(encoding="utf-8")
        if VIEWBOX not in text:
            raise ValueError(f"{svg.name}: unexpected viewBox (expected {VIEWBOX})")
        parts = path_re.findall(text)
        if not parts:
            raise ValueError(f"{svg.name}: no <path> found")
        return " ".join(parts)

    names = sorted(set(LEGACY_TO_MATERIAL.values()) | set(SYMBOLS) | {n.strip() for n in extra if n.strip()})
    data, problems = {}, []
    for name in names:
        try:
            data[name] = (read(folder / f"{name}.svg"), read(folder / f"{name}-fill.svg"))
        except (OSError, ValueError) as error:
            problems.append(str(error))
    if problems:
        print("error: some icons could not be read:", *problems, sep="\n  ")
        return 1

    lines = [
        _BEGIN,
        f"# Material Symbols, style: {style}, weight 400, {len(data)} icons, outlined + filled.",
        "# Source: npm package @material-symbols/svg-400. Apache License 2.0, Copyright Google LLC.",
        f'STYLE = "{style}"',
        "",
        "# name: (outlined path data, filled path data)",
        "SYMBOLS = {",
    ]
    for name in sorted(data):
        outlined, filled = data[name]
        lines += [f"    {name!r}: (", f"        {outlined!r},", f"        {filled!r},", "    ),"]
    lines += ["}", _END]

    target = Path(path or __file__)
    raw = target.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    start, end = text.find(_BEGIN), text.find(_END)
    if start < 0 or end < start:
        print("error: the GENERATED markers were not found in", target)
        return 1
    text = text[:start] + "\n".join(lines) + text[end + len(_END):]
    target.write_bytes(text.replace("\n", newline).encode("utf-8"))
    print(f"wrote {target}: {len(data)} icons ({style})")
    return 0


# ==== BEGIN GENERATED SYMBOLS ====
# Material Symbols, style: outlined, weight 400, 109 icons, outlined + filled.
# Source: npm package @material-symbols/svg-400. Apache License 2.0, Copyright Google LLC.
STYLE = "outlined"

# name: (outlined path data, filled path data)
SYMBOLS = {
    'add': (
        'M450-450H200v-60h250v-250h60v250h250v60H510v250h-60v-250Z',
        'M450-450H200v-60h250v-250h60v250h250v60H510v250h-60v-250Z',
    ),
    'archive': (
        'm480-270 156-156-40-40-86 86v-201h-60v201l-86-86-40 40 156 156ZM180-674v494h600v-494H180Zm0 554q-24.75 0-42.37-17.63Q120-155.25 120-180v-529q0-9.88 3-19.06 3-9.18 9-16.94l52-71q8-11 20.94-17.5Q217.88-840 232-840h495q14.12 0 27.06 6.5T775-816l53 71q6 7.76 9 16.94 3 9.18 3 19.06v529q0 24.75-17.62 42.37Q804.75-120 780-120H180Zm17-614h565l-36.41-46H233l-36 46Zm283 307Z',
        'm480-270 156-156-40-40-86 86v-201h-60v201l-86-86-40 40 156 156ZM180-120q-24.75 0-42.37-17.63Q120-155.25 120-180v-529q0-9.88 3-19.06 3-9.18 9-16.94l52-71q8-11 20.94-17.5Q217.88-840 232-840h495q14.12 0 27.06 6.5T775-816l53 71q6 7.76 9 16.94 3 9.18 3 19.06v529q0 24.75-17.62 42.37Q804.75-120 780-120H180Zm17-614h565l-36.41-46H233l-36 46Z',
    ),
    'arrow_back': (
        'm274-450 248 248-42 42-320-320 320-320 42 42-248 248h526v60H274Z',
        'm274-450 248 248-42 42-320-320 320-320 42 42-248 248h526v60H274Z',
    ),
    'arrow_downward': (
        'M450-800v526L202-522l-42 42 320 320 320-320-42-42-248 248v-526h-60Z',
        'M450-800v526L202-522l-42 42 320 320 320-320-42-42-248 248v-526h-60Z',
    ),
    'arrow_upward': (
        'M450-160v-526L202-438l-42-42 320-320 320 320-42 42-248-248v526h-60Z',
        'M450-160v-526L202-438l-42-42 320-320 320 320-42 42-248-248v526h-60Z',
    ),
    'bar_chart': (
        'M660-160v-280h140v280H660Zm-250 0v-640h140v640H410Zm-250 0v-440h140v440H160Z',
        'M660-160v-280h140v280H660Zm-250 0v-640h140v640H410Zm-250 0v-440h140v440H160Z',
    ),
    'bolt': (
        'm393-165 279-335H492l36-286-253 366h154l-36 255Zm-73 85 40-280H160l360-520h80l-40 320h240L400-80h-80Zm154-396Z',
        'm320-80 40-280H160l360-520h80l-40 320h240L400-80h-80Z',
    ),
    'bookmark': (
        'M200-120v-665q0-24 18-42t42-18h440q24 0 42 18t18 42v665L480-240 200-120Zm60-91 220-93 220 93v-574H260v574Zm0-574h440-440Z',
        'M200-120v-665q0-24 18-42t42-18h440q24 0 42 18t18 42v665L480-240 200-120Z',
    ),
    'bug_report': (
        'M480-180q72 0 123-50.5T654-353v-167q0-72-51-122.5T480-693q-72 0-123 50.5T306-520v167q0 72 51 122.5T480-180Zm-80-140h160v-60H400v60Zm0-173h160v-60H400v60Zm80.5 57h-.5.5-.5.5-.5.5-.5.5Zm-.5 316q-65 0-121-31t-83-89H160v-60h92q-7-26-7-52.5V-406h-85v-60h85q0-29 .5-57.5T254-580h-94v-60h120q14-28 37-49t51-35l-77-76 40-40 94 94q28-10 56.5-10t56.5 10l94-94 40 40-76 76q28 14 49.5 35.5T683-640h117v60h-94q9 28 8.5 56.5T714-466h86v60h-86q0 27 .5 53.5T708-300h92v60H685q-26 59-82.5 89.5T480-120Z',
        'M480-120q-65 0-121-31t-83-89H160v-60h92q-7-26-7-52.5V-406h-85v-60h85q0-29 .5-57.5T254-580h-94v-60h120q14-28 37-49t51-35l-77-76 40-40 94 94q28-10 56.5-10t56.5 10l94-94 40 40-76 76q28 14 49.5 35.5T683-640h117v60h-94q9 28 8.5 56.5T714-466h86v60h-86q0 27 .5 53.5T708-300h92v60H685q-26 59-82.5 89.5T480-120Zm-80-200h160v-60H400v60Zm0-173h160v-60H400v60Z',
    ),
    'build': (
        'M705-128 447-388q-23 8-46 13t-47 5q-97.08 0-165.04-67.67Q121-505.33 121-602q0-31 8.16-60.39T152-718l145 145 92-86-149-149q25.91-15.16 54.96-23.58Q324-840 354-840q99.17 0 168.58 69.42Q592-701.17 592-602q0 24-5 47t-13 46l259 258q11 10.96 11 26.48T833-198l-76 70q-10.7 11-25.85 11Q716-117 705-128Zm28-57 40-40-273-273q16-21 24-49.5t8-54.5q0-75-55.5-127T350-782l102 104q9 9 8.5 21.5T451-635L318-510q-9.27 8-21.64 8-12.36 0-20.36-8l-98-97q3 77 54.67 127T354-430q25 0 53-8t49-24l277 277ZM476-484Z',
        'M705-128 447-388q-23 8-46 13t-47 5q-97 0-165-67.5T121-602q0-31 8-60.5t23-55.5l145 145 92-86-149-149q26-15 55-23.5t59-8.5q99 0 168.5 69.5T592-602q0 24-5 47t-13 46l259 258q11 11 11 26.5T833-198l-76 70q-11 11-26 11t-26-11Z',
    ),
    'cancel': (
        'm330-288 150-150 150 150 42-42-150-150 150-150-42-42-150 150-150-150-42 42 150 150-150 150 42 42ZM480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Zm0-60q142 0 241-99.5T820-480q0-142-99-241t-241-99q-141 0-240.5 99T140-480q0 141 99.5 240.5T480-140Zm0-340Z',
        'm330-288 150-150 150 150 42-42-150-150 150-150-42-42-150 150-150-150-42 42 150 150-150 150 42 42ZM480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Z',
    ),
    'check': (
        'M378-246 154-470l43-43 181 181 384-384 43 43-427 427Z',
        'M378-246 154-470l43-43 181 181 384-384 43 43-427 427Z',
    ),
    'check_box': (
        'm419-321 289-289-43-43-246 246-119-119-43 43 162 162ZM180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Zm0-60h600v-600H180v600Zm0-600v600-600Z',
        'm419-321 289-290-43-43-246 247-119-119-43 43 162 162ZM180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Z',
    ),
    'check_circle': (
        'm421-298 283-283-46-45-237 237-120-120-45 45 165 166Zm59 218q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Zm0-60q142 0 241-99.5T820-480q0-142-99-241t-241-99q-141 0-240.5 99T140-480q0 141 99.5 240.5T480-140Zm0-340Z',
        'm421-298 283-283-46-45-237 237-120-120-45 45 165 166Zm59 218q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Z',
    ),
    'checklist': (
        'M222-214 80-356l42-42 100 99 179-179 42 43-221 221Zm0-320L80-676l42-42 100 99 179-179 42 43-221 221Zm298 244v-60h360v60H520Zm0-320v-60h360v60H520Z',
        'M222-214 80-356l42-42 100 99 179-179 42 43-221 221Zm0-320L80-676l42-42 100 99 179-179 42 43-221 221Zm298 244v-60h360v60H520Zm0-320v-60h360v60H520Z',
    ),
    'chevron_right': (
        'M530-481 332-679l43-43 241 241-241 241-43-43 198-198Z',
        'M530-481 332-679l43-43 241 241-241 241-43-43 198-198Z',
    ),
    'close': (
        'm249-207-42-42 231-231-231-231 42-42 231 231 231-231 42 42-231 231 231 231-42 42-231-231-231 231Z',
        'm249-207-42-42 231-231-231-231 42-42 231 231 231-231 42 42-231 231 231 231-42 42-231-231-231 231Z',
    ),
    'closed_caption': (
        'M180-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h600q24 0 42 18t18 42v520q0 24-18 42t-42 18H180Zm0-60h600v-520H180v520Zm90-141h142q12.75 0 21.38-8.63Q442-378.25 442-391v-42h-50v22H290v-138h102v22h50v-42q0-12.75-8.62-21.38Q424.75-599 412-599H270q-12.75 0-21.37 8.62Q240-581.75 240-569v178q0 12.75 8.63 21.37Q257.25-361 270-361Zm279 0h142q12 0 21-9t9-21v-42h-50v22H569v-138h102v22h50v-42q0-12-9-21t-21-9H549q-12 0-21 9t-9 21v178q0 12 9 21t21 9ZM180-220v-520 520Z',
        'M180-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h600q24 0 42 18t18 42v520q0 24-18 42t-42 18H180Zm90-201h142q12.75 0 21.38-8.63Q442-378.25 442-391v-42h-50v22H290v-138h102v22h50v-42q0-12.75-8.62-21.38Q424.75-599 412-599H270q-12.75 0-21.37 8.62Q240-581.75 240-569v178q0 12.75 8.63 21.37Q257.25-361 270-361Zm279 0h142q12 0 21-9t9-21v-42h-50v22H569v-138h102v22h50v-42q0-12-9-21t-21-9H549q-12 0-21 9t-9 21v178q0 12 9 21t21 9Z',
    ),
    'content_copy': (
        'M300-200q-24 0-42-18t-18-42v-560q0-24 18-42t42-18h440q24 0 42 18t18 42v560q0 24-18 42t-42 18H300Zm0-60h440v-560H300v560ZM180-80q-24 0-42-18t-18-42v-620h60v620h500v60H180Zm120-180v-560 560Z',
        'M300-200q-24 0-42-18t-18-42v-560q0-24 18-42t42-18h440q24 0 42 18t18 42v560q0 24-18 42t-42 18H300ZM180-80q-24 0-42-18t-18-42v-620h60v620h500v60H180Z',
    ),
    'content_cut': (
        'M782-114 481-415 364-298q11 17 13.5 33t2.5 35q0 64-43 107T230-80q-64 0-107-43T80-230q0-64 43-107t107-43q18 0 35.5 5t36.5 15l116-116-118-118q-17 8-34.5 11t-35.5 3q-64 0-107-43T80-730q0-64 43-107t107-43q64 0 107 43t43 107q0 19-2.5 36T367-662l514 514v34h-99ZM599-527l-66-66 249-249h99v33L599-527ZM294-666q26-26 26-64t-26-64q-26-26-64-26t-64 26q-26 26-26 64t26 64q26 26 64 26t64-26Zm202.5 203.5Q502-468 502-476t-5.5-13.5Q491-495 483-495t-13.5 5.5Q464-484 464-476t5.5 13.5Q475-457 483-457t13.5-5.5ZM294-166q26-26 26-64t-26-64q-26-26-64-26t-64 26q-26 26-26 64t26 64q26 26 64 26t64-26Z',
        'M782-114 481-415 364-298q11 17 13.5 33t2.5 35q0 64-43 107T230-80q-64 0-107-43T80-230q0-64 43-107t107-43q18 0 35.5 5t36.5 15l116-116-118-118q-17 8-34.5 11t-35.5 3q-64 0-107-43T80-730q0-64 43-107t107-43q64 0 107 43t43 107q0 19-2.5 36T367-662l514 514v34h-99ZM599-527l-66-66 249-249h99v33L599-527ZM294-666q26-26 26-64t-26-64q-26-26-64-26t-64 26q-26 26-26 64t26 64q26 26 64 26t64-26Zm202.5 203.5Q502-468 502-476t-5.5-13.5Q491-495 483-495t-13.5 5.5Q464-484 464-476t5.5 13.5Q475-457 483-457t13.5-5.5ZM294-166q26-26 26-64t-26-64q-26-26-64-26t-64 26q-26 26-26 64t26 64q26 26 64 26t64-26Z',
    ),
    'content_paste': (
        'M180-120q-26 0-43-17t-17-43v-600q0-26 17-43t43-17h202q7-35 34.5-57.5T480-920q36 0 63.5 22.5T578-840h202q26 0 43 17t17 43v600q0 26-17 43t-43 17H180Zm0-60h600v-600h-60v90H240v-90h-60v600Zm328.5-611.5Q520-803 520-820t-11.5-28.5Q497-860 480-860t-28.5 11.5Q440-837 440-820t11.5 28.5Q463-780 480-780t28.5-11.5Z',
        'M180-120q-26 0-43-17t-17-43v-600q0-26 17-43t43-17h202q7-35 34.5-57.5T480-920q36 0 63.5 22.5T578-840h202q26 0 43 17t17 43v600q0 26-17 43t-43 17H180Zm0-60h600v-600h-60v90H240v-90h-60v600Zm328.5-611.5Q520-803 520-820t-11.5-28.5Q497-860 480-860t-28.5 11.5Q440-837 440-820t11.5 28.5Q463-780 480-780t28.5-11.5Z',
    ),
    'cookie': (
        'M480.27-80q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.5Q80-398 80-480q0-83 31.5-155.5T197-763q54-55 126-86.5T475.56-881q19.44 0 38.44 1.5 19 1.5 38 5.5-6 40 6.5 78.5t39 68q26.5 29.5 66.5 45t89 9.5q-7 63 22 109t104 53q1 9 1 18v17q0 81.38-31.5 153.34Q817-250.71 763-196.62t-127 85.36Q563-80 480.27-80Zm-60.15-478Q446-558 464-576.12q18-18.12 18-44T463.88-664q-18.12-18-44-18T376-663.88q-18 18.12-18 44T376.12-576q18.12 18 44 18Zm-80 200Q366-358 384-376.12q18-18.12 18-44T383.88-464q-18.12-18-44-18T296-463.88q-18 18.12-18 44T296.12-376q18.12 18 44 18ZM600-320q17 0 28.5-11.5T640-360q0-17-11.5-28.5T600-400q-17 0-28.5 11.5T560-360q0 17 11.5 28.5T600-320ZM480-140q142 0 236-93.5T821-464q-54-20-87.5-59.5T692-614q-81-11-136.5-70T492-821q-74-3-138.5 24t-112 74Q194-676 167-612.5T140-480q0 142 99 241t241 99Zm1-345Z',
        'M480.27-80q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.5Q80-398 80-480q0-83 31.5-155.5T197-763q54-55 126-86.5T475.56-881q19.44 0 38.44 1.5 19 1.5 38 5.5-6 40 6.5 78.5t39 68q26.5 29.5 66.5 45t89 9.5q-7 63 22 109t104 53q1 9 1 18v17q0 81.38-31.5 153.34Q817-250.71 763-196.62t-127 85.36Q563-80 480.27-80Zm-60.15-478Q446-558 464-576.12q18-18.12 18-44T463.88-664q-18.12-18-44-18T376-663.88q-18 18.12-18 44T376.12-576q18.12 18 44 18Zm-80 200Q366-358 384-376.12q18-18.12 18-44T383.88-464q-18.12-18-44-18T296-463.88q-18 18.12-18 44T296.12-376q18.12 18 44 18ZM600-320q17 0 28.5-11.5T640-360q0-17-11.5-28.5T600-400q-17 0-28.5 11.5T560-360q0 17 11.5 28.5T600-320Z',
    ),
    'crop': (
        'M695-40v-165H265q-24 0-42-18t-18-42v-430H40v-60h165v-165h60v655h655v60H755v165h-60Zm0-285v-370H325v-60h370q24 0 42 18t18 42v370h-60Z',
        'M695-40v-165H265q-24 0-42-18t-18-42v-430H40v-60h165v-165h60v655h655v60H755v165h-60Zm0-285v-370H325v-60h370q24 0 42 18t18 42v370h-60Z',
    ),
    'dark_mode': (
        'M480-120q-150 0-255-105T120-480q0-150 105-255t255-105q8 0 17 .5t23 1.5q-36 32-56 79t-20 99q0 90 63 153t153 63q52 0 99-18.5t79-51.5q1 12 1.5 19.5t.5 14.5q0 150-105 255T480-120Zm0-60q109 0 190-67.5T771-406q-25 11-53.67 16.5Q688.67-384 660-384q-114.69 0-195.34-80.66Q384-545.31 384-660q0-24 5-51.5t18-62.5q-98 27-162.5 109.5T180-480q0 125 87.5 212.5T480-180Zm-4-297Z',
        'M480-120q-150 0-255-105T120-480q0-150 105-255t255-105q8 0 17 .5t23 1.5q-36 32-56 79t-20 99q0 90 63 153t153 63q52 0 99-18.5t79-51.5q1 12 1.5 19.5t.5 14.5q0 150-105 255T480-120Z',
    ),
    'data_object': (
        'M570-160v-60h120q21 0 35.5-14.38Q740-248.75 740-270v-100q0-37 22.5-66t57.5-40v-8q-35-10-57.5-39.5T740-590v-100q0-21.25-14.37-35.63Q711.25-740 690-740H570v-60h120q46 0 78 32.08 32 32.09 32 77.92v100q0 21.25 14.38 35.62Q828.75-540 850-540h30v120h-30q-21.25 0-35.62 14.37Q800-391.25 800-370v100q0 45.83-32.08 77.92Q735.83-160 690-160H570Zm-300 0q-46 0-78-32.08-32-32.09-32-77.92v-100q0-21.25-14.37-35.63Q131.25-420 110-420H80v-120h30q21.25 0 35.63-14.38Q160-568.75 160-590v-100q0-45.83 32.08-77.92Q224.17-800 270-800h120v60H270q-21 0-35.5 14.37Q220-711.25 220-690v100q0 37-22.5 66.5T140-484v8q35 11 57.5 40t22.5 66v100q0 21.25 14.38 35.62Q248.75-220 270-220h120v60H270Z',
        'M570-160v-60h120q21 0 35.5-14.38Q740-248.75 740-270v-100q0-37 22.5-66t57.5-40v-8q-35-10-57.5-39.5T740-590v-100q0-21.25-14.37-35.63Q711.25-740 690-740H570v-60h120q46 0 78 32.08 32 32.09 32 77.92v100q0 21.25 14.38 35.62Q828.75-540 850-540h30v120h-30q-21.25 0-35.62 14.37Q800-391.25 800-370v100q0 45.83-32.08 77.92Q735.83-160 690-160H570Zm-300 0q-46 0-78-32.08-32-32.09-32-77.92v-100q0-21.25-14.37-35.63Q131.25-420 110-420H80v-120h30q21.25 0 35.63-14.38Q160-568.75 160-590v-100q0-45.83 32.08-77.92Q224.17-800 270-800h120v60H270q-21 0-35.5 14.37Q220-711.25 220-690v100q0 37-22.5 66.5T140-484v8q35 11 57.5 40t22.5 66v100q0 21.25 14.38 35.62Q248.75-220 270-220h120v60H270Z',
    ),
    'delete': (
        'M261-120q-24.75 0-42.37-17.63Q201-155.25 201-180v-570h-41v-60h188v-30h264v30h188v60h-41v570q0 24-18 42t-42 18H261Zm438-630H261v570h438v-570ZM367-266h60v-399h-60v399Zm166 0h60v-399h-60v399ZM261-750v570-570Z',
        'M261-120q-24 0-42-18t-18-42v-570h-41v-60h188v-30h264v30h188v60h-41v570q0 24-18 42t-42 18H261Zm106-146h60v-399h-60v399Zm166 0h60v-399h-60v399Z',
    ),
    'description': (
        'M319-250h322v-60H319v60Zm0-170h322v-60H319v60ZM220-80q-24 0-42-18t-18-42v-680q0-24 18-42t42-18h361l219 219v521q0 24-18 42t-42 18H220Zm331-554v-186H220v680h520v-494H551ZM220-820v186-186 680-680Z',
        'M319-250h322v-60H319v60Zm0-170h322v-60H319v60ZM220-80q-24 0-42-18t-18-42v-680q0-24 18-42t42-18h361l219 219v521q0 24-18 42t-42 18H220Zm331-554h189L551-820v186Z',
    ),
    'desktop_windows': (
        'M334-120v-60h86v-100H140q-24 0-42-18t-18-42v-440q0-24 18-42t42-18h680q24 0 42 18t18 42v440q0 24-18 42t-42 18H540v100h86v60H334ZM140-340h680v-440H140v440Zm0 0v-440 440Z',
        'M335-120v-60h86v-100H141q-24 0-42-18t-18-42v-440q0-24 18-42t42-18h680q24 0 42 18t18 42v440q0 24-18 42t-42 18H541v100h86v60H335Z',
    ),
    'done_all': (
        'M294-242 70-466l43-43 181 181 43 43-43 43Zm170 0L240-466l43-43 181 181 384-384 43 43-427 427Zm0-170-43-43 257-257 43 43-257 257Z',
        'M294-242 70-466l43-43 181 181 43 43-43 43Zm170 0L240-466l43-43 181 181 384-384 43 43-427 427Zm0-170-43-43 257-257 43 43-257 257Z',
    ),
    'download': (
        'M480-313 287-506l43-43 120 120v-371h60v371l120-120 43 43-193 193ZM220-160q-24 0-42-18t-18-42v-143h60v143h520v-143h60v143q0 24-18 42t-42 18H220Z',
        'M480-313 287-506l43-43 120 120v-371h60v371l120-120 43 43-193 193ZM220-160q-24 0-42-18t-18-42v-143h60v143h520v-143h60v143q0 24-18 42t-42 18H220Z',
    ),
    'edit': (
        'M180-180h44l472-471-44-44-472 471v44Zm-60 60v-128l575-574q8-8 19-12.5t23-4.5q11 0 22 4.5t20 12.5l44 44q9 9 13 20t4 22q0 11-4.5 22.5T823-694L248-120H120Zm659-617-41-41 41 41Zm-105 64-22-22 44 44-22-22Z',
        'M120-120v-128l575-574q8-8 19-12.5t23-4.5q11 0 22 4.5t20 12.5l44 44q9 9 13 20t4 22q0 11-4.5 22.5T823-694L248-120H120Zm619-577 40-40-41-41-40 40 41 41Z',
    ),
    'edit_square': (
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h405l-60 60H180v600h600v-348l60-60v408q0 24-18 42t-42 18H180Zm300-360ZM360-360v-170l382-382q9-9 20-13t22-4q11 0 22.32 4.5Q817.63-920 827-911l83 84q8.61 8.96 13.3 19.78 4.7 10.83 4.7 22.02 0 11.2-4.5 22.7T910-742L530-360H360Zm508-425-84-84 84 84ZM420-420h85l253-253-43-42-43-42-252 251v86Zm295-295-43-42 43 42 43 42-43-42Z',
        'M360-360v-170l382-382q9-9 20-13t22-4q11 0 22.5 4.5T827-911l83 84q9 9 13.5 20t4.5 22q0 11-4.5 22.5T910-742L530-360H360Zm440-355 68-70-84-84-69 69 85 85ZM180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h405L300-555v255h252l288-288v408q0 24-18 42t-42 18H180Z',
    ),
    'error': (
        'M503.5-289.48q9.5-9.48 9.5-23.5t-9.48-23.52q-9.48-9.5-23.5-9.5t-23.52 9.48q-9.5 9.48-9.5 23.5t9.48 23.52q9.48 9.5 23.5 9.5t23.52-9.48ZM453-433h60v-253h-60v253Zm27.27 353q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.34Q80-397.68 80-480.5t31.5-155.66Q143-709 197.5-763t127.34-85.5Q397.68-880 480.5-880t155.66 31.5Q709-817 763-763t85.5 127Q880-563 880-480.27q0 82.74-31.5 155.5Q817-252 763-197.68q-54 54.31-127 86Q563-80 480.27-80Zm.23-60Q622-140 721-239.5t99-241Q820-622 721.19-721T480-820q-141 0-240.5 98.81T140-480q0 141 99.5 240.5t241 99.5Zm-.5-340Z',
        'M503.5-289.48q9.5-9.48 9.5-23.5t-9.48-23.52q-9.48-9.5-23.5-9.5t-23.52 9.48q-9.5 9.48-9.5 23.5t9.48 23.52q9.48 9.5 23.5 9.5t23.52-9.48ZM453-433h60v-253h-60v253Zm27.27 353q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.34Q80-397.68 80-480.5t31.5-155.66Q143-709 197.5-763t127.34-85.5Q397.68-880 480.5-880t155.66 31.5Q709-817 763-763t85.5 127Q880-563 880-480.27q0 82.74-31.5 155.5Q817-252 763-197.68q-54 54.31-127 86Q563-80 480.27-80Z',
    ),
    'event_upcoming': (
        'M566-80v-60h214v-430H180v220h-60v-410q0-24 18-42t42-18h65v-60h65v60h340v-60h65v60h65q24 0 42 18t18 42v620q0 24-18 42t-42 18H566ZM320-14l-42-42 113-114H50v-60h341L278-344l42-42 186 186L320-14ZM180-630h600v-130H180v130Zm0 0v-130 130Z',
        'M566-80v-60h214v-430H180v220h-60v-410q0-24 18-42t42-18h65v-60h65v60h340v-60h65v60h65q24 0 42 18t18 42v620q0 24-18 42t-42 18H566ZM320-14l-42-42 113-114H50v-60h341L278-344l42-42 186 186L320-14Z',
    ),
    'file_copy': (
        'M780-160H260q-24 0-42-18t-18-42v-640q0-24 18-42t42-18h348l232 232v468q0 24-18 42t-42 18ZM578-662v-198H260v640h520v-442H578ZM140-40q-24 0-42-18t-18-42v-619h60v619h498v60H140Zm120-820v198-198 640-640Z',
        'M140-40q-24 0-42-18t-18-42v-619h60v619h498v60H140Zm120-120q-24 0-42-18t-18-42v-640q0-24 18-42t42-18h348l232 232v468q0 24-18 42t-42 18H260Zm318-502h202L578-860v198Z',
    ),
    'filter_alt': (
        'M440-160q-17 0-28.5-11.5T400-200v-240L161-745q-14-17-4-36t31-19h584q21 0 31 19t-4 36L560-440v240q0 17-11.5 28.5T520-160h-80Zm40-276 240-304H240l240 304Zm0 0Z',
        'M440-160q-17 0-28.5-11.5T400-200v-240L161-745q-14-17-4-36t31-19h584q21 0 31 19t-4 36L560-440v240q0 17-11.5 28.5T520-160h-80Z',
    ),
    'folder': (
        'M140-160q-24 0-42-18.5T80-220v-520q0-23 18-41.5t42-18.5h281l60 60h339q23 0 41.5 18.5T880-680v460q0 23-18.5 41.5T820-160H140Zm0-60h680v-460H456l-60-60H140v520Zm0 0v-520 520Z',
        'M140-160q-24 0-42-18.5T80-220v-520q0-23 18-41.5t42-18.5h281l60 60h339q23 0 41.5 18.5T880-680v460q0 23-18.5 41.5T820-160H140Z',
    ),
    'folder_open': (
        'M140-160q-23 0-41.5-18.5T80-220v-520q0-23 18.5-41.5T140-800h281l60 60h339q23 0 41.5 18.5T880-680H455l-60-60H140v520l102-400h698L833-206q-6 24-22 35t-41 11H140Zm63-60h572l84-340H287l-84 340Zm0 0 84-340-84 340Zm-63-460v-60 60Z',
        'M140-160q-23 0-41.5-18.5T80-220v-520q0-23 18.5-41.5T140-800h281l60 60h339q23 0 41.5 18.5T880-680H140v460l102-400h698L833-206q-6 24-22 35t-41 11H140Z',
    ),
    'format_list_bulleted': (
        'M377-198v-60h463v60H377Zm0-252v-60h463v60H377Zm0-253v-60h463v60H377ZM189-161q-28.05 0-48.02-19Q121-199 121-227.5t19.5-48q19.5-19.5 48-19.5t47.5 19.98q19 19.97 19 48.02 0 27.23-19.39 46.61Q216.23-161 189-161Zm0-252q-28.05 0-48.02-19.5Q121-452 121-480t19.98-47.5Q160.95-547 189-547q27.23 0 46.61 19.5Q255-508 255-480t-19.39 47.5Q216.23-413 189-413Zm-48.5-272.5Q121-705 121-733t19.5-47.5Q160-800 188-800t47.5 19.5Q255-761 255-733t-19.5 47.5Q216-666 188-666t-47.5-19.5Z',
        'M377-198v-60h463v60H377Zm0-252v-60h463v60H377Zm0-253v-60h463v60H377ZM189-161q-28.05 0-48.02-19Q121-199 121-227.5t19.5-48q19.5-19.5 48-19.5t47.5 19.98q19 19.97 19 48.02 0 27.23-19.39 46.61Q216.23-161 189-161Zm0-252q-28.05 0-48.02-19.5Q121-452 121-480t19.98-47.5Q160.95-547 189-547q27.23 0 46.61 19.5Q255-508 255-480t-19.39 47.5Q216.23-413 189-413Zm-48.5-272.5Q121-705 121-733t19.5-47.5Q160-800 188-800t47.5 19.5Q255-761 255-733t-19.5 47.5Q216-666 188-666t-47.5-19.5Z',
    ),
    'graphic_eq': (
        'M285-240v-480h60v480h-60ZM450-80v-800h60v800h-60ZM120-400v-160h60v160h-60Zm495 160v-480h60v480h-60Zm165-160v-160h60v160h-60Z',
        'M285-240v-480h60v480h-60ZM450-80v-800h60v800h-60ZM120-400v-160h60v160h-60Zm495 160v-480h60v480h-60Zm165-160v-160h60v160h-60Z',
    ),
    'grid_view': (
        'M120-510v-330h330v330H120Zm0 390v-330h330v330H120Zm390-390v-330h330v330H510Zm0 390v-330h330v330H510ZM180-570h210v-210H180v210Zm390 0h210v-210H570v210Zm0 390h210v-210H570v210Zm-390 0h210v-210H180v210Zm390-390Zm0 180Zm-180 0Zm0-180Z',
        'M120-510v-330h330v330H120Zm0 390v-330h330v330H120Zm390-390v-330h330v330H510Zm0 390v-330h330v330H510Z',
    ),
    'hard_drive': (
        'M140-260h680v-280H140v280Zm575.5-104.62q14.5-14.62 14.5-35.5 0-20.88-14.62-35.38-14.62-14.5-35.5-14.5-20.88 0-35.38 14.62-14.5 14.62-14.5 35.5 0 20.88 14.62 35.38 14.62 14.5 35.5 14.5 20.88 0 35.38-14.62ZM880-600h-85L695-700H265L165-600H80l142-142q8-8 19.28-13 11.28-5 23.72-5h430q12.44 0 23.72 5T738-742l142 142ZM140-200q-24.75 0-42.37-17.63Q80-235.25 80-260v-340h800v340q0 24.75-17.62 42.37Q844.75-200 820-200H140Z',
        'M680-330q20 0 35-14.5t15-35.5q0-20-15-35t-35-15q-21 0-35.5 15T630-380q0 21 14.5 35.5T680-330ZM80-570l142-172q8-9 19-13.5t23-4.5h431q12 0 23 4.5t19 13.5l143 172H80Zm60 370q-26 0-43-17t-17-43v-250h800v250q0 26-17.5 43T820-200H140Z',
    ),
    'headphones': (
        'M328-120H180q-24 0-42-18t-18-42v-300q0-75 28.5-140.5t77-114q48.5-48.5 114-77T480-840q75 0 140.5 28.5t114 77q48.5 48.5 77 114T840-480v300q0 24-18 42t-42 18H632v-296h148v-64q0-125.36-87.5-212.68Q605-780 480-780t-212.5 87.32Q180-605.36 180-480v64h148v296Zm-60-236h-88v176h88v-176Zm424 0v176h88v-176h-88Zm-424 0h-88 88Zm424 0h88-88Z',
        'M328-120H180q-24 0-42-18t-18-42v-300q0-75 28.5-140.5t77-114q48.5-48.5 114-77T480-840q75 0 140.5 28.5t114 77q48.5 48.5 77 114T840-480v300q0 24-18 42t-42 18H632v-296h148v-64q0-125-87.5-212.5T480-780q-125 0-212.5 87.5T180-480v64h148v296Z',
    ),
    'help': (
        'M511-258q11-11 11-27t-11-27q-11-11-27-11t-27 11q-11 11-11 27t11 27q11 11 27 11t27-11Zm-62-135h59q0-26 6.5-47.5T555-490q31-26 44-51t13-55q0-53-34.5-85T486-713q-49 0-86.5 24.5T345-621l53 20q11-28 33-43.5t52-15.5q34 0 55 18.5t21 47.5q0 22-13 41.5T508-512q-30 26-44.5 51.5T449-393Zm31 313q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Zm0-60q142 0 241-99.5T820-480q0-142-99-241t-241-99q-141 0-240.5 99T140-480q0 141 99.5 240.5T480-140Zm0-340Z',
        'M511-258q11-11 11-27t-11-27q-11-11-27-11t-27 11q-11 11-11 27t11 27q11 11 27 11t27-11Zm-62-135h59q0-26 6.5-47.5T555-490q31-26 44-51t13-55q0-53-34.5-85T486-713q-49 0-86.5 24.5T345-621l53 20q11-28 33-43.5t52-15.5q34 0 55 18.5t21 47.5q0 22-13 41.5T508-512q-30 26-44.5 51.5T449-393Zm31 313q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Z',
    ),
    'history': (
        'M477-120q-149 0-253-105.5T120-481h60q0 125 86 213t211 88q127 0 215-89t88-216q0-124-89-209.5T477-780q-68 0-127.5 31T246-667h105v60H142v-208h60v106q52-61 123.5-96T477-840q75 0 141 28t115.5 76.5Q783-687 811.5-622T840-482q0 75-28.5 141t-78 115Q684-177 618-148.5T477-120Zm128-197L451-469v-214h60v189l137 134-43 43Z',
        'M477-120q-149 0-253-105.5T120-481h60q0 125 86 213t211 88q127 0 215-89t88-216q0-124-89-209.5T477-780q-68 0-127.5 31T246-667h105v60H142v-208h60v106q52-61 123.5-96T477-840q75 0 141 28t115.5 76.5Q783-687 811.5-622T840-482q0 75-28.5 141t-78 115Q684-177 618-148.5T477-120Zm128-197L451-469v-214h60v189l137 134-43 43Z',
    ),
    'home': (
        'M220-180h150v-250h220v250h150v-390L480-765 220-570v390Zm-60 60v-480l320-240 320 240v480H530v-250H430v250H160Zm320-353Z',
        'M160-120v-480l320-240 320 240v480H560v-280H400v280H160Z',
    ),
    'image': (
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Zm0-60h600v-600H180v600Zm56-97h489L578-473 446-302l-93-127-117 152Zm-56 97v-600 600Z',
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Zm56-157h489L578-473 446-302l-93-127-117 152Z',
    ),
    'image_search': (
        'M237-277h487L577-472 447-302l-93-126-117 151Zm-57 157q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h213v60H180v600h600v-272l60 60v212q0 24-18 42t-42 18H180Zm300-360Zm395 38L742-575q-21 14-41.5 20.5T652-548q-70 0-118-48t-48-118q0-70 48-118t118-48q70 0 118 48t48 118q0 28-8 53t-22 46l130 130-43 43ZM652-608q46 0 76-30t30-76q0-46-30-76t-76-30q-46 0-76 30t-30 76q0 46 30 76t76 30Z',
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h283q-19 28-28 60t-9 66q0 96 65 161t161 65q23 0 42.5-3.5T731-502l109 110v212q0 24-18 42t-42 18H180Zm695-322L742-575q-21 14-41.5 20.5T652-548q-70 0-118-48t-48-118q0-70 48-118t118-48q70 0 118 48t48 118q0 28-8 53t-22 46l130 130-43 43ZM652-608q46 0 76-30t30-76q0-46-30-76t-76-30q-46 0-76 30t-30 76q0 46 30 76t76 30ZM237-277h487L577-472 447-302l-93-126-117 151Z',
    ),
    'inbox': (
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Zm0-60h600v-136H634q-26 40-67.5 61.5T480-233q-45 0-86.5-21.5T326-316H180v136Zm374-136.5q33-23.5 56-59.5h170v-404H180v404h170q23 36 56.25 59.5 33.24 23.5 74 23.5Q521-293 554-316.5ZM180-180h600-600Z',
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Zm374-196.5q33-23.5 56-59.5h170v-404H180v404h170q23 36 56 59.5t74 23.5q41 0 74-23.5Z',
    ),
    'info': (
        'M453-280h60v-240h-60v240Zm50.5-323.2q9.5-9.2 9.5-22.8 0-14.45-9.48-24.22-9.48-9.78-23.5-9.78t-23.52 9.78Q447-640.45 447-626q0 13.6 9.48 22.8 9.48 9.2 23.5 9.2t23.52-9.2ZM480.27-80q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.34Q80-397.68 80-480.5t31.5-155.66Q143-709 197.5-763t127.34-85.5Q397.68-880 480.5-880t155.66 31.5Q709-817 763-763t85.5 127Q880-563 880-480.27q0 82.74-31.5 155.5Q817-252 763-197.68q-54 54.31-127 86Q563-80 480.27-80Zm.23-60Q622-140 721-239.5t99-241Q820-622 721.19-721T480-820q-141 0-240.5 98.81T140-480q0 141 99.5 240.5t241 99.5Zm-.5-340Z',
        'M453-280h60v-240h-60v240Zm50.5-323.2q9.5-9.2 9.5-22.8 0-14.45-9.48-24.22-9.48-9.78-23.5-9.78t-23.52 9.78Q447-640.45 447-626q0 13.6 9.48 22.8 9.48 9.2 23.5 9.2t23.52-9.2ZM480.27-80q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.34Q80-397.68 80-480.5t31.5-155.66Q143-709 197.5-763t127.34-85.5Q397.68-880 480.5-880t155.66 31.5Q709-817 763-763t85.5 127Q880-563 880-480.27q0 82.74-31.5 155.5Q817-252 763-197.68q-54 54.31-127 86Q563-80 480.27-80Z',
    ),
    'key': (
        'M232-432q-20-20-20-48t20-48q20-20 48-20t48 20q20 20 20 48t-20 48q-20 20-48 20t-48-20Zm48 192q-100 0-170-70T40-480q0-100 70-170t170-70q72 0 126 34t85 103h356l113 113-167 153-88-64-88 64-75-60h-51q-25 60-78.5 98.5T280-240Zm0-60q58 0 107-38.5t63-98.5h114l54 45 88-63 82 62 85-79-51-51H450q-12-56-60-96.5T280-660q-75 0-127.5 52.5T100-480q0 75 52.5 127.5T280-300Z',
        'M371.5-388.5Q409-426 409-480t-37.5-91.5Q334-609 280-609t-91.5 37.5Q151-534 151-480t37.5 91.5Q226-351 280-351t91.5-37.5ZM280-240q-100 0-170-70T40-480q0-100 70-170t170-70q85 0 142.5 46.5T503-555h344l73 73-127 146-103-84-84 84-71-71h-32q-19 75-80.5 121T280-240Z',
    ),
    'keyboard': (
        'M140-200q-24 0-42-18.5T80-260v-440q0-24 18-42t42-18h680q24 0 42 18t18 42v440q0 23-18 41.5T820-200H140Zm0-60h680v-440H140v440Zm160-65h360v-60H300v60Zm-97-125h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60ZM203-575h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60ZM140-260v-440 440Z',
        'M140-200q-24 0-42-18.5T80-260v-440q0-24 18-42t42-18h680q24 0 42 18t18 42v440q0 23-18 41.5T820-200H140Zm160-125h360v-60H300v60Zm-97-125h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60ZM203-575h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60Zm124 0h60v-60h-60v60Zm123 0h60v-60h-60v60Z',
    ),
    'keyboard_arrow_down': (
        'M480-344 240-584l43-43 197 197 197-197 43 43-240 240Z',
        'M480-344 240-584l43-43 197 197 197-197 43 43-240 240Z',
    ),
    'keyboard_arrow_up': (
        'M480-554 283-357l-43-43 240-240 240 240-43 43-197-197Z',
        'M480-554 283-357l-43-43 240-240 240 240-43 43-197-197Z',
    ),
    'keyboard_command_key': (
        'M249.9-120q-53.9 0-91.9-38.1-38-38.1-38-92t38.07-91.9q38.07-38 91.93-38h70v-200h-70q-53.86 0-91.93-38.1-38.07-38.1-38.07-92t38.1-91.9q38.1-38 92-38t91.9 38.07q38 38.07 38 91.93v70h200v-70q0-53.86 38.1-91.93 38.1-38.07 92-38.07t91.9 38.1q38 38.1 38 92T801.93-618q-38.07 38-91.93 38h-70v200h70q53.86 0 91.93 38.1 38.07 38.1 38.07 92T801.9-158q-38.1 38-92 38T618-158.07q-38-38.07-38-91.93v-70H380v70q0 53.86-38.1 91.93-38.1 38.07-92 38.07Zm-.02-60q29.12 0 49.62-20.42Q320-220.83 320-250v-70h-70q-29.17 0-49.58 20.38Q180-279.24 180-250.12t20.38 49.62q20.38 20.5 49.5 20.5Zm460 0q29.12 0 49.62-20.38 20.5-20.38 20.5-49.5t-20.42-49.62Q739.17-320 710-320h-70v70q0 29.17 20.38 49.58Q680.76-180 709.88-180ZM380-380h200v-200H380v200ZM250-640h70v-70q0-29.17-20.38-49.58Q279.24-780 250.12-780t-49.62 20.38q-20.5 20.38-20.5 49.5t20.42 49.62Q220.83-640 250-640Zm390 0h70q29.17 0 49.58-20.38Q780-680.76 780-709.88t-20.38-49.62q-20.38-20.5-49.5-20.5t-49.62 20.42Q640-739.17 640-710v70Z',
        'M249.9-120q-53.9 0-91.9-38.1-38-38.1-38-92t38.07-91.9q38.07-38 91.93-38h70v-200h-70q-53.86 0-91.93-38.1-38.07-38.1-38.07-92t38.1-91.9q38.1-38 92-38t91.9 38.07q38 38.07 38 91.93v70h200v-70q0-53.86 38.1-91.93 38.1-38.07 92-38.07t91.9 38.1q38 38.1 38 92T801.93-618q-38.07 38-91.93 38h-70v200h70q53.86 0 91.93 38.1 38.07 38.1 38.07 92T801.9-158q-38.1 38-92 38T618-158.07q-38-38.07-38-91.93v-70H380v70q0 53.86-38.1 91.93-38.1 38.07-92 38.07Zm-.02-60q29.12 0 49.62-20.42Q320-220.83 320-250v-70h-70q-29.17 0-49.58 20.38Q180-279.24 180-250.12t20.38 49.62q20.38 20.5 49.5 20.5Zm460 0q29.12 0 49.62-20.38 20.5-20.38 20.5-49.5t-20.42-49.62Q739.17-320 710-320h-70v70q0 29.17 20.38 49.58Q680.76-180 709.88-180ZM380-380h200v-200H380v200ZM250-640h70v-70q0-29.17-20.38-49.58Q279.24-780 250.12-780t-49.62 20.38q-20.5 20.38-20.5 49.5t20.42 49.62Q220.83-640 250-640Zm390 0h70q29.17 0 49.58-20.38Q780-680.76 780-709.88t-20.38-49.62q-20.38-20.5-49.5-20.5t-49.62 20.42Q640-739.17 640-710v70Z',
    ),
    'keyboard_double_arrow_down': (
        'M480-200 240-440l42-42 198 198 198-198 42 42-240 240Zm0-253L240-693l42-42 198 198 198-198 42 42-240 240Z',
        'M480-200 240-440l42-42 198 198 198-198 42 42-240 240Zm0-253L240-693l42-42 198 198 198-198 42 42-240 240Z',
    ),
    'keyboard_double_arrow_up': (
        'm282-225-42-42 240-240 240 240-42 42-198-198-198 198Zm0-253-42-42 240-240 240 240-42 42-198-198-198 198Z',
        'm282-225-42-42 240-240 240 240-42 42-198-198-198 198Zm0-253-42-42 240-240 240 240-42 42-198-198-198 198Z',
    ),
    'language': (
        'M323-111.5Q250-143 196-197t-85-127.5Q80-398 80-482t31-156.5Q142-711 196-765t127-84.5Q396-880 480-880t157 30.5Q710-819 764-765t85 126.5Q880-566 880-482t-31 157.5Q818-251 764-197t-127 85.5Q564-80 480-80t-157-31.5ZM480-138q35-36 58.5-82.5T577-331H384q14 60 37.5 108t58.5 85Zm-85-12q-25-38-43-82t-30-99H172q38 71 88 111.5T395-150Zm171-1q72-23 129.5-69T788-331H639q-13 54-30.5 98T566-151ZM152-391h159q-3-27-3.5-48.5T307-482q0-25 1-44.5t4-43.5H152q-7 24-9.5 43t-2.5 45q0 26 2.5 46.5T152-391Zm221 0h215q4-31 5-50.5t1-40.5q0-20-1-38.5t-5-49.5H373q-4 31-5 49.5t-1 38.5q0 21 1 40.5t5 50.5Zm275 0h160q7-24 9.5-44.5T820-482q0-26-2.5-45t-9.5-43H649q3 35 4 53.5t1 34.5q0 22-1.5 41.5T648-391Zm-10-239h150q-33-69-90.5-115T565-810q25 37 42.5 80T638-630Zm-254 0h194q-11-53-37-102.5T480-820q-32 27-54 71t-42 119Zm-212 0h151q11-54 28-96.5t43-82.5q-75 19-131 64t-91 115Z',
        'M323-111.5Q250-143 196-197t-85-127.5Q80-398 80-482t31-156.5Q142-711 196-765t127-84.5Q396-880 480-880t157 30.5Q710-819 764-765t85 126.5Q880-566 880-482t-31 157.5Q818-251 764-197t-127 85.5Q564-80 480-80t-157-31.5ZM480-138q35-36 58.5-82.5T577-331H384q14 60 37.5 108t58.5 85Zm-85-12q-25-38-43-82t-30-99H172q38 71 88 111.5T395-150Zm171-1q72-23 129.5-69T788-331H639q-13 54-30.5 98T566-151ZM152-391h159q-3-27-3.5-48.5T307-482q0-25 1-44.5t4-43.5H152q-7 24-9.5 43t-2.5 45q0 26 2.5 46.5T152-391Zm221 0h215q4-31 5-50.5t1-40.5q0-20-1-38.5t-5-49.5H373q-4 31-5 49.5t-1 38.5q0 21 1 40.5t5 50.5Zm275 0h160q7-24 9.5-44.5T820-482q0-26-2.5-45t-9.5-43H649q3 35 4 53.5t1 34.5q0 22-1.5 41.5T648-391Zm-10-239h150q-33-69-90.5-115T565-810q25 37 42.5 80T638-630Zm-254 0h194q-11-53-37-102.5T480-820q-32 27-54 71t-42 119Zm-212 0h151q11-54 28-96.5t43-82.5q-75 19-131 64t-91 115Z',
    ),
    'layers': (
        'M480-130 120-410l50-37 310 241 310-241 50 37-360 280Zm0-152L120-562l360-280 360 280-360 280Zm0-301Zm0 225 262-204-262-204-262 204 262 204Z',
        'M480-130 120-410l50-37 310 241 310-241 50 37-360 280Zm0-152L120-562l360-280 360 280-360 280Z',
    ),
    'light_mode': (
        'M579-381q41-41 41-99t-41-99q-41-41-99-41t-99 41q-41 41-41 99t41 99q41 41 99 41t99-41Zm-240.5 42.5Q280-397 280-480t58.5-141.5Q397-680 480-680t141.5 58.5Q680-563 680-480t-58.5 141.5Q563-280 480-280t-141.5-58.5ZM200-450H40v-60h160v60Zm720 0H760v-60h160v60ZM450-760v-160h60v160h-60Zm0 720v-160h60v160h-60ZM262-658l-100-97 43-44 96 100-39 41Zm494 496-98-100 41-41 99 98-42 43Zm-99-537 98-99 44 42-99 98-43-41ZM162-205l99-98 42 42-98 99-43-43Zm318-275Z',
        'M338.5-338.5Q280-397 280-480t58.5-141.5Q397-680 480-680t141.5 58.5Q680-563 680-480t-58.5 141.5Q563-280 480-280t-141.5-58.5ZM200-450H40v-60h160v60Zm720 0H760v-60h160v60ZM450-760v-160h60v160h-60Zm0 720v-160h60v160h-60ZM262-658l-100-97 43-44 96 100-39 41Zm494 496-98-100 41-41 99 98-42 43Zm-99-537 98-99 44 42-99 98-43-41ZM162-205l99-98 42 42-98 99-43-43Z',
    ),
    'link': (
        'M450-280H280q-83 0-141.5-58.5T80-480q0-83 58.5-141.5T280-680h170v60H280q-58.33 0-99.17 40.76-40.83 40.77-40.83 99Q140-422 180.83-381q40.84 41 99.17 41h170v60ZM325-450v-60h310v60H325Zm185 170v-60h170q58.33 0 99.17-40.76 40.83-40.77 40.83-99Q820-538 779.17-579q-40.84-41-99.17-41H510v-60h170q83 0 141.5 58.5T880-480q0 83-58.5 141.5T680-280H510Z',
        'M450-280H280q-83 0-141.5-58.5T80-480q0-83 58.5-141.5T280-680h170v60H280q-58.33 0-99.17 40.76-40.83 40.77-40.83 99Q140-422 180.83-381q40.84 41 99.17 41h170v60ZM325-450v-60h310v60H325Zm185 170v-60h170q58.33 0 99.17-40.76 40.83-40.77 40.83-99Q820-538 779.17-579q-40.84-41-99.17-41H510v-60h170q83 0 141.5 58.5T880-480q0 83-58.5 141.5T680-280H510Z',
    ),
    'lock': (
        'M220-80q-24.75 0-42.37-17.63Q160-115.25 160-140v-434q0-24.75 17.63-42.38Q195.25-634 220-634h70v-96q0-78.85 55.61-134.42Q401.21-920 480.11-920q78.89 0 134.39 55.58Q670-808.85 670-730v96h70q24.75 0 42.38 17.62Q800-598.75 800-574v434q0 24.75-17.62 42.37Q764.75-80 740-80H220Zm0-60h520v-434H220v434Zm314.5-162.03Q557-324.06 557-355q0-30-22.67-54.5t-54.5-24.5q-31.83 0-54.33 24.5t-22.5 55q0 30.5 22.67 52.5t54.5 22q31.83 0 54.33-22.03ZM350-634h260v-96q0-54.17-37.88-92.08-37.88-37.92-92-37.92T388-822.08q-38 37.91-38 92.08v96ZM220-140v-434 434Z',
        'M220-80q-24.75 0-42.37-17.63Q160-115.25 160-140v-434q0-24.75 17.63-42.38Q195.25-634 220-634h70v-96q0-78.85 55.61-134.42Q401.21-920 480.11-920q78.89 0 134.39 55.58Q670-808.85 670-730v96h70q24.75 0 42.38 17.62Q800-598.75 800-574v434q0 24.75-17.62 42.37Q764.75-80 740-80H220Zm314.5-222.03Q557-324.06 557-355q0-30-22.67-54.5t-54.5-24.5q-31.83 0-54.33 24.5t-22.5 55q0 30.5 22.67 52.5t54.5 22q31.83 0 54.33-22.03ZM350-634h260v-96q0-54.17-37.88-92.08-37.88-37.92-92-37.92T388-822.08q-38 37.91-38 92.08v96Z',
    ),
    'mobile': (
        'M260-40q-24.75 0-42.37-17.63Q200-75.25 200-100v-760q0-24 18-42t42-18h438q24.75 0 42.38 17.62Q758-884.75 758-860v150q18 3 30 16.95 12 13.96 12 31.63V-587q0 19-12 33t-30 17v437q0 24.75-17.62 42.37Q722.75-40 698-40H260Zm0-60h438v-760H260v760Zm0 0v-760 760Zm240-629q9-9 9-21t-9-21q-9-9-21-9t-21 9q-9 9-9 21t9 21q9 9 21 9t21-9Z',
        'M260-40q-25 0-42.5-17.5T200-100v-760q0-24 18-42t42-18h438q25 0 42.5 17.5T758-860v150q18 3 30 17t12 32v74q0 19-12 33t-30 17v437q0 25-17.5 42.5T698-40H260Zm240-689q9-9 9-21t-9-21q-9-9-21-9t-21 9q-9 9-9 21t9 21q9 9 21 9t21-9Z',
    ),
    'monitoring': (
        'M120-120v-76l60-60v136h-60Zm165 0v-236l60-60v296h-60Zm165 0v-296l60 61v235h-60Zm165 0v-235l60-60v295h-60Zm165 0v-396l60-60v456h-60ZM120-356v-85l280-278 160 160 280-281v85L560-474 400-634 120-356Z',
        'M120-120v-76l60-60v136h-60Zm165 0v-236l60-60v296h-60Zm165 0v-296l60 61v235h-60Zm165 0v-235l60-60v295h-60Zm165 0v-396l60-60v456h-60ZM120-356v-85l280-278 160 160 280-281v85L560-474 400-634 120-356Z',
    ),
    'more_horiz': (
        'M207.86-432Q188-432 174-446.14t-14-34Q160-500 174.14-514t34-14Q228-528 242-513.86t14 34Q256-460 241.86-446t-34 14Zm272 0Q460-432 446-446.14t-14-34Q432-500 446.14-514t34-14Q500-528 514-513.86t14 34Q528-460 513.86-446t-34 14Zm272 0Q732-432 718-446.14t-14-34Q704-500 718.14-514t34-14Q772-528 786-513.86t14 34Q800-460 785.86-446t-34 14Z',
        'M207.86-432Q188-432 174-446.14t-14-34Q160-500 174.14-514t34-14Q228-528 242-513.86t14 34Q256-460 241.86-446t-34 14Zm272 0Q460-432 446-446.14t-14-34Q432-500 446.14-514t34-14Q500-528 514-513.86t14 34Q528-460 513.86-446t-34 14Zm272 0Q732-432 718-446.14t-14-34Q704-500 718.14-514t34-14Q772-528 786-513.86t14 34Q800-460 785.86-446t-34 14Z',
    ),
    'more_vert': (
        'M479.86-160Q460-160 446-174.14t-14-34Q432-228 446.14-242t34-14Q500-256 514-241.86t14 34Q528-188 513.86-174t-34 14Zm0-272Q460-432 446-446.14t-14-34Q432-500 446.14-514t34-14Q500-528 514-513.86t14 34Q528-460 513.86-446t-34 14Zm0-272Q460-704 446-718.14t-14-34Q432-772 446.14-786t34-14Q500-800 514-785.86t14 34Q528-732 513.86-718t-34 14Z',
        'M479.86-160Q460-160 446-174.14t-14-34Q432-228 446.14-242t34-14Q500-256 514-241.86t14 34Q528-188 513.86-174t-34 14Zm0-272Q460-432 446-446.14t-14-34Q432-500 446.14-514t34-14Q500-528 514-513.86t14 34Q528-460 513.86-446t-34 14Zm0-272Q460-704 446-718.14t-14-34Q432-772 446.14-786t34-14Q500-800 514-785.86t14 34Q528-732 513.86-718t-34 14Z',
    ),
    'movie': (
        'm140-800 74 152h130l-74-152h89l74 152h130l-74-152h89l74 152h130l-74-152h112q24 0 42 18t18 42v520q0 24-18 42t-42 18H140q-24 0-42-18t-18-42v-520q0-24 18-42t42-18Zm0 212v368h680v-368H140Zm0 0v368-368Z',
        'm140-800 74 152h130l-74-152h89l74 152h130l-74-152h89l74 152h130l-74-152h112q24 0 42 18t18 42v520q0 24-18 42t-42 18H140q-24 0-42-18t-18-42v-520q0-24 18-42t42-18Z',
    ),
    'music_note': (
        'M286.5-163.5Q243-207 243-270t43.5-106.5Q330-420 393-420q28 0 50.5 8t39.5 22v-450h234v135H543v435q0 63-43.5 106.5T393-120q-63 0-106.5-43.5Z',
        'M286.5-163.5Q243-207 243-270t43.5-106.5Q330-420 393-420q28 0 50.5 8t39.5 22v-450h234v135H543v435q0 63-43.5 106.5T393-120q-63 0-106.5-43.5Z',
    ),
    'notifications': (
        'M160-200v-60h80v-304q0-84 49.5-150.5T420-798v-22q0-25 17.5-42.5T480-880q25 0 42.5 17.5T540-820v22q81 17 130.5 83.5T720-564v304h80v60H160Zm320-302Zm0 422q-33 0-56.5-23.5T400-160h160q0 33-23.5 56.5T480-80ZM300-260h360v-304q0-75-52.5-127.5T480-744q-75 0-127.5 52.5T300-564v304Z',
        'M160-200v-60h80v-304q0-84 49.5-150.5T420-798v-22q0-25 17.5-42.5T480-880q25 0 42.5 17.5T540-820v22q81 17 130.5 83.5T720-564v304h80v60H160ZM480-80q-33 0-56.5-23.5T400-160h160q0 33-23.5 56.5T480-80Z',
    ),
    'open_in_new': (
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h279v60H180v600h600v-279h60v279q0 24-18 42t-42 18H180Zm202-219-42-43 398-398H519v-60h321v321h-60v-218L382-339Z',
        'M180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h279v60H180v600h600v-279h60v279q0 24-18 42t-42 18H180Zm202-219-42-43 398-398H519v-60h321v321h-60v-218L382-339Z',
    ),
    'package_2': (
        'M450-154v-309L180-619v309l270 156Zm60 0 270-156v-310L510-463v309Zm-60 69L150-258q-14-8-22-22t-8-30v-340q0-16 8-30t22-22l300-173q14-8 30-8t30 8l300 173q14 8 22 22t8 30v340q0 16-8 30t-22 22L510-85q-14 8-30 8t-30-8Zm194-525 102-59-266-154-102 59 266 154Zm-164 96 104-61-267-154-104 60 267 155Z',
        'M450-85v-378L120-654v344q0 16 8 30t22 22L450-85Zm60 0 300-173q14-8 22-22t8-30v-345L510-463v378Zm164-542 133-77-297-171q-14-8-30-8t-30 8l-104 60 328 188ZM480-514l133-78-328-188-132 77 327 189Z',
    ),
    'palette': (
        'M480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-85 32-158t87.5-127q55.5-54 130-84.5T489-880q79 0 150 26.5T763.5-780q53.5 47 85 111.5T880-527q0 108-63 170.5T650-294h-75q-18 0-31 14t-13 31q0 27 14.5 46t14.5 44q0 38-21 58.5T480-80Zm0-400Zm-198 11q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm126-170q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm214 0q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm131 170q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15ZM480-140q11 0 15.5-4.5T500-159q0-14-14.5-26T471-238q0-46 30-81t76-35h73q76 0 123-44.5T820-527q0-132-100-212.5T489-820q-146 0-247.5 98.5T140-480q0 141 99.5 240.5T480-140Z',
        'M480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-84 32-157t87.5-127q55.5-54 130-85T489-880q79 0 150 26.5T763.5-780q53.5 47 85 111.5T880-527q0 108-63 170.5T650-294h-75q-18 0-31 14t-13 31q0 20 14.5 38t14.5 43q0 26-24.5 57T480-80ZM282-469q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm126-170q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm214 0q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Zm131 170q15-15 15-35t-15-35q-15-15-35-15t-35 15q-15 15-15 35t15 35q15 15 35 15t35-15Z',
    ),
    'pause': (
        'M525-200v-560h235v560H525Zm-325 0v-560h235v560H200Zm385-60h115v-440H585v440Zm-325 0h115v-440H260v440Zm0-440v440-440Zm325 0v440-440Z',
        'M555-200v-560h175v560H555Zm-325 0v-560h175v560H230Z',
    ),
    'play_arrow': (
        'M320-203v-560l440 280-440 280Zm60-280Zm0 171 269-171-269-171v342Z',
        'M320-203v-560l440 280-440 280Z',
    ),
    'playlist_play': (
        'M120-330v-60h306v60H120Zm0-165v-60h473v60H120Zm0-165v-60h473v60H120Zm542 540v-322l218 161-218 161Z',
        'M120-330v-60h306v60H120Zm0-165v-60h473v60H120Zm0-165v-60h473v60H120Zm542 540v-322l218 161-218 161Z',
    ),
    'refresh': (
        'M480-160q-133 0-226.5-93.5T160-480q0-133 93.5-226.5T480-800q85 0 149 34.5T740-671v-129h60v254H546v-60h168q-38-60-97-97t-137-37q-109 0-184.5 75.5T220-480q0 109 75.5 184.5T480-220q83 0 152-47.5T728-393h62q-29 105-115 169t-195 64Z',
        'M480-160q-133 0-226.5-93.5T160-480q0-133 93.5-226.5T480-800q85 0 149 34.5T740-671v-129h60v254H546v-60h168q-38-60-97-97t-137-37q-109 0-184.5 75.5T220-480q0 109 75.5 184.5T480-220q83 0 152-47.5T728-393h62q-29 105-115 169t-195 64Z',
    ),
    'replay': (
        'M339.5-108Q274-136 225-185t-77-114.5Q120-365 120-440h60q0 125 87.5 212.5T480-140q125 0 212.5-87.5T780-440q0-125-85-212.5T485-740h-23l73 73-41 42-147-147 147-147 41 41-78 78h23q75 0 140.5 28T735-695q49 49 77 114.5T840-440q0 75-28 140.5T735-185q-49 49-114.5 77T480-80q-75 0-140.5-28Z',
        'M339.5-108Q274-136 225-185t-77-114.5Q120-365 120-440h60q0 125 87.5 212.5T480-140q125 0 212.5-87.5T780-440q0-125-85-212.5T485-740h-23l73 73-41 42-147-147 147-147 41 41-78 78h23q75 0 140.5 28T735-695q49 49 77 114.5T840-440q0 75-28 140.5T735-185q-49 49-114.5 77T480-80q-75 0-140.5-28Z',
    ),
    'right_panel_open': (
        'M433-344v-272L297-480l136 136ZM180-120q-24.75 0-42.37-17.63Q120-155.25 120-180v-600q0-24.75 17.63-42.38Q155.25-840 180-840h600q24.75 0 42.38 17.62Q840-804.75 840-780v600q0 24.75-17.62 42.37Q804.75-120 780-120H180Zm453-60h147v-600H633v600Zm-60 0v-600H180v600h393Zm60 0h147-147Z',
        'M433-344v-272L297-480l136 136ZM180-120q-24.75 0-42.37-17.63Q120-155.25 120-180v-600q0-24.75 17.63-42.38Q155.25-840 180-840h600q24.75 0 42.38 17.62Q840-804.75 840-780v600q0 24.75-17.62 42.37Q804.75-120 780-120H180Zm393-60v-600H180v600h393Z',
    ),
    'rotate_right': (
        'M527-80v-60q35-6 69-19.5t66-37.5l43 44q-40 30-85 48t-93 25Zm-90 0q-137-21-226-122t-89-241q0-75 28-140.5T227-698q49-49 114.5-77T482-803h20l-79-79 44-44 153 153-153 153-44-44 79-79h-20q-127 0-213.5 86.5T182-443q0 117 72.5 199.5T437-140v60Zm331-136-44-44q23-30 36.5-65t18.5-73h61q-7 51-25.5 97.5T768-216Zm72-272h-61q-5-35-18.5-70T724-626l44-43q29 40 47 85.5t25 95.5Z',
        'M527-80v-60q35-6 69-19.5t66-37.5l43 44q-40 30-85 48t-93 25Zm-90 0q-137-21-226-122t-89-241q0-75 28-140.5T227-698q49-49 114.5-77T482-803h20l-79-79 44-44 153 153-153 153-44-44 79-79h-20q-127 0-213.5 86.5T182-443q0 117 72.5 199.5T437-140v60Zm331-136-44-44q23-30 36.5-65t18.5-73h61q-7 51-25.5 97.5T768-216Zm72-272h-61q-5-35-18.5-70T724-626l44-43q29 40 47 85.5t25 95.5Z',
    ),
    'save': (
        'M840-683v503q0 24-18 42t-42 18H180q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h503l157 157Zm-60 27L656-780H180v600h600v-476ZM553.5-275.26q30.5-30.27 30.5-73.5 0-43.24-30.26-73.74-30.27-30.5-73.5-30.5-43.24 0-73.74 30.26-30.5 30.27-30.5 73.5 0 43.24 30.26 73.74 30.27 30.5 73.5 30.5 43.24 0 73.74-30.26ZM233-584h358v-143H233v143Zm-53-72v476-600 124Z',
        'M840-683v503q0 24-18 42t-42 18H180q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h503l157 157ZM553.5-275.5Q584-306 584-349t-30.5-73.5Q523-453 480-453t-73.5 30.5Q376-392 376-349t30.5 73.5Q437-245 480-245t73.5-30.5ZM233-584h358v-143H233v143Z',
    ),
    'schedule': (
        'm627-287 45-45-159-160v-201h-60v225l174 181ZM480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-82 31.5-155t86-127.5Q252-817 325-848.5T480-880q82 0 155 31.5t127.5 86Q817-708 848.5-635T880-480q0 82-31.5 155t-86 127.5Q708-143 635-111.5T480-80Zm0-400Zm0 340q140 0 240-100t100-240q0-140-100-240T480-820q-140 0-240 100T140-480q0 140 100 240t240 100Z',
        'm627-287 45-45-159-160v-201h-60v225l174 181ZM480-80q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-82 31.5-155t86-127.5Q252-817 325-848.5T480-880q82 0 155 31.5t127.5 86Q817-708 848.5-635T880-480q0 82-31.5 155t-86 127.5Q708-143 635-111.5T480-80Z',
    ),
    'search': (
        'M796-121 533-384q-30 26-70 40.5T378-329q-108 0-183-75t-75-181q0-106 75-181t182-75q106 0 180.5 75T632-585q0 43-14 83t-42 75l264 262-44 44ZM377-389q81 0 138-57.5T572-585q0-81-57-138.5T377-781q-82 0-139.5 57.5T180-585q0 81 57.5 138.5T377-389Z',
        'M796-121 533-384q-30 26-70 40.5T378-329q-108 0-183-75t-75-181q0-106 75-181t182-75q106 0 180.5 75T632-585q0 43-14 83t-42 75l264 262-44 44ZM377-389q81 0 138-57.5T572-585q0-81-57-138.5T377-781q-82 0-139.5 57.5T180-585q0 81 57.5 138.5T377-389Z',
    ),
    'sell': (
        'M863-404 557-97q-9 8.5-20.25 12.75T514.25-80Q503-80 492-84.5T472-97L98-472q-8-8-13-18.96-5-10.95-5-23.04v-306q0-24.75 17.63-42.38Q115.25-880 140-880h307q12.07 0 23.39 4.87Q481.7-870.25 490-862l373 373q9.39 9 13.7 20.25 4.3 11.25 4.3 22.5t-4.5 22.75Q872-412 863-404ZM516-138l306-307-375-375H140v304l376 378ZM245-664q21 0 36.5-15.5T297-716q0-21-15.5-36.5T245-768q-21 0-36.5 15.5T193-716q0 21 15.5 36.5T245-664Zm236 185Z',
        'M863-404 557-97q-9 8.5-20.25 12.75T514.25-80Q503-80 492-84.5T472-97L98-472q-8-8-13-18.96-5-10.95-5-23.04v-306q0-24.75 17.63-42.38Q115.25-880 140-880h307q12.07 0 23.39 4.87Q481.7-870.25 490-862l373 373q9.39 9 13.7 20.25 4.3 11.25 4.3 22.5t-4.5 22.75Q872-412 863-404ZM245-664q21 0 36.5-15.5T297-716q0-21-15.5-36.5T245-768q-21 0-36.5 15.5T193-716q0 21 15.5 36.5T245-664Z',
    ),
    'settings': (
        'm388-80-20-126q-19-7-40-19t-37-25l-118 54-93-164 108-79q-2-9-2.5-20.5T185-480q0-9 .5-20.5T188-521L80-600l93-164 118 54q16-13 37-25t40-18l20-127h184l20 126q19 7 40.5 18.5T669-710l118-54 93 164-108 77q2 10 2.5 21.5t.5 21.5q0 10-.5 21t-2.5 21l108 78-93 164-118-54q-16 13-36.5 25.5T592-206L572-80H388Zm48-60h88l14-112q33-8 62.5-25t53.5-41l106 46 40-72-94-69q4-17 6.5-33.5T715-480q0-17-2-33.5t-7-33.5l94-69-40-72-106 46q-23-26-52-43.5T538-708l-14-112h-88l-14 112q-34 7-63.5 24T306-642l-106-46-40 72 94 69q-4 17-6.5 33.5T245-480q0 17 2.5 33.5T254-413l-94 69 40 72 106-46q24 24 53.5 41t62.5 25l14 112Zm44-210q54 0 92-38t38-92q0-54-38-92t-92-38q-54 0-92 38t-38 92q0 54 38 92t92 38Zm0-130Z',
        'm388-80-20-126q-19-7-40-19t-37-25l-118 54-93-164 108-79q-2-9-2.5-20.5T185-480q0-9 .5-20.5T188-521L80-600l93-164 118 54q16-13 37-25t40-18l20-127h184l20 126q19 7 40.5 18.5T669-710l118-54 93 164-108 77q2 10 2.5 21.5t.5 21.5q0 10-.5 21t-2.5 21l108 78-93 164-118-54q-16 13-36.5 25.5T592-206L572-80H388Zm92-270q54 0 92-38t38-92q0-54-38-92t-92-38q-54 0-92 38t-38 92q0 54 38 92t92 38Z',
    ),
    'share': (
        'M686-80q-47.5 0-80.75-33.25T572-194q0-8 5-34L278-403q-16.28 17.34-37.64 27.17Q219-366 194-366q-47.5 0-80.75-33T80-480q0-48 33.25-81T194-594q24 0 45 9.3 21 9.29 37 25.7l301-173q-2-8-3.5-16.5T572-766q0-47.5 33.25-80.75T686-880q47.5 0 80.75 33.25T800-766q0 47.5-33.25 80.75T686-652q-23.27 0-43.64-9Q622-670 606-685L302-516q3 8 4.5 17.5t1.5 18q0 8.5-1 16t-3 15.5l303 173q16-15 36.09-23.5 20.1-8.5 43.07-8.5Q734-308 767-274.75T800-194q0 47.5-33.25 80.75T686-80Zm.04-60q22.96 0 38.46-15.54 15.5-15.53 15.5-38.5 0-22.96-15.54-38.46-15.53-15.5-38.5-15.5-22.96 0-38.46 15.54-15.5 15.53-15.5 38.5 0 22.96 15.54 38.46 15.53 15.5 38.5 15.5Zm-492-286q22.96 0 38.46-15.54 15.5-15.53 15.5-38.5 0-22.96-15.54-38.46-15.53-15.5-38.5-15.5-22.96 0-38.46 15.54-15.5 15.53-15.5 38.5 0 22.96 15.54 38.46 15.53 15.5 38.5 15.5ZM724.5-727.54q15.5-15.53 15.5-38.5 0-22.96-15.54-38.46-15.53-15.5-38.5-15.5-22.96 0-38.46 15.54-15.5 15.53-15.5 38.5 0 22.96 15.54 38.46 15.53 15.5 38.5 15.5 22.96 0 38.46-15.54ZM686-194ZM194-480Zm492-286Z',
        'M686-80q-47.5 0-80.75-33.25T572-194q0-8 5-34L278-403q-16.28 17.34-37.64 27.17Q219-366 194-366q-47.5 0-80.75-33T80-480q0-48 33.25-81T194-594q24 0 45 9.3 21 9.29 37 25.7l301-173q-2-8-3.5-16.5T572-766q0-47.5 33.25-80.75T686-880q47.5 0 80.75 33.25T800-766q0 47.5-33.25 80.75T686-652q-23.27 0-43.64-9Q622-670 606-685L302-516q3 8 4.5 17.5t1.5 18q0 8.5-1 16t-3 15.5l303 173q16-15 36.09-23.5 20.1-8.5 43.07-8.5Q734-308 767-274.75T800-194q0 47.5-33.25 80.75T686-80Z',
    ),
    'speed': (
        'M473.5-303.5Q517-305 537-336l216-339-335 219q-30 20-32 64t21 67q23 23 66.5 21.5ZM478-799q57 0 119 18.5T716-717l-52 37q-45-30-96.5-44.5T477.98-739q-140.47 0-239.23 100.22Q140-538.57 140-396.02 140-351 152.5-305q12.5 46 35.5 85h579q22-36 35-84t13-94q0-42-12.5-90.5T758-578l39-52q38 56 57 112.5T875-404q2 60-12 113t-41 98q-12 23-25.5 28t-33.5 5H192q-17 0-33.5-8.5T134-193q-26-48-40-97.5T80-396q0-83 31.5-156.5t85.5-128Q251-735 323.68-767T478-799Zm-9 331Z',
        'M418-340q25 25 63 23.5t55-27.5l221-333-333 221q-26 18-28.5 54.5T418-340ZM192-160q-18 0-34-8.5T134-193q-26-48-40-100T80-399q0-83 31.5-156T197-682.5q54-54.5 126.5-86T478-800q83 0 156.5 31.5t128 86Q817-628 848.5-555T880-399q0 54-13 106.5T827-193q-9 16-25 24.5t-34 8.5H192Z',
    ),
    'star': (
        'm323-245 157-94 157 95-42-178 138-120-182-16-71-168-71 167-182 16 138 120-42 178Zm-90 125 65-281L80-590l288-25 112-265 112 265 288 25-218 189 65 281-247-149-247 149Zm247-355Z',
        'm233-120 65-281L80-590l288-25 112-265 112 265 288 25-218 189 65 281-247-149-247 149Z',
    ),
    'stars_2': (
        'm323-245 157-94 157 95-42-178 138-120-182-16-71-168-71 167-182 16 138 120-42 178Zm-90 125 65-281L80-590l288-25 112-265 112 265 288 25-218 189 65 281-247-149-247 149Zm457-560 21-89-71-59 94-8 36-84 36 84 94 8-71 59 21 89-80-47-80 47ZM480-485Z',
        'm233-120 65-281L80-590l288-25 112-265 112 265 288 25-218 189 65 281-247-149-247 149Zm457-560 21-89-71-59 94-8 36-84 36 84 94 8-71 59 21 89-80-47-80 47Z',
    ),
    'stethoscope': (
        'M540-81q-112 0-186-78.5T280-347v-35q-85-11-142.5-75.71T80-610v-230h120v-40h60v140h-60v-40h-60v169.68q0 71.32 49.5 120.82T310-440q71 0 120.5-49.5T480-610.32V-780h-60v40h-60v-140h60v40h120v230q0 87.58-57.5 152.29T340-382v35q0 85 56.5 145.5T540-141q81 0 140.5-60.15T740-347.23V-424q-35-10-57.5-39T660-530q0-45.83 32.12-77.92 32.12-32.08 78-32.08T848-607.92q32 32.09 32 77.92 0 38-22.5 67T800-424v77q0 111-76.5 188.5T540-81Zm265.5-413.32q14.5-14.33 14.5-35.5 0-21.18-14.32-35.68-14.33-14.5-35.5-14.5-21.18 0-35.68 14.32-14.5 14.33-14.5 35.5 0 21.18 14.32 35.68 14.33 14.5 35.5 14.5 21.18 0 35.68-14.32ZM770-530Z',
        'M540-81q-112 0-186-78.5T280-347v-35q-85-11-142.5-75.5T80-610v-230h120v-40h60v140h-60v-40h-60v170q0 71 49.5 120.5T310-440q71 0 120.5-49.5T480-610v-170h-60v40h-60v-140h60v40h120v230q0 88-57.5 152.5T340-382v35q0 85 56.5 145.5T540-141q81 0 140.5-60T740-347v-77q-35-10-57.5-39T660-530q0-46 32-78t78-32q46 0 78 32t32 78q0 38-22.5 67T800-424v77q0 111-76.5 188.5T540-81Z',
    ),
    'subtitles': (
        'M240-350h360v-60H240v60Zm420 0h60v-60h-60v60ZM240-470h60v-60h-60v60Zm120 0h360v-60H360v60ZM140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H140Zm0-60h680v-520H140v520Zm0 0v-520 520Z',
        'M140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H140Zm100-190h360v-60H240v60Zm420 0h60v-60h-60v60ZM240-470h60v-60h-60v60Zm120 0h360v-60H360v60Z',
    ),
    'table_rows': (
        'M780-180v-157H180v157h600Zm0-217v-166H180v166h600Zm0-226v-157H180v157h600ZM180-120q-24 0-42-18t-18-42v-600q0-24 18-42t42-18h600q24 0 42 18t18 42v600q0 24-18 42t-42 18H180Z',
        'M840-120H120v-200h720v200Zm0-260H120v-200h720v200Zm0-260H120v-200h720v200Z',
    ),
    'terminal': (
        'M140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H140Zm0-60h680v-436H140v436Zm160-72-42-42 103-104-104-104 43-42 146 146-146 146Zm190 4v-60h220v60H490Z',
        'M140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H140Zm0-60h680v-436H140v436Zm160-72-42-42 103-104-104-104 43-42 146 146-146 146Zm190 4v-60h220v60H490Z',
    ),
    'timer': (
        'M360-860v-60h240v60H360Zm90 447h60v-230h-60v230ZM340.5-109.5Q275-138 226-187t-77.5-114.5Q120-367 120-441t28.5-139.5Q177-646 226-695t114.5-77.5Q406-801 480-801q67 0 126 22.5T711-716l51-51 42 42-51 51q36 40 61.5 97T840-441q0 74-28.5 139.5T734-187q-49 49-114.5 77.5T480-81q-74 0-139.5-28.5Zm352-119Q780-316 780-441t-87.5-212.5Q605-741 480-741t-212.5 87.5Q180-566 180-441t87.5 212.5Q355-141 480-141t212.5-87.5ZM480-440Z',
        'M360-860v-60h240v60H360Zm90 447h60v-230h-60v230ZM340.5-109.5Q275-138 226-187t-77.5-114.5Q120-367 120-441t28.5-139.5Q177-646 226-695t114.5-77.5Q406-801 480-801q67 0 125.5 22T710-717l51-51 43 43-51 51q36 40 61.5 97T840-441q0 74-28.5 139.5T734-187q-49 49-114.5 77.5T480-81q-74 0-139.5-28.5Z',
    ),
    'title': (
        'M430-160v-540H200v-100h560v100H530v540H430Z',
        'M430-160v-540H200v-100h560v100H530v540H430Z',
    ),
    'translate': (
        'm475-80 185-480h79L924-80h-65l-45-117H584L539-80h-64ZM162-201l-42-42 201-201q-51-53-85.5-107.5T183-660h65q16 43 43.5 85t72.5 88q46-48 85-117.5T505-740H40v-60h290v-80h60v80h290v60H567q-17 78-61.5 159.5T406-443l102 104-24 63-121-125-201 200Zm443-51h188l-94-248-94 248Z',
        'm475-80 185-480h79L924-80h-65l-45-117H584L539-80h-64ZM162-201l-42-42 201-201q-51-53-85.5-107.5T183-660h65q16 43 43.5 85t72.5 88q46-48 85-117.5T505-740H40v-60h290v-80h60v80h290v60H567q-17 78-61.5 159.5T406-443l102 104-24 63-121-125-201 200Zm443-51h188l-94-248-94 248Z',
    ),
    'tune': (
        'M427-120v-225h60v83h353v60H487v82h-60Zm-307-82v-60h247v60H120Zm187-166v-82H120v-60h187v-84h60v226h-60Zm120-82v-60h413v60H427Zm166-165v-225h60v82h187v60H653v83h-60Zm-473-83v-60h413v60H120Z',
        'M427-120v-225h60v83h353v60H487v82h-60Zm-307-82v-60h247v60H120Zm187-166v-82H120v-60h187v-84h60v226h-60Zm120-82v-60h413v60H427Zm166-165v-225h60v82h187v60H653v83h-60Zm-473-83v-60h413v60H120Z',
    ),
    'tv': (
        'M330-120v-80H140q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H630v80H330ZM140-260h680v-520H140v520Zm0 0v-520 520Z',
        'M330-120v-80H140q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h680q24 0 42 18t18 42v520q0 24-18 42t-42 18H630v80H330Z',
    ),
    'undo': (
        'M259-200v-60h310q70 0 120.5-46.5T740-422q0-69-50.5-115.5T569-584H274l114 114-42 42-186-186 186-186 42 42-114 114h294q95 0 163.5 64T800-422q0 94-68.5 158T568-200H259Z',
        'M259-200v-60h310q70 0 120.5-46.5T740-422q0-69-50.5-115.5T569-584H274l114 114-42 42-186-186 186-186 42 42-114 114h294q95 0 163.5 64T800-422q0 94-68.5 158T568-200H259Z',
    ),
    'upload': (
        'M450-313v-371L330-564l-43-43 193-193 193 193-43 43-120-120v371h-60ZM220-160q-24 0-42-18t-18-42v-143h60v143h520v-143h60v143q0 24-18 42t-42 18H220Z',
        'M450-313v-371L330-564l-43-43 193-193 193 193-43 43-120-120v371h-60ZM220-160q-24 0-42-18t-18-42v-143h60v143h520v-143h60v143q0 24-18 42t-42 18H220Z',
    ),
    'verified': (
        'm346-60-76-130-151-31 17-147-96-112 96-111-17-147 151-31 76-131 134 62 134-62 77 131 150 31-17 147 96 111-96 112 17 147-150 31-77 130-134-62-134 62Zm27-79 107-45 110 45 67-100 117-30-12-119 81-92-81-94 12-119-117-28-69-100-108 45-110-45-67 100-117 28 12 119-81 94 81 92-12 121 117 28 70 100Zm107-341Zm-43 133 227-225-45-41-182 180-95-99-46 45 141 140Z',
        'm346-60-76-130-151-31 17-147-96-112 96-111-17-147 151-31 76-131 134 62 134-62 77 131 150 31-17 147 96 111-96 112 17 147-150 31-77 130-134-62-134 62Zm91-287 227-225-45-41-182 180-95-99-46 45 141 140Z',
    ),
    'verified_user': (
        'm436-347 228-228-42-41-183 183-101-101-44 44 142 143Zm44 266q-140-35-230-162.5T160-523v-238l320-120 320 120v238q0 152-90 279.5T480-81Zm0-62q115-38 187.5-143.5T740-523v-196l-260-98-260 98v196q0 131 72.5 236.5T480-143Zm0-337Z',
        'm436-356 228-228-42-41-183 183-101-101-44 44 142 143Zm44 275q-140-35-230-162.5T160-523v-238l320-120 320 120v238q0 152-90 279.5T480-81Z',
    ),
    'video_file': (
        'M352-240h175q14 0 24.5-10.5T562-275v-55l80 46v-152l-80 46v-55q0-14-10.5-24.5T527-480H352q-14 0-24.5 10.5T317-445v170q0 14 10.5 24.5T352-240ZM220-80q-24 0-42-18t-18-42v-680q0-24 18-42t42-18h361l219 219v521q0 24-18 42t-42 18H220Zm331-554v-186H220v680h520v-494H551ZM220-820v186-186 680-680Z',
        'M352-240h175q14 0 24.5-10.5T562-275v-55l80 46v-152l-80 46v-55q0-14-10.5-24.5T527-480H352q-14 0-24.5 10.5T317-445v170q0 14 10.5 24.5T352-240ZM220-80q-24 0-42-18t-18-42v-680q0-24 18-42t42-18h361l219 219v521q0 24-18 42t-42 18H220Zm331-554h189L551-820v186Z',
    ),
    'videocam': (
        'M140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h520q24 0 42 18t18 42v215l160-160v410L720-435v215q0 24-18 42t-42 18H140Zm0-60h520v-520H140v520Zm0 0v-520 520Z',
        'M140-160q-24 0-42-18t-18-42v-520q0-24 18-42t42-18h520q24 0 42 18t18 42v215l160-160v410L720-435v215q0 24-18 42t-42 18H140Z',
    ),
    'visibility': (
        'M600.5-379.5Q650-429 650-500t-49.5-120.5Q551-670 480-670t-120.5 49.5Q310-571 310-500t49.5 120.5Q409-330 480-330t120.5-49.5Zm-200-41Q368-453 368-500t32.5-79.5Q433-612 480-612t79.5 32.5Q592-547 592-500t-32.5 79.5Q527-388 480-388t-79.5-32.5ZM216-283Q98-366 40-500q58-134 176-217t264-83q146 0 264 83t176 217q-58 134-176 217t-264 83q-146 0-264-83Zm264-217Zm222.5 174.5Q804-391 857-500q-53-109-154.5-174.5T480-740q-121 0-222.5 65.5T102-500q54 109 155.5 174.5T480-260q121 0 222.5-65.5Z',
        'M600.5-379.5Q650-429 650-500t-49.5-120.5Q551-670 480-670t-120.5 49.5Q310-571 310-500t49.5 120.5Q409-330 480-330t120.5-49.5Zm-200-41Q368-453 368-500t32.5-79.5Q433-612 480-612t79.5 32.5Q592-547 592-500t-32.5 79.5Q527-388 480-388t-79.5-32.5ZM216-283Q98-366 40-500q58-134 176-217t264-83q146 0 264 83t176 217q-58 134-176 217t-264 83q-146 0-264-83Z',
    ),
    'volume_up': (
        'M560-131v-62q97-28 158.5-107.5T780-481q0-101-61-181T560-769v-62q124 28 202 125.5T840-481q0 127-78 224.5T560-131ZM120-360v-240h160l200-200v640L280-360H120Zm420 48v-337q55 17 87.5 64T660-480q0 57-33 104t-87 64ZM420-648 307-540H180v120h127l113 109v-337Zm-94 168Z',
        'M560-131v-62q97-28 158.5-107.5T780-481q0-101-61-181T560-769v-62q124 28 202 125.5T840-481q0 127-78 224.5T560-131ZM120-360v-240h160l200-200v640L280-360H120Zm420 48v-337q55 17 87.5 64T660-480q0 57-33 104t-87 64Z',
    ),
    'wand_stars': (
        'm162-121-42-42 326-326-185-46 192-120-16-225 173 145 209-84-85 209 146 173-226-17-119 192-46-185-327 326Zm25-544-67-67 68-68 67 67-68 68Zm372 251 63-102 120 9-78-92 45-111-111 45-92-78 9 120-102 64 117 29 29 116Zm174 294-67-68 67-67 67 68-67 67ZM578-579Z',
        'm162-121-42-42 326-326-185-46 192-120-16-225 173 145 209-84-85 209 146 173-226-17-119 192-46-185-327 326Zm25-544-67-67 68-68 67 67-68 68Zm546 545-67-68 67-67 67 68-67 67Z',
    ),
    'warning': (
        'm40-120 440-760 440 760H40Zm104-60h672L480-760 144-180Zm361.5-65.68q8.5-8.67 8.5-21.5 0-12.82-8.68-21.32-8.67-8.5-21.5-8.5-12.82 0-21.32 8.68-8.5 8.67-8.5 21.5 0 12.82 8.68 21.32 8.67 8.5 21.5 8.5 12.82 0 21.32-8.68ZM454-348h60v-224h-60v224Zm26-122Z',
        'm40-120 440-760 440 760H40Zm465.5-125.68q8.5-8.67 8.5-21.5 0-12.82-8.68-21.32-8.67-8.5-21.5-8.5-12.82 0-21.32 8.68-8.5 8.67-8.5 21.5 0 12.82 8.68 21.32 8.67 8.5 21.5 8.5 12.82 0 21.32-8.68ZM454-348h60v-224h-60v224Z',
    ),
    'wifi': (
        'M417-154q-27-27-27-63t27-63q27-27 63-27t63 27q27 27 27 63t-27 63q-27 27-63 27t-63-27ZM232-357l-63-63q70-70 146.5-105T480-560q88 0 164.5 35T791-420l-63 63q-61-61-123-87t-125-26q-63 0-125 26t-123 87ZM63-526 0-589q93-95 216.5-153T480-800q140 0 263.5 58T960-589l-63 63q-88-84-192.5-134T480-710q-120 0-224.5 50T63-526Z',
        'M417-154q-27-27-27-63t27-63q27-27 63-27t63 27q27 27 27 63t-27 63q-27 27-63 27t-63-27ZM232-357l-63-63q70-70 146.5-105T480-560q88 0 164.5 35T791-420l-63 63q-61-61-123-87t-125-26q-63 0-125 26t-123 87ZM63-526 0-589q93-95 216.5-153T480-800q140 0 263.5 58T960-589l-63 63q-88-84-192.5-134T480-710q-120 0-224.5 50T63-526Z',
    ),
    'wifi_off': (
        'M805-69 411-463q-54 13-99.5 42T232-357l-63-63q37-37 76.5-65t94.5-50L229-646q-47 23-89 54.5T63-526L0-589q36-37 77-69t84-55l-92-92 43-43 736 736-43 43Zm-388-85q-27-27-27-63t27-63q27-27 63-27t63 27q27 27 27 63t-27 63q-27 27-63 27t-63-27Zm311-203q-33-32-60-51.5T599-447L486-560q95 2 167.5 39T791-420l-63 63Zm169-169q-88-84-192.5-134T480-710q-37 0-71 4.5T352-693l-73-73q44-16 95.5-25t105.5-9q140 0 263.5 58T960-589l-63 63Z',
        'M805-69 411-463q-54 13-99.5 42T232-357l-63-63q37-37 76.5-65t94.5-50L229-646q-47 23-89 54.5T63-526L0-589q36-37 77-69t84-55l-92-92 43-43 736 736-43 43Zm-388-85q-27-27-27-63t27-63q27-27 63-27t63 27q27 27 27 63t-27 63q-27 27-63 27t-63-27Zm311-203q-33-32-60-51.5T599-447L486-560q95 2 167.5 39T791-420l-63 63Zm169-169q-88-84-192.5-134T480-710q-37 0-71 4.5T352-693l-73-73q44-16 95.5-25t105.5-9q140 0 263.5 58T960-589l-63 63Z',
    ),
}
# ==== END GENERATED SYMBOLS ====


# Every name the app can ask for: the old names plus any Material name not already covered.
ICON_NAMES = tuple(LEGACY_TO_MATERIAL) + tuple(n for n in SYMBOLS if n not in LEGACY_TO_MATERIAL)

# ============================================================================
# motion - Motion helpers: duration and easing tokens, plus a small value tween.
# ============================================================================

_CACHE_SECONDS = 2.0
_cached_reduced = False
_cached_at = -1e9


def reset_cache() -> None:
    """Forget the cached reduced-motion answer (used by tests)."""
    global _cached_at
    _cached_at = -1e9


def reduced() -> bool:
    """True when animation should be skipped. Cached for a couple of seconds so
    animations don't query the OS on every start."""
    global _cached_reduced, _cached_at
    override = os.environ.get("MD_REDUCED_MOTION")
    if override == "1":
        return True
    if override == "0":
        return False
    now = time.monotonic()
    if now - _cached_at > _CACHE_SECONDS:
        try:
            import kit as accessibility
            _cached_reduced = bool(accessibility.reduced_motion_enabled())
        except Exception:  # noqa: BLE001 - motion is cosmetic
            _cached_reduced = False
        _cached_at = now
    return _cached_reduced


def duration(token: str) -> int:
    """Milliseconds for a motion token ('fast', 'standard', 'emphasized', 'spring'); 0 when reduced."""
    return core.base.motion_ms(token, reduced())


def easing(token: str) -> QEasingCurve:
    name = core.base.MOTION_EASING.get(token, "InOutCubic")
    return QEasingCurve(getattr(QEasingCurve.Type, name))


class Tween(QObject):
    """Animates one float toward a target.

    Retargeting mid-flight starts from the current value, so hover in/out
    flicker never jumps. `on_value` is called after every change (usually the
    owning widget's update()).
    """

    def __init__(self, parent: Optional[QObject] = None, value: float = 0.0,
                 on_value: Optional[Callable[[], None]] = None, token: str = "standard"):
        super().__init__(parent)
        self._value = float(value)
        self._target = float(value)
        self._token = token
        self._on_value = on_value
        self._anim = QVariantAnimation(self)
        # Connect through a closure holding a weak reference rather than the
        # bound method. PySide registers a bound QObject method as a named
        # slot on the receiver; if a tick arrives while the Tween is being
        # torn down (app closing, owner widget deleted) that lookup fails
        # with "Slot 'Tween::' not found".
        ref = weakref.ref(self)

        def _forward(value, _ref=ref):
            tween = _ref()
            if tween is not None:
                tween._tick(value)

        self._anim.valueChanged.connect(_forward)

    @property
    def value(self) -> float:
        return self._value

    @property
    def target(self) -> float:
        return self._target

    @property
    def running(self) -> bool:
        return self._anim.state() == QVariantAnimation.Running

    def _set(self, value: float) -> None:
        self._value = float(value)
        if self._on_value is not None:
            self._on_value()

    def _tick(self, value) -> None:
        self._set(value)

    def to(self, target: float, token: Optional[str] = None) -> None:
        """Animate to `target` (instantly when motion is reduced)."""
        target = float(target)
        self._target = target
        use = token or self._token
        ms = duration(use)
        self._anim.stop()
        if ms <= 0 or abs(target - self._value) < 1e-6:
            self._set(target)
            return
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(easing(use))
        self._anim.start()

    def jump(self, value: float) -> None:
        """Set the value with no animation."""
        self._anim.stop()
        self._target = float(value)
        self._set(value)

# ============================================================================
# accessibility - Phase 7: OS accessibility settings detection + WCAG contrast helpers.
# ============================================================================

def reduced_motion_enabled() -> bool:
    """True if the OS requests that the app minimise animation.

    Test override: set MD_REDUCED_MOTION=1 or =0 in the environment.
    Anything else (or unset) falls through to real detection."""
    override = os.environ.get("MD_REDUCED_MOTION")
    if override == "1":
        return True
    if override == "0":
        return False

    # Qt's own hint, when available. try/except + hasattr because
    # PySide6 older than 6.5 doesn't expose it.
    try:
        from PySide6.QtGui import QGuiApplication
        hints = QGuiApplication.styleHints()
        if hasattr(hints, "reduceMotion"):
            return bool(hints.reduceMotion())
    except Exception:  # noqa: BLE001
        pass

    system = platform.system()
    try:
        if system == "Windows":
            return _windows_reduced_motion()
        if system == "Darwin":
            return _macos_reduced_motion()
        if system == "Linux":
            return _linux_reduced_motion()
    except Exception:  # noqa: BLE001
        pass
    return False

def high_contrast_enabled() -> bool:
    """True if the OS is running a high-contrast theme.

    Windows: SPI_GETHIGHCONTRAST (authoritative).
    Linux: gsettings high-contrast flag + GTK theme name lookup.
    macOS: no reliable query — returns False."""
    system = platform.system()
    if system == "Windows":
        try:
            return _windows_high_contrast()
        except Exception:  # noqa: BLE001
            return False
    if system == "Linux":
        return _linux_high_contrast()
    return False


def _linux_high_contrast() -> bool:
    import subprocess
    for cmd, needle in (
        (["gsettings", "get",
          "org.gnome.desktop.a11y.interface", "high-contrast"], "true"),
        (["gsettings", "get",
          "org.gnome.desktop.interface", "gtk-theme"], "highcontrast"),
    ):
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=2,
            )
            if needle in (result.stdout or "").lower():
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


# ----------------------------------------------------------------------
# WCAG contrast helpers
# ----------------------------------------------------------------------

def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 2.1 contrast ratio between two #RRGGBB hex colours. Range
    1.0 (identical) to 21.0 (black on white)."""
    lf = _relative_luminance(foreground)
    lb = _relative_luminance(background)
    lighter, darker = max(lf, lb), min(lf, lb)
    return (lighter + 0.05) / (darker + 0.05)


def meets_wcag_aa(foreground: str, background: str, large_text: bool = False) -> bool:
    """WCAG AA: 4.5:1 for body text, 3:1 for large text (>= 18pt, or
    14pt bold) and for non-text UI such as borders and icons. The 3:1
    threshold is what we use to verify that an accent-coloured border
    is visible against the surface behind it."""
    return contrast_ratio(foreground, background) >= (3.0 if large_text else 4.5)


def _relative_luminance(color: str) -> float:
    color = color.lstrip("#")
    r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


# ----------------------------------------------------------------------
# Platform-specific queries
# ----------------------------------------------------------------------

def _windows_reduced_motion() -> bool:
    # SPI_GETCLIENTAREAANIMATION = 0x1042 - "animate controls and
    # elements inside windows". Returns 1 if animation is on, so
    # reduced motion means 0.
    SPI_GETCLIENTAREAANIMATION = 0x1042
    enabled = ctypes.c_int()
    ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0,
    )
    return not bool(enabled.value)


def _macos_reduced_motion() -> bool:
    try:
        result = subprocess.run(
            ["defaults", "read", "-g", "com.apple.Accessibility", "ReduceMotionEnabled"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return (result.stdout or "").strip() == "1"

def _gnome_animations_disabled(gsettings_output: str) -> bool:
    """GNOME's "reduce motion" switch is `enable-animations` turned *off*.
    An empty or unexpected answer (key missing, no gsettings) means not reduced."""
    return (gsettings_output or "").strip().lower() == "false"


def _linux_reduced_motion() -> bool:
    """Linux reduced-motion check via gsettings.

    Works on GNOME-based desktops (Ubuntu, Fedora Workstation, Pop!).
    Returns False on non-GNOME systems, which is the same degraded
    behaviour as the Windows-only path had before this fix — better
    than crashing."""
    import subprocess
    try:
        result = subprocess.run(
            ["gsettings", "get",
             "org.gnome.desktop.interface", "enable-animations"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=2,
        )
        return _gnome_animations_disabled(result.stdout)
    except (OSError, subprocess.TimeoutExpired):
        return False

def _windows_high_contrast() -> bool:
    class HIGHCONTRASTW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("dwFlags", ctypes.c_uint),
            ("lpszDefaultScheme", ctypes.c_wchar_p),
        ]

    hc = HIGHCONTRASTW()
    hc.cbSize = ctypes.sizeof(HIGHCONTRASTW)
    SPI_GETHIGHCONTRAST = 0x0042
    HCF_HIGHCONTRASTON = 0x00000001
    ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETHIGHCONTRAST, hc.cbSize, ctypes.byref(hc), 0,
    )
    return bool(hc.dwFlags & HCF_HIGHCONTRASTON)

# ============================================================================
# ui_kit - Reusable UI building blocks on top of theme.py's design tokens.
# ============================================================================

# ---------------------------------------------------------------------------
# Theme state
# ---------------------------------------------------------------------------

class _ThemeState(QObject):
    changed = Signal(str)


_theme_name = "light"
_state_object: Optional[_ThemeState] = None


def _state() -> _ThemeState:
    """Created on first use, parented to the QApplication. Making it at import
    time would build a QObject before the application exists, which can crash
    when the interpreter shuts down."""
    global _state_object
    if _state_object is None:
        _state_object = _ThemeState(QCoreApplication.instance())
    return _state_object


def set_theme(name: str) -> None:
    global _theme_name
    if name in THEMES and name != _theme_name:
        _theme_name = name
        _state().changed.emit(name)


def current_theme() -> str:
    return _theme_name


def theme_changed():
    return _state().changed


def palette() -> dict:
    return THEMES[_theme_name]


def themed_icon(name: str, role: str = "fg", size: int = 18) -> QIcon:
    """Icon tinted with a palette role ('fg', 'muted', 'accent', ...) or a raw #hex colour."""
    return icons.icon(name, palette().get(role, role), size)


_KIND_ICON_NAMES = {
    "installer": "package", "document": "file-text", "torrent": "share-2",
    "video": "film", "audio": "music", "image": "image", "other": "files",
}


def file_kind_pixmap(kind: str, width: int, height: int, dpr: float = 1.0) -> QPixmap:
    """An icon tile standing in for a thumbnail when a link is a plain file rather than a video.

    A disc for ISO images, a zipped folder for archives, and a stock icon for the rest.
    The pixmap is width x height logical pixels, drawn at `dpr`.
    """
    pal = palette()
    color = QColor(pal.get("accent", "#7a8cff"))
    pm = QPixmap(max(1, int(round(width * dpr))), max(1, int(round(height * dpr))))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        tile = QColor(color)
        tile.setAlpha(30)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tile)
        painter.drawRoundedRect(QRectF(0, 0, width, height), 8, 8)
        side = min(width, height) * 0.56
        box = QRectF((width - side) / 2, (height - side) / 2, side, side)
        pen = QPen(color, max(2.0, side / 13))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if kind == "disc":
            centre, radius = box.center(), side / 2
            painter.drawEllipse(centre, radius, radius)
            painter.drawEllipse(centre, radius * 0.26, radius * 0.26)
            shine = QRectF(centre.x() - radius * 0.66, centre.y() - radius * 0.66, radius * 1.32, radius * 1.32)
            painter.drawArc(shine, 95 * 16, 55 * 16)
        elif kind == "archive":
            x, w = box.x(), side
            top, bottom = box.y() + side * 0.12, box.bottom() - side * 0.06
            h = bottom - top
            path = QPainterPath()
            path.moveTo(x, bottom)
            path.lineTo(x, top)
            path.lineTo(x + w * 0.38, top)
            path.lineTo(x + w * 0.48, top + h * 0.17)
            path.lineTo(x + w, top + h * 0.17)
            path.lineTo(x + w, bottom)
            path.closeSubpath()
            painter.drawPath(path)
            cx = x + w / 2
            for i in range(4):          # the zipper: alternating teeth down the middle
                y = top + h * (0.34 + i * 0.15)
                dx = w * 0.07
                painter.drawLine(QPointF(cx - dx if i % 2 == 0 else cx, y), QPointF(cx if i % 2 == 0 else cx + dx, y))
        else:
            glyph = pixmap(_KIND_ICON_NAMES.get(kind, "files"), color.name(), max(8, int(side)))
            painter.drawPixmap(box.toRect(), glyph)
    finally:
        painter.end()
    return pm


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value) -> None:
    widget.setProperty(name, value)
    repolish(widget)


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------

# Which palette role an icon takes so it stays legible on each button variant.
_VARIANT_ICON_ROLE = {
    "accent": "accent_fg", "tonal": "on_secondary_container", "text": "accent",
    "danger": "bg", "icon": "fg", None: "fg",
}


class IconPushButton(QPushButton):
    """A QPushButton whose icon follows the theme. Pass `text` for a labelled button."""

    def __init__(self, text: str = "", icon_name: Optional[str] = None, variant: Optional[str] = None,
                 icon_size: int = 18, parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._icon_role: Optional[str] = None
        if variant:
            self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self._apply_icon()
        # Bound-method connections are dropped automatically when the widget is
        # destroyed; a lambda would keep firing into a deleted C++ object.
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._apply_icon()

    def set_icon_name(self, icon_name: Optional[str]) -> None:
        self._icon_name = icon_name
        self._apply_icon()

    def set_icon_role(self, role: str) -> None:
        self._icon_role = role
        self._apply_icon()

    def _apply_icon(self) -> None:
        if not self._icon_name:
            self.setIcon(QIcon())
            return
        role = self._icon_role or _VARIANT_ICON_ROLE.get(self.property("variant"), "fg")
        self.setIcon(themed_icon(self._icon_name, role, self._icon_size))
        self.setIconSize(QSize(self._icon_size, self._icon_size))


def icon_button(icon_name: str, tooltip: str, on_click: Optional[Callable] = None,
                variant: str = "icon", icon_size: int = 18) -> IconPushButton:
    """Icon-only button with the tooltip doubling as its accessible name."""
    button = IconPushButton("", icon_name, variant, icon_size)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    if on_click is not None:
        button.clicked.connect(lambda _checked=False: on_click())
    return button


# ---------------------------------------------------------------------------
# Accessibility: every control a screen reader can land on gets a name
# ---------------------------------------------------------------------------

def _form_layout_label(widget) -> str:
    """The label a QFormLayout shows beside this control, looking through nested layouts and wrapper rows."""
    node = widget
    while node is not None:
        parent = node.parentWidget()
        layout = parent.layout() if parent is not None else None
        stack = [layout] if layout is not None else []
        while stack:
            lay = stack.pop()
            if isinstance(lay, QFormLayout):
                label = lay.labelForField(node)
                if isinstance(label, QLabel) and label.text().strip():
                    return re.sub(r"<[^>]+>", "", label.text()).replace("&", "").strip(" :")
            for i in range(lay.count()):
                child = lay.itemAt(i).layout()
                if child is not None:
                    stack.append(child)
        node = parent
        if node is not None and node.isWindow():
            break
    return ""


def _accessible_label_for(widget) -> str:
    """Best available name for a control: its buddy label, placeholder, tooltip or status tip, in that order."""
    parent = widget.window() if widget.window() is not None else widget.parentWidget()
    if parent is not None:
        for label in parent.findChildren(QLabel):
            if label.buddy() is widget and label.text().strip():
                return re.sub(r"<[^>]+>", "", label.text()).replace("&", "").strip(" :")
    form_label = _form_layout_label(widget)
    if form_label:
        return form_label
    for getter in ("placeholderText", "toolTip", "statusTip"):
        value = getattr(widget, getter, lambda: "")()
        if value and value.strip():
            return re.sub(r"<[^>]+>", "", value).strip().splitlines()[0][:80]
    group = widget.parentWidget()
    while group is not None and not isinstance(group, QGroupBox):
        group = group.parentWidget()
    if isinstance(group, QGroupBox) and group.title().strip():
        return group.title().replace("&", "").strip()
    if widget.objectName() and not widget.objectName().startswith("qt_"):
        return re.sub(r"(?<!^)(?=[A-Z])", " ", widget.objectName().replace("_", " ")).strip().capitalize()
    return ""


def _cell_or_view_name(widget) -> str:
    """A list or table is named after its window; a widget inside a table cell after its column and row."""
    if isinstance(widget, QAbstractItemView):
        title = widget.window().windowTitle().strip() if widget.window() is not None else ""
        return f"{title} list" if title else "List"
    view = widget.parentWidget()
    while view is not None and not isinstance(view, QAbstractItemView):
        view = view.parentWidget()
    if isinstance(view, QTableWidget):
        index = view.indexAt(view.viewport().mapFromGlobal(widget.mapToGlobal(widget.rect().center())))
        if index.isValid():
            column = view.horizontalHeaderItem(index.column())
            first = view.item(index.row(), 0)
            parts = [first.text() if first and index.column() else "", column.text() if column else ""]
            return " - ".join(p for p in (parts[0], parts[1]) if p) or f"Row {index.row() + 1}, column {index.column() + 1}"
    return ""


def audit_accessibility(root, fix: bool = True) -> list:
    """Give every unnamed interactive widget under ``root`` an accessible name.

    Buttons use their text or tooltip; inputs use their buddy label, placeholder or tooltip; lists and tables
    use their tooltip. Returns the widgets that still have no name, so a test (or a developer) can see what is left.
    """
    interactive = (QAbstractButton, QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QAbstractSpinBox,
                   QAbstractSlider, QAbstractItemView)
    unnamed = []
    for widget in [root, *root.findChildren(QWidget)]:
        if not isinstance(widget, interactive) or widget.accessibleName():
            continue
        # Line edits inside combo boxes and spin boxes are part of their parent, not separate controls.
        if isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), (QComboBox, QAbstractSpinBox)):
            continue
        if (isinstance(widget, (QScrollBar, QHeaderView)) or widget.objectName().startswith("qt_")
                or isinstance(widget, QAbstractButton) and isinstance(widget.parentWidget(), QAbstractItemView)):
            continue  # Qt's own parts of a list or table: the view carries the name
        name = ""
        if isinstance(widget, QAbstractButton):
            name = re.sub(r"\s+", " ", widget.text().replace("&", "")).strip()
        if not name and isinstance(widget, QAbstractButton) and isinstance(widget.parentWidget(), QLineEdit):
            # The clear / action button a QLineEdit draws inside itself.
            field = widget.parentWidget()
            owner = field.accessibleName() or _accessible_label_for(field)
            name = f"Clear {owner}" if owner and widget.toolTip() == "" else (widget.toolTip() or "Clear")
        name = name or _accessible_label_for(widget) or _cell_or_view_name(widget)
        if name and fix:
            widget.setAccessibleName(name)
        elif not name:
            unnamed.append(widget)
    return unnamed


class _AccessibilityNamer(QObject):
    """Application-wide filter: names the controls of every window the first time it is shown."""

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow() and not obj.property("_a11y_done"):
            obj.setProperty("_a11y_done", True)
            try:
                audit_accessibility(obj)
            except Exception:  # noqa: BLE001 - naming controls must never stop a window from opening
                pass
        return False


def install_accessibility_namer(app) -> None:
    """Install the filter once per application."""
    if getattr(app, "_a11y_namer", None) is None:
        app._a11y_namer = _AccessibilityNamer(app)
        app.installEventFilter(app._a11y_namer)


# ---------------------------------------------------------------------------
# Surfaces
# ---------------------------------------------------------------------------

class Card(QFrame):
    """A bordered surface. Fill `.body` (a QVBoxLayout) with content.

    When `interactive=True`, the card is clickable AND focusable: Tab
    lands on it, Enter/Space activate it, and the stylesheet draws a
    focus ring. That's what makes an interactive card a real control
    rather than a mouse-only shortcut."""

    clicked = Signal()

    def __init__(self, interactive: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setProperty("card", True)
        self.setProperty("interactive", interactive)
        self.setProperty("selected", False)
        self.setFrameShape(QFrame.NoFrame)
        if interactive:
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.StrongFocus)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(8)

    def set_selected(self, selected: bool) -> None:
        set_property(self, "selected", bool(selected))

    def mouseReleaseEvent(self, event) -> None:
        if (self.property("interactive") and event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if (self.property("interactive")
                and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space)):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

class Chip(QLabel):
    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setProperty("role", "chip")


def page_header(title: str, subtitle: str = "") -> QWidget:
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    heading = QLabel(title)
    heading.setProperty("role", "header")
    layout.addWidget(heading)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setProperty("role", "subtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)
    return host


class EmptyState(QWidget):
    """Centered icon + title + hint, with an optional call-to-action."""

    def __init__(self, icon_name: str, title: str, hint: str = "", action_text: str = "",
                 on_action: Optional[Callable] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._icon_name = icon_name
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(title)
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setProperty("role", "emptyTitle")
        self.title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setTextFormat(Qt.PlainText)
        self.hint_label.setProperty("role", "subtitle")
        self.hint_label.setAlignment(Qt.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(bool(hint))
        layout.addWidget(self.hint_label)

        self.action_button: Optional[IconPushButton] = None
        if action_text:
            self.action_button = IconPushButton(action_text, variant="accent")
            if on_action is not None:
                self.action_button.clicked.connect(lambda _c=False: on_action())
            layout.addSpacing(6)
            layout.addWidget(self.action_button, 0, Qt.AlignCenter)

        self._tint()
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._tint()

    def _tint(self) -> None:
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, palette()["muted"], 44, 3))


# ---------------------------------------------------------------------------
# Inline and transient messages
# ---------------------------------------------------------------------------

_LEVEL_ICON = {"info": "info", "success": "circle-check", "warning": "triangle-alert", "error": "circle-alert"}


class _Message(QFrame):
    """Shared layout for Banner and Toast: icon, wrapped text, optional action, close."""

    action_clicked = Signal()
    dismissed = Signal()

    def __init__(self, kind: str, message: str, level: str = "info", action_text: str = "",
                 closable: bool = True, parent: Optional[QWidget] = None,
                 with_level_chip: bool = False):
        super().__init__(parent)
        level = level if level in _LEVEL_ICON else "info"
        self.level = level
        self.setProperty(kind, True)
        self.setProperty("level", level)
        self.setFrameShape(QFrame.NoFrame)

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 8, 10)
        row.setSpacing(10)

        self.icon_label = QLabel()
        row.addWidget(self.icon_label, 0, Qt.AlignTop)

        # 2.4: colour-blind-safe level marker. The icon already carries
        # a distinct shape per level, but a text chip spelling the
        # level name makes it unmistakable without relying on colour
        # OR on recognizing the icon glyph. Only Banner opts in
        # (toasts are transient and short, so the chip is noise there).
        self.level_chip: Optional[QLabel] = None
        if with_level_chip:
            self.level_chip = QLabel()
            self.level_chip.setProperty("role", "chip")
            self.level_chip.setVisible(level != "info")
            if level != "info":
                self.level_chip.setText(tr(level.capitalize(), "UiKit"))
            row.addWidget(self.level_chip, 0, Qt.AlignVCenter)

        self.text_label = QLabel(message)
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.PlainText)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.text_label, 1)

        self.action_button: Optional[IconPushButton] = None
        if action_text:
            self.action_button = IconPushButton(action_text, variant="text")
            self.action_button.clicked.connect(lambda _c=False: self.action_clicked.emit())
            row.addWidget(self.action_button, 0, Qt.AlignVCenter)

        self.close_button: Optional[IconPushButton] = None
        if closable:
            self.close_button = icon_button("x", tr("Dismiss", "UiKit"), self.dismiss, icon_size=16)
            row.addWidget(self.close_button, 0, Qt.AlignTop)

        self._tint()
        theme_changed().connect(self._on_theme_changed)

    def _on_theme_changed(self, _name: str) -> None:
        self._tint()

    def _tint(self) -> None:
        from kit import level_colors
        accent = level_colors(current_theme())[self.level][1]
        self.icon_label.setPixmap(icons.pixmap(_LEVEL_ICON[self.level], accent, 20, 3))

    def dismiss(self) -> None:
        self.dismissed.emit()


class Banner(_Message):
    """Persistent inline message (e.g. 'FFmpeg not found'). Hides itself when dismissed."""

    def __init__(self, message: str, level: str = "info", action_text: str = "",
                 closable: bool = True, parent: Optional[QWidget] = None):
        super().__init__("banner", message, level, action_text, closable, parent,
                         with_level_chip=True)
        self.dismissed.connect(self.hide)

    def set_message(self, message: str, level: Optional[str] = None) -> None:
        self.text_label.setText(message)
        if level and level in _LEVEL_ICON:
            self.level = level
            set_property(self, "level", level)
            self._tint()
            # 2.4: keep the level chip in sync (it may be hidden for
            # "info", or shown with an updated label for other levels).
            if self.level_chip is not None:
                self.level_chip.setVisible(level != "info")
                if level != "info":
                    self.level_chip.setText(tr(level.capitalize(), "UiKit"))
        self.show()


class Toast(_Message):
    def __init__(self, message: str, level: str, action_text: str, parent: QWidget):
        super().__init__("toast", message, level, action_text, True, parent)
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.0)
        self.setGraphicsEffect(effect)
        self._effect = effect
        self._fade = QPropertyAnimation(effect, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self.auto_timer: Optional[QTimer] = None

    def fade_to(self, opacity: float, then: Optional[Callable] = None) -> None:
        """Phase 7: honours the OS reduced-motion preference. When it's
        on, the toast snaps to its target opacity instead of animating -
        the fade is decorative, and users who have asked their OS to
        minimise animation are the ones most likely to be hurt by it."""
        from kit import reduced_motion_enabled
        if reduced_motion_enabled():
            self._fade.stop()
            self._effect.setOpacity(opacity)
            if then is not None:
                then()
            return

        self._fade.stop()
        self._fade.setDuration(160)
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(opacity)
        if then is not None:
            self._fade.finished.connect(then)
        self._fade.start()


class ToastManager(QObject):
    """Stacks short-lived messages in the bottom-right corner of a window."""

    MAX_VISIBLE = 4
    TOAST_WIDTH = 380
    DEFAULT_MS = {"info": 4000, "success": 3500, "warning": 6500, "error": 8000}

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self.toasts: list = []
        window.installEventFilter(self)

    def show(self, message: str, level: str = "info", action_text: str = "",
             on_action: Optional[Callable] = None, duration_ms: Optional[int] = None) -> Toast:
        while len(self.toasts) >= self.MAX_VISIBLE:
            self.dismiss(self.toasts[0], animate=False)
        toast = Toast(message, level, action_text, self._window)
        toast.dismissed.connect(lambda t=toast: self.dismiss(t))
        if on_action is not None:
            toast.action_clicked.connect(lambda t=toast, cb=on_action: (cb(), self.dismiss(t)))
        self.toasts.append(toast)
        toast.show()
        toast.raise_()
        self._reposition()
        toast.fade_to(1.0)
        timer = QTimer(toast)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda t=toast: self.dismiss(t))
        toast.auto_timer = timer
        timer.start(duration_ms if duration_ms is not None else self.DEFAULT_MS.get(toast.level, 4000))
        return toast

    def dismiss(self, toast: Toast, animate: bool = True) -> None:
        if toast not in self.toasts:
            return
        self.toasts.remove(toast)
        if toast.auto_timer is not None:
            toast.auto_timer.stop()
        self._reposition()
        if animate:
            toast.fade_to(0.0, toast.deleteLater)
        else:
            toast.hide()
            toast.deleteLater()

    def dismiss_all(self) -> None:
        for toast in list(self.toasts):
            self.dismiss(toast, animate=False)

    def _reposition(self) -> None:
        margin = 18
        bottom = self._window.height() - margin
        status_bar = getattr(self._window, "statusBar", None)
        if callable(status_bar):
            bar = status_bar()
            if bar is not None and bar.isVisible():
                bottom -= bar.height()
        width = max(260, min(self.TOAST_WIDTH, self._window.width() - 2 * margin))
        for toast in reversed(self.toasts):
            layout = toast.layout()
            height = max(layout.heightForWidth(width), layout.minimumSize().height())
            toast.setFixedSize(width, height)
            toast.move(max(margin, self._window.width() - width - margin), max(margin, bottom - height))
            bottom -= height + 10

    def eventFilter(self, obj, event) -> bool:
        if obj is self._window and event.type() == QEvent.Resize:
            self._reposition()
        return False

# ============================================================================
# kit_base - Building blocks shared by the component kit:
# ============================================================================

STATE = core.base.STATE_OPACITY


# --- palette helpers ------------------------------------------------------------

def pal() -> dict:
    """Current theme palette (lazy import avoids a cycle with ui_kit)."""
    import kit as ui_kit
    return ui_kit.palette()


def theme_signal():
    import kit as ui_kit
    return ui_kit.theme_changed()


def color(hex_value: str, alpha: float = 1.0) -> QColor:
    c = QColor(hex_value)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


# Which palette role is the *content* colour on each button variant; the state
# layer and ripple use it, so they stay visible on light and dark surfaces.
_CONTENT_ROLE = {
    "accent": "accent_fg", "tonal": "on_secondary_container", "text": "accent",
    "danger": "bg", "icon": "fg",
}


# --- state layer + ripple -------------------------------------------------------

def _app_closing() -> bool:
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.closingDown()


class StateLayerOverlay(QWidget):
    """Transparent child widget painted on top of a button."""

    def __init__(self, button: QWidget):
        super().__init__(button)
        self._button = button
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)

        self._hover = Tween(self, 0.0, self.update, "fast")
        self._press = Tween(self, 0.0, self.update, "fast")
        self._focus = Tween(self, 0.0, self.update, "fast")
        self._ripple_size = Tween(self, 0.0, self.update, "emphasized")
        self._ripple_alpha = Tween(self, 0.0, self.update, "standard")
        self._ripple_center = QPointF()

        button.installEventFilter(self)
        self.setGeometry(button.rect())
        self.raise_()
        self.show()

    # -- event handling (events of the *button*) ----------------------------------

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        # Events can still arrive while the app is closing or after this
        # overlay was half torn down; never raise out of an event filter.
        button = getattr(self, "_button", None)
        if button is None or obj is not button or _app_closing():
            return False
        kind = event.type()
        if kind == QEvent.Resize or kind == QEvent.Show:
            self.setGeometry(self._button.rect())
            self.raise_()
        elif kind == QEvent.Enter:
            self._hover.to(1.0)
        elif kind == QEvent.Leave:
            self._hover.to(0.0)
            self._press.to(0.0)
        elif kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if self._button.isEnabled():
                self._press.to(1.0)
                self._start_ripple(event.position())
        elif kind == QEvent.MouseButtonRelease:
            self._press.to(0.0)
            self._ripple_alpha.to(0.0, "emphasized")
        elif kind == QEvent.FocusIn:
            if event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason):
                self._focus.to(1.0)
        elif kind == QEvent.FocusOut:
            self._focus.to(0.0)
        elif kind == QEvent.EnabledChange:
            self.update()
        return False

    def _start_ripple(self, pos: QPointF) -> None:
        if reduced():
            return
        self._ripple_center = QPointF(pos)
        self._ripple_size.jump(0.0)
        self._ripple_alpha.jump(1.0)
        self._ripple_size.to(1.0)

    # -- painting -------------------------------------------------------------------

    def _content_color(self) -> str:
        palette = pal()
        role = _CONTENT_ROLE.get(self._button.property("variant"), "fg")
        return palette.get(role, palette["fg"])

    def _radius(self) -> float:
        key = "icon" if self._button.property("variant") == "icon" else "button"
        return min(float(core.base.QSS_PILL.get(key, 16)), self.height() / 2.0)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._button.isEnabled():
            return
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        base = self._content_color()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipPath(rounded(rect, self._radius()))
        layers = (
            (self._hover.value, STATE["hover"]),
            (self._focus.value, STATE["focus"]),
            (self._press.value, STATE["pressed"]),
        )
        for amount, opacity in layers:
            if amount > 0.001:
                painter.fillRect(self.rect(), color(base, opacity * min(1.0, amount)))
        if self._ripple_alpha.value > 0.001 and self._ripple_size.value > 0.001:
            far = max(
                math.hypot(self._ripple_center.x() - x, self._ripple_center.y() - y)
                for x in (0, self.width()) for y in (0, self.height())
            )
            radius = far * min(1.0, self._ripple_size.value)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color(base, 0.14 * min(1.0, self._ripple_alpha.value)))
            painter.drawEllipse(self._ripple_center, radius, radius)
        painter.end()


class ButtonEffects(QObject):
    """Application-wide filter: attaches a StateLayerOverlay to every QPushButton
    and QToolButton the first time it is shown.

    Opt a button out with `button.setProperty("fx", False)`.
    """

    _instance: Optional["ButtonEffects"] = None

    @classmethod
    def install(cls, app) -> "ButtonEffects":
        if cls._instance is None:
            cls._instance = cls(app)
            app.installEventFilter(cls._instance)
        return cls._instance

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            if (event.type() == QEvent.Show and isinstance(obj, (QPushButton, QToolButton))
                    and not _app_closing()):
                self._attach(obj)
        except RuntimeError:
            pass          # widget deleted underneath us
        return False

    @staticmethod
    def _attach(button: QWidget) -> None:
        if button.property("fx") is False:
            return
        if button.findChild(StateLayerOverlay, options=Qt.FindDirectChildrenOnly) is not None:
            return
        if isinstance(button.parent(), QTabBar):
            return  # tab scroll arrows
        if button.width() < 20 or button.height() < 20:
            return
        StateLayerOverlay(button)


# --- hover lift -------------------------------------------------------------------

class _HoverLift(QObject):
    def __init__(self, widget: QWidget, rest: int, hover: int):
        super().__init__(widget)
        self._widget = widget
        self._rest = core.base.elevation(rest)
        self._hover = core.base.elevation(hover)
        self._effect = QGraphicsDropShadowEffect(widget)
        widget.setGraphicsEffect(self._effect)
        self._t = Tween(self, 0.0, self._apply, "standard")
        widget.installEventFilter(self)
        theme_signal().connect(self._apply)
        self._apply()

    def _apply(self, *_args) -> None:
        t = max(0.0, min(1.0, self._t.value))
        blur = self._rest[0] + (self._hover[0] - self._rest[0]) * t
        yoff = self._rest[1] + (self._hover[1] - self._rest[1]) * t
        alpha = self._rest[2] + (self._hover[2] - self._rest[2]) * t
        shadow = pal().get("shadow", "#000000")
        self._effect.setBlurRadius(blur)
        self._effect.setOffset(0, yoff)
        self._effect.setColor(color(shadow, alpha / 255.0))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.Enter:
            self._t.to(1.0)
        elif kind == QEvent.Leave:
            self._t.to(0.0)
        return False


def hover_lift(widget: QWidget, rest: int = 1, hover: int = 2) -> None:
    """Give `widget` a drop shadow that grows from elevation `rest` to `hover`
    while the pointer is over it. Use on containers (cards), not list rows."""
    _HoverLift(widget, rest, hover)

# ============================================================================
# kit_widgets - Component kit, part 2: custom-painted Material 3 (Expressive) controls.
# ============================================================================

STATE = core.base.STATE_OPACITY


def _icon_pixmap(name: str, role: str, size: int):
    return icons.pixmap(name, pal().get(role, role), size, 3)


def _focus_ring(painter: QPainter, rect: QRectF, radius: float) -> None:
    pen = QPen(color(pal()["accent"]), 2)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    # The 2px stroke must sit fully inside the widget: centred on the edge it was clipped on the sides.
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))


def _keyboard_focus(widget: QWidget) -> bool:
    return widget.hasFocus()


# =============================================================================
# Segmented
# =============================================================================

class Segmented(QWidget):
    """A pill-shaped single-choice control.

        seg = Segmented([("mp4", "MP4"), ("mkv", "MKV"), ("webm", "WebM")], value="mp4")
        seg.valueChanged.connect(print)

    Options are (value, label) or (value, label, icon_name).
    """

    valueChanged = Signal(object)

    HEIGHT = 40
    MIN_SEGMENT = 72

    def __init__(self, options: Sequence[Tuple] = (), value=None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._options: List[Tuple] = []
        self._value = None
        self._hover = -1
        self._pressed = -1
        self._disabled = set()
        self._seg_w = self.MIN_SEGMENT
        self._laid_out_w = None
        self._x = Tween(self, 0.0, self.update, "emphasized")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        ui_kit.theme_changed().connect(self.update)
        self.setOptions(options, value)

    # -- API ---------------------------------------------------------------------

    def setOptions(self, options: Sequence[Tuple], value=None) -> None:  # noqa: N802
        self._options = [tuple(o) for o in options]
        values = [o[0] for o in self._options]
        if value in values:
            self._value = value
        elif self._value in values:
            pass
        else:
            self._value = values[0] if values else None
        self._disabled = {v for v in self._disabled if v in values}
        self._measure()
        self._x.jump(self._target_x())
        self.updateGeometry()
        self.update()

    def options(self) -> List[Tuple]:
        return list(self._options)

    def value(self):
        return self._value

    def setValue(self, value, emit: bool = True) -> None:  # noqa: N802
        if value == self._value or value not in [o[0] for o in self._options]:
            return
        self._value = value
        self._x.to(self._target_x())
        self.update()
        if emit:
            self.valueChanged.emit(value)

    def setValueEnabled(self, value, enabled: bool) -> None:  # noqa: N802
        (self._disabled.discard if enabled else self._disabled.add)(value)
        self.update()

    def isValueEnabled(self, value) -> bool:  # noqa: N802
        return value not in self._disabled

    # -- geometry ---------------------------------------------------------------

    def _measure(self) -> None:
        metrics = QFontMetrics(self.font())
        widest = 0
        for option in self._options:
            width = metrics.horizontalAdvance(str(option[1])) + 40
            if len(option) > 2 and option[2]:
                width += 26
            widest = max(widest, width)
        self._seg_w = max(self.MIN_SEGMENT, widest + 14)  # +14 leaves room for the check

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(max(1, len(self._options)) * self._seg_w + 2, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _index_of(self, value) -> int:
        for i, option in enumerate(self._options):
            if option[0] == value:
                return i
        return -1

    def _seg_width(self) -> float:
        return (self.width() - 2) / max(1, len(self._options))

    def _target_x(self) -> float:
        return 1 + max(0, self._index_of(self._value)) * self._seg_width()

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self._laid_out_w != self.width():
            self._laid_out_w = self.width()
            self._x.jump(self._target_x())
        super().resizeEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._measure()
            self.updateGeometry()
        super().changeEvent(event)

    def _segment_at(self, pos) -> int:
        if not self._options:
            return -1
        index = int((pos.x() - 1) // max(1.0, self._seg_width()))
        return index if 0 <= index < len(self._options) else -1

    # -- input ------------------------------------------------------------------

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self._segment_at(event.position())
        if index != self._hover:
            self._hover = index
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed = self._segment_at(event.position())
            self.setFocus(Qt.MouseFocusReason)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            index = self._segment_at(event.position())
            if index >= 0 and index == self._pressed and self._options[index][0] not in self._disabled:
                self.setValue(self._options[index][0])
            self._pressed = -1

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = 0
        key = event.key()
        if key in (Qt.Key_Right, Qt.Key_Down):
            step = -1 if self.layoutDirection() == Qt.RightToLeft and key == Qt.Key_Right else 1
        elif key in (Qt.Key_Left, Qt.Key_Up):
            step = 1 if self.layoutDirection() == Qt.RightToLeft and key == Qt.Key_Left else -1
        elif key in (Qt.Key_Home, Qt.Key_End):
            self._move_to_edge(first=(key == Qt.Key_Home))
            event.accept()
            return
        if step:
            self._move(step)
            event.accept()
            return
        super().keyPressEvent(event)

    def _enabled_indices(self) -> List[int]:
        return [i for i, o in enumerate(self._options) if o[0] not in self._disabled]

    def _move(self, step: int) -> None:
        indices = self._enabled_indices()
        if not indices:
            return
        current = self._index_of(self._value)
        candidates = [i for i in indices if (i - current) * step > 0]
        if candidates:
            pick = min(candidates, key=lambda i: abs(i - current))
            self.setValue(self._options[pick][0])

    def _move_to_edge(self, first: bool) -> None:
        indices = self._enabled_indices()
        if indices:
            self.setValue(self._options[indices[0] if first else indices[-1]][0])

    # -- painting ---------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._options:
            return
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = outer.height() / 2
        painter.setPen(QPen(color(palette["outline"] if "outline" in palette else palette["border"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(outer, radius, radius)

        seg_w = self._seg_width()
        # Sliding highlight.
        inner = QRectF(self._x.value + 3, 4, seg_w - 6, self.height() - 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette["secondary_container"]))
        painter.drawRoundedRect(inner, inner.height() / 2, inner.height() / 2)

        font = self.font()
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        selected_index = self._index_of(self._value)
        for i, option in enumerate(self._options):
            value, label = option[0], str(option[1])
            icon_name = option[2] if len(option) > 2 else None
            cell = QRectF(1 + i * seg_w, 0, seg_w, self.height())
            disabled = value in self._disabled
            is_selected = i == selected_index
            if i == self._hover and not is_selected and not disabled:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color(palette["fg"], STATE["hover"]))
                hover_rect = cell.adjusted(3, 4, -3, -4)
                painter.drawRoundedRect(hover_rect, hover_rect.height() / 2, hover_rect.height() / 2)
            text_color = palette["on_secondary_container"] if is_selected else palette["fg"]
            alpha = STATE["disabled_content"] if disabled else 1.0
            painter.setPen(color(text_color, alpha))
            glyph = "check" if is_selected else icon_name
            glyph_w = 22 if glyph else 0
            text_w = min(metrics.horizontalAdvance(label), cell.width() - 24 - glyph_w)
            start = cell.center().x() - (text_w + glyph_w) / 2
            if glyph:
                pm = icons.pixmap(glyph, text_color, 16, 3)
                painter.setOpacity(alpha)
                painter.drawPixmap(QPointF(start, cell.center().y() - 8), pm)
                painter.setOpacity(1.0)
            text_rect = QRectF(start + glyph_w, 0, text_w + 2, self.height())
            elided = metrics.elidedText(label, Qt.ElideRight, int(text_w) + 1)
            painter.drawText(text_rect.translated(0, 0), Qt.AlignVCenter | Qt.AlignLeft, elided)
        if _keyboard_focus(self):
            _focus_ring(painter, outer, radius)
        painter.end()


# =============================================================================
# FilterChip / ChipGroup
# =============================================================================

class FilterChip(QAbstractButton):
    """Toggle chip. `caption` adds a small second line (e.g. an estimated size)."""

    CHECK_SLOT = 18  # width reserved for the check mark that slides in when selected

    def __init__(self, text: str = "", caption: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setText(text)
        self._caption = caption
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._hover = Tween(self, 0.0, self.update, "fast")
        self._check = Tween(self, 0.0, self.update, "spring")
        self.toggled.connect(lambda on: self._check.to(1.0 if on else 0.0))
        ui_kit.theme_changed().connect(self.update)

    def caption(self) -> str:
        return self._caption

    def setCaption(self, caption: str) -> None:  # noqa: N802
        self._caption = caption
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self.font())
        widest = metrics.horizontalAdvance(self.text())
        if self._caption:
            widest = max(widest, int(metrics.horizontalAdvance(self._caption) * 0.85))
        return QSize(widest + self.CHECK_SLOT + 28, 52 if self._caption else 34)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(rect.height() / 2, 18.0)
        checked = self.isChecked()
        enabled = self.isEnabled()
        fill = palette["secondary_container"] if checked else None
        content = palette["on_secondary_container"] if checked else palette["fg"]
        alpha = 1.0 if enabled else STATE["disabled_content"]
        path = rounded(rect, radius)
        if fill:
            painter.fillPath(path, color(fill, alpha))
        else:
            painter.setPen(QPen(color(palette.get("outline", palette["border"]), alpha), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        if enabled and self._hover.value > 0.001:
            painter.fillPath(path, color(content, STATE["hover"] * self._hover.value))
        if self.isDown() and enabled:
            painter.fillPath(path, color(content, STATE["pressed"]))

        font = self.font()
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(color(content, alpha))
        t = max(0.0, min(1.0, self._check.value))
        # Content is centred; when selected, a check slides in on the left and
        # the text makes room for it.
        small = self.font()
        small.setPointSizeF(max(7.0, (small.pointSizeF() or 10.5) * 0.85))
        label_w = QFontMetrics(font).horizontalAdvance(self.text())
        caption_w = QFontMetrics(small).horizontalAdvance(self._caption) if self._caption else 0
        block_w = max(label_w, caption_w)
        start = rect.center().x() - (block_w + self.CHECK_SLOT * t) / 2
        text_x = start + self.CHECK_SLOT * t
        if self._caption:
            top = QRectF(text_x, rect.y() + 6, block_w + 4, 22)
            painter.drawText(top, Qt.AlignVCenter | Qt.AlignLeft, self.text())
            painter.setFont(small)
            painter.setPen(color(palette["on_secondary_container"] if checked else palette["muted"], alpha))
            bottom = QRectF(text_x, rect.y() + 26, block_w + 4, 18)
            painter.drawText(bottom, Qt.AlignVCenter | Qt.AlignLeft, self._caption)
        else:
            painter.drawText(QRectF(text_x, rect.y(), block_w + 4, rect.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, self.text())
        if t > 0.01:
            painter.setOpacity(min(1.0, t))
            pm = icons.pixmap("check", content, 14, 3)
            painter.drawPixmap(QPointF(start, rect.center().y() - 7), pm)
            painter.setOpacity(1.0)
        if _keyboard_focus(self):
            _focus_ring(painter, rect, radius)
        painter.end()


class ChipGroup(QWidget):
    """A wrapping row of FilterChips.

        group = ChipGroup(exclusive=True)
        group.addChip("1080", "1080p", caption="~148 MB")
        group.valueChanged.connect(...)          # exclusive: the chosen value
        group.valuesChanged.connect(...)         # multiple: list of chosen values
    """

    valueChanged = Signal(object)
    valuesChanged = Signal(list)

    SPACING = 8

    def __init__(self, exclusive: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._exclusive = exclusive
        self._chips = {}
        self._order: List = []
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # Chips are positioned by hand (no QLayout subclass), which keeps wrapping
    # simple and avoids Python-subclassed layouts, which are fragile in PySide.
    def _reflow(self, width: int, apply: bool) -> int:
        x = y = row_h = 0
        for value in self._order:
            chip = self._chips[value]
            hint = chip.sizeHint()
            if x + hint.width() > width and row_h > 0:
                x = 0
                y += row_h + self.SPACING
                row_h = 0
            if apply:
                chip.setGeometry(x, y, hint.width(), hint.height())
            x += hint.width() + self.SPACING
            row_h = max(row_h, hint.height())
        return y + row_h

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._reflow(self.width(), True)
        super().resizeEvent(event)

    def _changed(self) -> None:
        self._reflow(self.width(), True)
        self.updateGeometry()

    def addChip(self, value, text: str, caption: str = "", checked: bool = False) -> FilterChip:  # noqa: N802
        chip = FilterChip(text, caption)
        chip.setParent(self)
        chip.setAccessibleName(text)
        self._chips[value] = chip
        self._order.append(value)
        chip.toggled.connect(lambda on, v=value: self._on_toggled(v, on))
        chip.show()
        if checked:
            chip.setChecked(True)
        self._changed()
        return chip

    def clear(self) -> None:
        for chip in self._chips.values():
            chip.hide()
            chip.setParent(None)
            chip.deleteLater()
        self._chips.clear()
        self._order.clear()
        self._changed()

    def chip(self, value) -> Optional[FilterChip]:
        return self._chips.get(value)

    def values(self) -> list:
        return [v for v in self._order if self._chips[v].isChecked()]

    def value(self):
        chosen = self.values()
        return chosen[0] if chosen else None

    def setValues(self, values: Iterable) -> None:  # noqa: N802
        wanted = set(values)
        for value, chip in self._chips.items():
            chip.setChecked(value in wanted)

    def setValue(self, value) -> None:  # noqa: N802
        self.setValues([value])

    def _on_toggled(self, value, on: bool) -> None:
        if self._exclusive:
            if on:
                for other, chip in self._chips.items():
                    if other != value and chip.isChecked():
                        chip.blockSignals(True)
                        chip.setChecked(False)
                        chip.blockSignals(False)
                        chip._check.to(0.0)
                        chip.update()
                self.valueChanged.emit(value)
            elif not self.values():
                # A single-choice group never ends up empty: re-check the chip.
                self._chips[value].blockSignals(True)
                self._chips[value].setChecked(True)
                self._chips[value].blockSignals(False)
                # N7: the chip's own toggled handler already animated the
                # check mark away; bring it back.
                self._chips[value]._check.to(1.0)
                self._chips[value].update()
            return
        self.valuesChanged.emit(self.values())

    def sizeHint(self) -> QSize:  # noqa: N802
        width = max(200, self.width())
        return QSize(width, self._reflow(width, False))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        widest = max((c.sizeHint().width() for c in self._chips.values()), default=0)
        return QSize(widest, self._reflow(max(widest, 1), False))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._reflow(max(1, width), False)


# =============================================================================
# Switch
# =============================================================================

class Switch(QAbstractButton):
    """52x32 Material switch. Use like a checkbox: isChecked(), toggled(bool)."""

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._pos = Tween(self, 1.0 if checked else 0.0, self.update, "spring")
        self._hover = Tween(self, 0.0, self.update, "fast")
        if checked:
            self.setChecked(True)
        self.toggled.connect(lambda on: self._pos.to(1.0 if on else 0.0))
        ui_kit.theme_changed().connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(52, 32)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        p = max(0.0, min(1.0, self._pos.value))
        alpha = 1.0 if self.isEnabled() else STATE["disabled_content"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        track = QRectF(2, 4, 48, 24)
        on = self.isChecked()
        track_on = palette["accent"]
        track_off = palette["surface_container_highest"] if "surface_container_highest" in palette else palette["surface_high"]
        painter.setBrush(color(track_on if on else track_off, alpha))
        if on:
            painter.setPen(Qt.NoPen)
        else:
            painter.setPen(QPen(color(palette.get("outline", palette["border"]), alpha), 2))
        painter.drawRoundedRect(track, 12, 12)
        # Thumb grows from 16 (off) to 24 (on) and slides.
        diameter = 16 + 8 * p + (2 if self.isDown() else 0)
        cx = track.left() + 12 + (track.width() - 24) * p
        cy = track.center().y()
        if self._hover.value > 0.01 and self.isEnabled():
            halo = color(palette["accent"] if on else palette["fg"], STATE["hover"] * self._hover.value)
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(cx, cy), 20, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette["accent_fg"] if on else palette.get("outline", palette["muted"]), alpha))
        painter.drawEllipse(QPointF(cx, cy), diameter / 2, diameter / 2)
        if p > 0.5:
            painter.setOpacity((p - 0.5) * 2)
            painter.drawPixmap(QPointF(cx - 7, cy - 7), icons.pixmap("check", palette["accent"], 14, 3))
            painter.setOpacity(1.0)
        if _keyboard_focus(self):
            _focus_ring(painter, QRectF(0, 1, 52, 30), 15)
        painter.end()


# =============================================================================
# TextField
# =============================================================================

class TextField(QWidget):
    """Filled text field with a floating label.

        field = TextField("Download folder", icon="folder", clearable=True)
        field.set_error("Folder doesn't exist")   # red outline + message
        field.set_helper("Where files are saved") # shown when there's no error
    """

    textChanged = Signal(str)
    returnPressed = Signal()

    FIELD_H = 56

    def __init__(self, label: str = "", text: str = "", placeholder: str = "",
                 icon: Optional[str] = None, clearable: bool = False,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._label = label
        self._icon = icon
        self._clearable = clearable
        self._helper = ""
        self._error = ""
        self._focused = False
        self._clear_hover = False
        self.edit = QLineEdit(self)
        self.edit.setStyleSheet("QLineEdit { background: transparent; border: none; padding: 0; }")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFrame(False)
        self.edit.setText(text)
        self.edit.textChanged.connect(self._on_text)
        self.edit.returnPressed.connect(self.returnPressed.emit)
        self.edit.installEventFilter(self)
        self.setFocusProxy(self.edit)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._float = Tween(self, 1.0 if text else 0.0, self.update, "standard")
        self._line = Tween(self, 0.0, self.update, "standard")
        if label:
            self.edit.setAccessibleName(label)
        ui_kit.theme_changed().connect(self.update)
        self._place()

    # -- API ---------------------------------------------------------------------

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:  # noqa: N802
        self.edit.setText(text)

    def set_error(self, message: str) -> None:
        self._error = message
        self.updateGeometry()
        self.update()

    def set_helper(self, message: str) -> None:
        self._helper = message
        self.updateGeometry()
        self.update()

    def error(self) -> str:
        return self._error

    def floated(self) -> bool:
        return self._float.target >= 0.5

    # -- internals ---------------------------------------------------------------

    def _support_text(self) -> str:
        return self._error or self._helper

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(260, self.FIELD_H + (22 if self._support_text() else 0))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, self.sizeHint().height())

    def _left_pad(self) -> int:
        return 16 + (36 if self._icon else 0)

    def _right_pad(self) -> int:
        return 16 + (28 if self._clearable and self.edit.text() else 0)

    def _place(self) -> None:
        top = 22 if self._label else 16
        self.edit.setGeometry(
            self._left_pad(), top, max(10, self.width() - self._left_pad() - self._right_pad()),
            self.FIELD_H - top - 6,
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._place()
        super().resizeEvent(event)

    def _on_text(self, text: str) -> None:
        self._float.to(1.0 if (text or self._focused) else 0.0)
        self._place()
        self.update()
        self.textChanged.emit(text)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.edit:
            if event.type() == QEvent.FocusIn:
                self._focused = True
                self._float.to(1.0)
                self._line.to(1.0)
            elif event.type() == QEvent.FocusOut:
                self._focused = False
                self._float.to(1.0 if self.edit.text() else 0.0)
                self._line.to(0.0)
        return False

    def _clear_rect(self) -> QRectF:
        return QRectF(self.width() - 40, (self.FIELD_H - 24) / 2, 24, 24)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        over = bool(self._clearable and self.edit.text() and self._clear_rect().contains(event.position()))
        if over != self._clear_hover:
            self._clear_hover = over
            self.setCursor(Qt.PointingHandCursor if over else Qt.IBeamCursor)
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (event.button() == Qt.LeftButton and self._clearable and self.edit.text()
                and self._clear_rect().contains(event.position())):
            self.edit.clear()
        self.edit.setFocus(Qt.MouseFocusReason)

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(0, 0, self.width(), self.FIELD_H)
        enabled = self.isEnabled()
        fill = palette.get("surface_container_highest", palette["surface_high"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(fill, 1.0 if enabled else STATE["disabled_container"] * 4))
        painter.drawRoundedRect(box, 12, 12)

        error = bool(self._error)
        accent = palette.get("error", palette["danger"]) if error else palette["accent"]
        line_color = accent if (self._focused or error) else palette.get("outline", palette["muted"])
        # Bottom indicator: a thin line along the bottom edge (clipped to the
        # rounded box); when focused a thicker accent line grows from the centre.
        painter.save()
        painter.setClipPath(rounded(box, 12))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(line_color))
        painter.drawRect(QRectF(0, self.FIELD_H - 1, self.width(), 1))
        grow = 1.0 if error else max(0.0, min(1.0, self._line.value))
        if grow > 0.001:
            half = self.width() / 2 * grow
            painter.setBrush(color(accent))
            painter.drawRect(QRectF(self.width() / 2 - half, self.FIELD_H - 2, half * 2, 2))
        painter.restore()

        if self._icon:
            painter.drawPixmap(QPointF(16, (self.FIELD_H - 20) / 2),
                               icons.pixmap(self._icon, palette["muted"], 20, 3))

        if self._label:
            t = max(0.0, min(1.0, self._float.value))
            font = self.font()
            big = font.pointSizeF() if font.pointSizeF() > 0 else 10.5
            font.setPointSizeF(big - (big * 0.25) * t)
            painter.setFont(font)
            painter.setPen(color(accent if (self._focused or error) else palette["muted"]))
            y_rest = (self.FIELD_H - QFontMetrics(font).height()) / 2
            y_float = 6
            y = y_rest + (y_float - y_rest) * t
            painter.drawText(QPointF(self._left_pad(), y + QFontMetrics(font).ascent()), self._label)

        if self._clearable and self.edit.text():
            rect = self._clear_rect()
            if self._clear_hover:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color(palette["fg"], STATE["hover"]))
                painter.drawEllipse(rect)
            painter.drawPixmap(QPointF(rect.x() + 4, rect.y() + 4), icons.pixmap("x", palette["muted"], 16, 3))

        support = self._support_text()
        if support:
            small = self.font()
            small.setPointSizeF(max(7.5, (small.pointSizeF() or 10.5) * 0.85))
            painter.setFont(small)
            painter.setPen(color(palette.get("error", palette["danger"]) if error else palette["muted"]))
            painter.drawText(QPointF(16, self.FIELD_H + 16), support)
        painter.end()


# =============================================================================
# WavyProgress
# =============================================================================

class WavyProgress(QWidget):
    """Progress bar with a wavy active segment while work is running.

    value is 0-100. Set indeterminate=True when the amount is unknown. When
    value reaches 100 the wave flattens. With reduced motion the wave is static.
    """

    def __init__(self, value: float = 0.0, indeterminate: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._value = _clamp_pct(value)
        self._indeterminate = indeterminate
        self._phase = 0.0
        self._amp = Tween(self, 1.0, self.update, "standard")
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._advance)
        self.setMinimumHeight(16)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        ui_kit.theme_changed().connect(self.update)
        self._sync_timer()

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:  # noqa: N802
        self._value = _clamp_pct(value)
        self._amp.to(0.0 if self._value >= 100.0 else 1.0)
        self._sync_timer()
        self.update()

    def setIndeterminate(self, flag: bool) -> None:  # noqa: N802
        self._indeterminate = bool(flag)
        self._sync_timer()
        self.update()

    def isIndeterminate(self) -> bool:  # noqa: N802
        return self._indeterminate

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, 16)

    def _animating(self) -> bool:
        return (self._indeterminate or self._value < 100.0) and not reduced()

    def _sync_timer(self) -> None:
        if self._animating() and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        self._sync_timer()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _advance(self) -> None:
        self._phase = (self._phase + 0.22) % (math.tau * 100)
        self.update()

    def _wave(self, x0: float, x1: float, cy: float, amp: float) -> QPainterPath:
        path = QPainterPath()
        step = 2.0
        x = x0
        path.moveTo(x0, cy + amp * math.sin(x0 / 7.0 - self._phase))
        while x < x1:
            x = min(x1, x + step)
            path.lineTo(x, cy + amp * math.sin(x / 7.0 - self._phase))
        return path

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, cy = float(self.width()), self.height() / 2.0
        pad = 3.0
        track = color(palette["secondary_container"])
        active = color(palette["accent"])
        painter.setBrush(Qt.NoBrush)
        pen = QPen(track, 4)
        pen.setCapStyle(Qt.RoundCap)
        amp = 3.0 * max(0.0, min(1.0, self._amp.value))
        if reduced():
            amp = min(amp, 2.0)

        if self._indeterminate:
            painter.setPen(pen)
            painter.drawLine(QPointF(pad, cy), QPointF(w - pad, cy))
            seg = (w - 2 * pad) * 0.35
            travel = (w - 2 * pad) + seg
            head = (self._phase * 14) % travel - seg + pad
            x0, x1 = max(pad, head), min(w - pad, head + seg)
            if x1 > x0:
                pen.setColor(active)
                painter.setPen(pen)
                painter.drawPath(self._wave(x0, x1, cy, amp))
            painter.end()
            return

        end = pad + (w - 2 * pad) * (self._value / 100.0)
        gap = 5.0
        if self._value < 100.0:
            painter.setPen(pen)
            painter.drawLine(QPointF(min(w - pad, end + gap), cy), QPointF(w - pad, cy))
        if end > pad + 0.5:
            pen.setColor(active)
            painter.setPen(pen)
            painter.drawPath(self._wave(pad, end, cy, amp))
        painter.end()


# =============================================================================
# Skeleton
# =============================================================================

class Skeleton(QWidget):
    """Rounded placeholder block with a moving shimmer. Show these while a
    playlist or preview is loading, then swap in the real widgets."""

    def __init__(self, width: Optional[int] = None, height: int = 16, radius: int = 8,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._radius = radius
        self._phase = 0.0
        if width:
            self.setFixedWidth(width)
        self.setFixedHeight(height)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)
        ui_kit.theme_changed().connect(self.update)

    def _advance(self) -> None:
        self._phase = (self._phase + 0.025) % 1.0
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        if not reduced():
            self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QLinearGradient
        palette = pal()
        base = palette.get("surface_container_high", palette["surface_high"])
        light = palette.get("surface_container_highest", palette["border"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        path = rounded(rect, min(self._radius, rect.height() / 2))
        painter.fillPath(path, color(base))
        if not reduced():
            w = max(1.0, rect.width())
            x = -w * 0.5 + self._phase * w * 2.0
            gradient = QLinearGradient(x, 0, x + w * 0.6, 0)
            gradient.setColorAt(0.0, color(light, 0.0))
            gradient.setColorAt(0.5, color(light, 0.9))
            gradient.setColorAt(1.0, color(light, 0.0))
            painter.setClipPath(path)
            painter.fillRect(rect, gradient)
        painter.end()


# =============================================================================
# ElevatedCard
# =============================================================================

class ElevatedCard(ui_kit.Card):
    """kit.Card with a drop shadow that rises while the pointer is over it."""

    def __init__(self, interactive: bool = False, rest: int = 1, hover: int = 2,
                 parent: Optional[QWidget] = None):
        super().__init__(interactive=interactive, parent=parent)
        self.setProperty("elevated", True)
        hover_lift(self, rest, hover)

# ============================================================================
# surfaces - Surfaces: the containers that hold content, and the motion between them.
# ============================================================================

RADIUS_XL = core.base.RADIUS["xl"]  # 28 px: dialogs and sheets


def _animate(owner: QObject, start: float, end: float, token: str,
             on_value: Callable[[float], None],
             on_finished: Optional[Callable[[], None]] = None) -> Optional[QVariantAnimation]:
    """Run a one-shot tween. With reduced motion it jumps and finishes at once.
    Returns the animation (keep a reference) or None when it finished instantly."""
    ms = motion.duration(token)
    if ms <= 0:
        on_value(end)
        if on_finished is not None:
            on_finished()
        return None
    anim = QVariantAnimation(owner)
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setDuration(ms)
    anim.setEasingCurve(motion.easing(token))
    anim.valueChanged.connect(lambda value: on_value(float(value)))
    if on_finished is not None:
        anim.finished.connect(on_finished)
    anim.start()
    return anim


# ---------------------------------------------------------------------------
# Page transitions
# ---------------------------------------------------------------------------

class _Veil(QWidget):
    """Paints a snapshot of the page that was just left, fading and drifting away."""

    RISE = 10  # px the old page drifts upward while it fades

    def __init__(self, parent: QWidget, snapshot):
        super().__init__(parent)
        self._snapshot = snapshot
        self.progress = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def set_progress(self, value: float) -> None:
        self.progress = value
        self.update()

    OUT = 0.35   # share of the transition in which the old page fades; the new page appears after it

    def paintEvent(self, _event) -> None:  # noqa: N802
        """Old page fades out over an opaque cover, then the cover lifts. The two pages are never
        drawn through each other, so their text cannot overlap (the old snapshot has transparent gaps)."""
        painter = QPainter(self)
        p = max(0.0, min(1.0, self.progress))
        cover = 1.0 if p < self.OUT else max(0.0, 1.0 - (p - self.OUT) / (1.0 - self.OUT))
        if cover > 0.0:
            painter.setOpacity(cover)
            painter.fillRect(self.rect(), QColor(pal()["bg"]))
        old = max(0.0, 1.0 - p / self.OUT)
        if old > 0.0:
            painter.setOpacity(old)
            painter.drawPixmap(QPointF(0, -self.RISE * p), self._snapshot)
        painter.end()


class FadeStack(QStackedWidget):
    """A QStackedWidget that cross-fades between pages.

    The new page is shown immediately; a snapshot of the old one fades out on
    top of it. No effect is ever put on a real page, so heavy pages stay fast.
    Skips the fade when motion is reduced, the stack is hidden, or it has no size.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._veil: Optional[_Veil] = None
        self._anim: Optional[QVariantAnimation] = None

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        self._switch(index)

    def setCurrentWidget(self, widget: QWidget) -> None:  # noqa: N802
        self._switch(self.indexOf(widget))

    @property
    def transitioning(self) -> bool:
        return self._veil is not None

    def _switch(self, index: int) -> None:
        old = self.currentWidget()
        if (index == self.currentIndex() or old is None or not self.isVisible()
                or motion.reduced() or self.width() < 8 or self.height() < 8):
            self._finish()
            QStackedWidget.setCurrentIndex(self, index)
            return
        self._finish()
        snapshot = self._snapshot_of(old)
        QStackedWidget.setCurrentIndex(self, index)
        self._veil = _Veil(self, snapshot)
        self._anim = _animate(self, 0.0, 1.0, "standard", self._veil.set_progress, self._finish)
        # Safety net: if the animation never reports finished (hidden window, stalled timer) the cover must not stay.
        QTimer.singleShot(motion.duration("standard") + 250, lambda veil=self._veil: self._expire(veil))

    @staticmethod
    def _snapshot_of(page: QWidget):
        """The page's content on a transparent background. ``grab()`` fills with the default window
        colour (light), which showed as a pale ghost page on every switch in the dark themes."""
        ratio = page.devicePixelRatioF()
        pixmap = QPixmap(page.size() * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        page.render(pixmap, QPoint(), QRegion(), QWidget.DrawChildren)
        return pixmap

    def _expire(self, veil) -> None:
        if self._veil is veil:
            self._finish()

    def _finish(self) -> None:
        if self._anim is not None:
            anim, self._anim = self._anim, None
            anim.stop()
            anim.deleteLater()
        if self._veil is not None:
            veil, self._veil = self._veil, None
            veil.hide()
            veil.deleteLater()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._veil is not None:
            self._veil.setGeometry(self.rect())


# ---------------------------------------------------------------------------
# Dialog base
# ---------------------------------------------------------------------------

class _Surface(QFrame):
    """The rounded card of a dialog; paints itself from the live palette."""

    def __init__(self, parent: QWidget, radius: int = RADIUS_XL):
        super().__init__(parent)
        self._radius = radius
        self.setObjectName("expSurface")

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        import glass
        # Dialogs get glass with a high opacity floor: readable first, translucent second.
        glass.paint_glass_path(painter, path, rect, palette, floor=0.88)
        painter.end()


class _Header(QWidget):
    """Title row. Dragging it moves the (frameless) dialog."""

    def __init__(self, dialog: QDialog):
        super().__init__(dialog)
        self._dialog = dialog

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            handle = self._dialog.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
        super().mousePressEvent(event)


class ExpressiveDialog(QDialog):
    """Frameless dialog with a 28 px rounded surface, shadow, title row, a body
    layout and a right-aligned button row.

        dialog = ExpressiveDialog(self, "Rename file", width=440)
        dialog.body_layout.addWidget(QLabel("..."))
        dialog.add_button("Cancel", role="reject")
        dialog.add_button("Rename", "accent", role="accept", default=True)
        if dialog.exec(): ...
    """

    SHADOW = 28  # transparent margin that holds the drop shadow

    def __init__(self, parent: Optional[QWidget] = None, title: str = "", *, width: int = 460,
                 icon: Optional[str] = None, closable: bool = True, modal: bool = True):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(modal)
        self.setWindowTitle(title)
        self.setMinimumWidth(width + 2 * self.SHADOW)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.SHADOW, self.SHADOW, self.SHADOW, self.SHADOW)
        self.surface = _Surface(self)
        outer.addWidget(self.surface)
        shadow = QGraphicsDropShadowEffect(self.surface)
        blur, y_offset, alpha = core.base.elevation(3)
        shadow.setBlurRadius(blur + 12)
        shadow.setOffset(0, y_offset)
        shadow.setColor(QColor(0, 0, 0, alpha + 24))
        self.surface.setGraphicsEffect(shadow)

        column = QVBoxLayout(self.surface)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.header = _Header(self)
        head = QHBoxLayout(self.header)
        head.setContentsMargins(24, 22, 14, 6)
        head.setSpacing(12)
        self._icon_label = QLabel()
        self._icon_label.setVisible(False)
        head.addWidget(self._icon_label)
        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "title")
        self.title_label.setWordWrap(True)
        head.addWidget(self.title_label, 1)
        self.close_button = None
        if closable:
            import kit as ui_kit
            self.close_button = ui_kit.icon_button("x", "Close", self.reject)
            head.addWidget(self.close_button, 0, Qt.AlignTop)
        column.addWidget(self.header)
        if icon:
            self.set_icon(icon)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(24, 6, 24, 8)
        self.body_layout.setSpacing(10)
        column.addWidget(self.body, 1)

        self.footer = QWidget()
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(24, 12, 24, 20)
        self.footer_layout.setSpacing(8)
        self.footer_layout.addStretch(1)
        column.addWidget(self.footer)

        self._opacity_anim: Optional[QVariantAnimation] = None
        self._closing = False
        self._shown_once = False

    # -- content ------------------------------------------------------------------

    def set_title(self, text: str) -> None:
        self.setWindowTitle(text)
        self.title_label.setText(text)

    def set_icon(self, icon_name: str) -> None:
        import kit as icons
        self._icon_label.setPixmap(icons.pixmap(icon_name, pal()["accent"], 24, 2))
        self._icon_label.setVisible(True)

    def set_message(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setProperty("role", "muted")
        self.body_layout.addWidget(label)
        return label

    def add_button(self, text: str, variant: str = "text", *, role: Optional[str] = None,
                   default: bool = False, on_click: Optional[Callable[[], None]] = None) -> QPushButton:
        """role: 'accept' / 'reject' wire the button to accept() / reject()."""
        button = QPushButton(text)
        button.setProperty("variant", variant)
        if role == "accept":
            button.clicked.connect(self.accept)
        elif role == "reject":
            button.clicked.connect(self.reject)
        if on_click is not None:
            button.clicked.connect(lambda _checked=False: on_click())
        if default:
            button.setDefault(True)
            button.setAutoDefault(True)
        self.footer_layout.addWidget(button)
        return button

    @staticmethod
    def confirm(parent: Optional[QWidget], title: str, message: str, accept_text: str = "OK",
                reject_text: str = "Cancel", destructive: bool = False) -> bool:
        dialog = ExpressiveDialog(parent, title, width=420)
        dialog.set_message(message)
        dialog.add_button(reject_text, "text", role="reject")
        dialog.add_button(accept_text, "danger" if destructive else "accent", role="accept", default=True)
        return dialog.exec() == QDialog.Accepted

    # -- show / hide with a short fade ---------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._shown_once:
            return
        self._shown_once = True
        parent = self.parentWidget()
        if parent is not None:
            centre = parent.window().frameGeometry().center()
            self.move(centre.x() - self.width() // 2, centre.y() - self.height() // 2)
        if motion.reduced():
            return
        self.setWindowOpacity(0.0)
        base = self.pos()
        self.move(base.x(), base.y() + 12)

        def step(value: float) -> None:
            self.setWindowOpacity(value)
            self.move(base.x(), int(base.y() + 12 * (1.0 - value)))

        self._opacity_anim = _animate(self, 0.0, 1.0, "emphasized", step)

    def done(self, result: int) -> None:  # noqa: N802
        if self._closing or not self.isVisible() or motion.reduced():
            super().done(result)
            return
        self._closing = True
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
        start = self.windowOpacity()
        self._opacity_anim = _animate(
            self, start, 0.0, "fast", self.setWindowOpacity,
            lambda: (QDialog.done(self, result), setattr(self, "_closing", False)),
        )


# ---------------------------------------------------------------------------
# Bottom sheet
# ---------------------------------------------------------------------------

class _SheetPanel(QFrame):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("expSheetPanel")

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = pal()
        rect = QRectF(self.rect())
        r = float(RADIUS_XL)
        path = QPainterPath()
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + r)
        path.quadTo(rect.left(), rect.top(), rect.left() + r, rect.top())
        path.lineTo(rect.right() - r, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + r)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        import glass
        glass.paint_glass_path(painter, path, rect, palette, floor=0.9)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color(palette.get("outline", palette["muted"]), 0.45))
        painter.drawRoundedRect(QRectF(rect.center().x() - 16, rect.top() + 9, 32, 4), 2, 2)
        painter.end()


class BottomSheet(QWidget):
    """A panel that slides up from the bottom of `host` over a dimmed scrim.

        sheet = BottomSheet(self, "Advanced options")
        sheet.body_layout.addWidget(...)
        sheet.open()

    Esc or a click on the scrim closes it. `closed` is emitted when it is gone.
    """

    closed = Signal()

    def __init__(self, host: QWidget, title: str = "", *, max_width: int = 680,
                 height_ratio: float = 0.62, dismissable: bool = True):
        super().__init__(host)
        self._host = host
        self._max_width = max_width
        self._height_ratio = height_ratio
        self._dismissable = dismissable
        self._progress = 0.0
        self._anim: Optional[QVariantAnimation] = None
        self.hide()
        self.setFocusPolicy(Qt.StrongFocus)

        self.panel = _SheetPanel(self)
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(24, 26, 24, 20)
        column.setSpacing(10)
        self.title_label = QLabel(title)
        self.title_label.setProperty("role", "title")
        self.title_label.setVisible(bool(title))
        column.addWidget(self.title_label)
        self.body_layout = QVBoxLayout()
        self.body_layout.setSpacing(10)
        column.addLayout(self.body_layout)
        column.addStretch(1)
        host.installEventFilter(self)

    @property
    def is_open(self) -> bool:
        return self.isVisible() and self._progress > 0.0

    # -- geometry -------------------------------------------------------------------

    def _layout_panel(self) -> None:
        host = self._host.rect()
        self.setGeometry(host)
        width = min(self._max_width, host.width() - 24)
        wanted = max(self.panel.sizeHint().height(), int(host.height() * self._height_ratio))
        height = min(wanted, host.height() - 24)
        left = (host.width() - width) // 2
        top = host.height() - int(height * self._progress)
        self.panel.setGeometry(left, top, width, height)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._host and event.type() == QEvent.Resize and self.isVisible():
            self._layout_panel()
        return False

    # -- open / close ---------------------------------------------------------------

    def _set_progress(self, value: float) -> None:
        self._progress = value
        self._layout_panel()
        self.update()

    def open(self) -> None:
        if self.is_open and self._anim is None:
            return
        if self._anim is not None:
            self._anim.stop()
        self.setGeometry(self._host.rect())
        self.raise_()
        self.show()
        self.setFocus()
        self._anim = _animate(self, self._progress, 1.0, "emphasized", self._set_progress,
                              lambda: setattr(self, "_anim", None))

    def close_sheet(self) -> None:
        if not self.isVisible():
            return
        if self._anim is not None:
            self._anim.stop()

        def finished() -> None:
            self._anim = None
            self.hide()
            self.closed.emit()

        self._anim = _animate(self, self._progress, 0.0, "standard", self._set_progress, finished)

    # -- input + painting -----------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape and self._dismissable:
            self.close_sheet()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._dismissable and not self.panel.geometry().contains(event.position().toPoint()):
            self.close_sheet()
            return
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), color(pal().get("scrim", "#000000"), 0.32 * self._progress))
        painter.end()


# ---------------------------------------------------------------------------
# Menus
# ---------------------------------------------------------------------------

class _MenuStyler(QObject):
    """Makes every QMenu frameless + translucent before its first show, so the
    stylesheet's border-radius actually rounds the corners."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Polish and isinstance(obj, QMenu):
            from PySide6.QtCore import QCoreApplication
            if QCoreApplication.closingDown():
                return False
            if not obj.property("_expStyled") and not obj.isVisible():
                obj.setProperty("_expStyled", True)
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
                obj.setAttribute(Qt.WA_TranslucentBackground, True)
        return False


_menu_styler: Optional[_MenuStyler] = None


def install_menu_style(app: QApplication) -> None:
    """Round the corners of every menu (menu bar, context menus, combo popups
    that use QMenu). Safe to call more than once."""
    global _menu_styler
    if _menu_styler is None:
        _menu_styler = _MenuStyler(app)
        app.installEventFilter(_menu_styler)

# ============================================================================
# status_widgets - Status widgets for the Queue, History and Statistics pages (Part 7).
# ============================================================================

_TONES = {
    "downloading": "active", "verifying": "active", "active": "active",
    "done": "success", "completed": "success", "success": "success",
    "failed": "error", "error": "error",
    "paused": "warning", "canceled": "warning", "cancelled": "warning",
}


def tone_for_status(status: str) -> str:
    """Map a queue/history status ('Downloading', 'done', 'Failed'...) to a tone."""
    return _TONES.get(str(status or "").strip().lower(), "neutral")


def tone_colors(tone: str) -> Tuple[QColor, QColor]:
    """(background, text) colours for a tone in the current theme."""
    p = pal()
    if tone == "active":
        return QColor(p["container"]), QColor(p["on_container"])
    if tone == "success":
        return color(p["success"], 0.18), QColor(p["success"])
    if tone == "error":
        return QColor(p["error_container"]), QColor(p["on_error_container"])
    if tone == "warning":
        return color(p["warning"], 0.20), QColor(p["warning"])
    return QColor(p["secondary_container"]), QColor(p["on_secondary_container"])


class StatusChip(QLabel):
    """A QLabel (so text()/setText() keep working) painted as a rounded pill."""

    def __init__(self, text: str = "", tone: str = "neutral", parent=None):
        super().__init__(text, parent)
        self._tone = tone
        self.setProperty("role", "chip")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setStyleSheet("QLabel { background: transparent; border: none; padding: 0; }")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setAlignment(Qt.AlignCenter)

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        if tone != self._tone:
            self._tone = tone
            self.update()

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.DemiBold)
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
        return font

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self._font())
        return QSize(metrics.horizontalAdvance(self.text()) + 24, metrics.height() + 10)

    minimumSizeHint = sizeHint  # noqa: N815

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self.text():
            return
        background, foreground = tone_colors(self._tone)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        painter.fillPath(path, background)
        painter.setFont(self._font())
        painter.setPen(foreground)
        text = painter.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(rect.width() - 16))
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.end()


class CardProgress(WavyProgress):
    """WavyProgress that also answers the QProgressBar calls the cards make."""

    def __init__(self, parent=None):
        super().__init__(0.0, False, parent)
        self.setMinimumHeight(12)
        self.setFixedHeight(14)

    _waving = True

    def set_waving(self, flag: bool) -> None:
        """Wave only while data is flowing; paused / finished bars sit flat."""
        self._waving = bool(flag)
        self.setValue(self.value())

    def setValue(self, value: float) -> None:  # noqa: N802
        super().setValue(value)
        if not self._waving:
            self._amp.to(0.0)
            self._sync_timer()

    def _animating(self) -> bool:
        return self._waving and super()._animating()

    def setRange(self, _low: int, _high: int) -> None:  # noqa: N802
        pass                       # always 0-100

    def setTextVisible(self, _flag: bool) -> None:  # noqa: N802
        pass

    def minimum(self) -> int:
        return 0

    def maximum(self) -> int:
        return 100


# ---------------------------------------------------------------------------
# Count-up numbers
# ---------------------------------------------------------------------------

_NUMBER = re.compile(r"^(?P<prefix>[^\d\-]*)(?P<num>-?\d[\d,]*(?:\.\d+)?)(?P<suffix>.*)$", re.S)


def _clamp_pct(value) -> float:
    """0-100, with junk, NaN and infinity read as 0 (a NaN used to draw as a full bar)."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if number != number or number in (float("inf"), float("-inf")):
        return 0.0
    return max(0.0, min(100.0, number))


def parse_number(text: str) -> Optional[Tuple[str, float, int, str]]:
    """'3.4 GB' -> ('', 3.4, 1, ' GB'); '1,204' -> ('', 1204.0, 0, '') (comma kept
    via the grouped flag in format_number); '-' -> None."""
    match = _NUMBER.match(text or "")
    if not match:
        return None
    raw = match.group("num")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    number = float(raw.replace(",", ""))
    if number != number or number in (float("inf"), float("-inf")):
        return None     # a huge digit string overflows to infinity; show it as plain text
    return match.group("prefix"), number, decimals, match.group("suffix")


def format_number(value: float, decimals: int, grouped: bool) -> str:
    return f"{value:,.{decimals}f}" if grouped else f"{value:.{decimals}f}"


class CountUpLabel(QLabel):
    """setText() still shows text at once when there is nothing to animate;
    use animate_to(text) to count from the last number to the new one."""

    DURATION = "emphasized"

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._tick)
        self._anim.finished.connect(self._finish)
        self._target = text
        self._parts: Optional[Tuple[str, float, int, str]] = None
        self._grouped = False
        self._shown = parse_number(text)

    def animate_to(self, text: str) -> None:
        self._anim.stop()
        self._target = text
        new = parse_number(text)
        old = self._shown
        ms = motion.duration(self.DURATION)
        if (new is None or old is None or ms <= 0 or not self.isVisible()
                or new[0] != old[0] or new[3] != old[3] or abs(new[1] - old[1]) < 1e-9):
            self._set_final(text)
            return
        self._parts = new
        self._grouped = "," in text
        self._anim.setStartValue(float(old[1]))
        self._anim.setEndValue(float(new[1]))
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(motion.easing(self.DURATION))
        self._anim.start()

    def _tick(self, value) -> None:
        prefix, _num, decimals, suffix = self._parts
        shown = float(value)
        if decimals == 0:
            shown = round(shown)
        self.setText(prefix + format_number(shown, decimals, self._grouped) + suffix)

    def _finish(self) -> None:
        self._set_final(self._target)

    def _set_final(self, text: str) -> None:
        self.setText(text)
        self._shown = parse_number(text)

    def finish_now(self) -> None:
        """Jump to the final text (used when the window closes or in tests)."""
        self._anim.stop()
        self._set_final(self._target)

# ============================================================================
# card_nav - Arrow-key navigation between sibling cards in a vertical list.
# ============================================================================

def focus_sibling_card(card, key) -> bool:
    """Move keyboard focus from ``card`` to the previous/next/first/last
    visible sibling of the same class. Returns True when ``key`` was a
    navigation key (even at either end of the list), so the caller can
    accept the event."""
    if key not in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
        return False
    parent = card.parentWidget()
    if parent is None:
        return True
    siblings = sorted(
        (w for w in parent.findChildren(type(card), options=Qt.FindDirectChildrenOnly)
         if w.isVisible()),
        key=lambda w: (w.y(), w.x()),
    )
    if card not in siblings:
        return True
    index = siblings.index(card)
    if key == Qt.Key_Up:
        index -= 1
    elif key == Qt.Key_Down:
        index += 1
    elif key == Qt.Key_Home:
        index = 0
    else:
        index = len(siblings) - 1
    if 0 <= index < len(siblings) and siblings[index] is not card:
        siblings[index].setFocus(Qt.TabFocusReason)
    return True

# ============================================================================
# sidebar_nav - Sidebar navigation.
# ============================================================================

class NavItemDelegate(QStyledItemDelegate):
    """Painter for the Queue nav row's live badge.

    Why a delegate rather than a QLabel overlay or setItemWidget:
      - An overlay needs manual positioning that drifts when QSS padding
        changes or a future phase adds a scroll area.
      - setItemWidget puts a child widget on top of the row, which stops
        QListWidget::item:selected from painting (the container fill
        disappears behind the child widget).
      - A QStyledItemDelegate is the standard Qt mechanism for exactly
        this: it participates in the widget's own repaint cycle, has the
        row rect handed to it, and needs no positioning state.
    """

    BADGE_MARGIN_RIGHT = 10
    BADGE_HEIGHT = 18
    BADGE_MIN_WIDTH = 22
    BADGE_TEXT_PADDING = 8
    BADGE_MAX_DISPLAY = 99

    def __init__(self, parent=None):
        super().__init__(parent)
        self._badges: Dict[int, int] = {}
        self._badge_bg = "#6750A4"
        self._badge_fg = "#FFFFFF"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_badge(self, row: int, count: int) -> None:
        """Show a badge on `row`. count <= 0 removes it."""
        if count and count > 0:
            self._badges[row] = int(count)
        else:
            self._badges.pop(row, None)

    def set_colors(self, background: str, foreground: str) -> None:
        """Called from the theme-change handler. QSS can't target an
        arbitrary per-item badge, so the palette is pushed here in
        Python where the delegate has row context."""
        self._badge_bg = background
        self._badge_fg = foreground

    def badge_count(self, row: int) -> int:
        """Read the current count for a row (0 when no badge)."""
        return self._badges.get(row, 0)

    # ------------------------------------------------------------------
    # QStyledItemDelegate
    # ------------------------------------------------------------------

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        self._paint_badge(painter, option, index)

    def _paint_badge(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        count = self._badges.get(index.row())
        if not count:
            return

        text = (
            f"{self.BADGE_MAX_DISPLAY}+"
            if count > self.BADGE_MAX_DISPLAY else str(count)
        )

        # Derived from the item's own font so a user with a scaled system
        # font gets a proportional badge, not one clipped inside a
        # hardcoded pill.
        font = QFont(option.font)
        font.setBold(True)
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))

        painter.save()
        painter.setFont(font)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(text)
        badge_width = max(self.BADGE_MIN_WIDTH, text_width + self.BADGE_TEXT_PADDING)
        badge_rect = QRect(
            option.rect.right() - badge_width - self.BADGE_MARGIN_RIGHT,
            option.rect.top() + (option.rect.height() - self.BADGE_HEIGHT) // 2,
            badge_width,
            self.BADGE_HEIGHT,
        )

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._badge_bg))
        radius = self.BADGE_HEIGHT // 2
        painter.drawRoundedRect(badge_rect, radius, radius)

        painter.setPen(QColor(self._badge_fg))
        painter.drawText(badge_rect, Qt.AlignCenter, text)

        painter.restore()


# ---------------------------------------------------------------------------
# Navigation rail
# ---------------------------------------------------------------------------

class NavRailDelegate(NavItemDelegate):
    """Paints a full nav row: hover layer, icon, label, badge.

    The selection pill is *not* drawn here: NavRailList draws one pill that
    slides between rows. On a plain QListWidget (no NavRailList) the delegate
    falls back to filling the selected row itself.
    """

    ROW_MIN_HEIGHT = 44
    PAD_LEFT = 16
    ICON_GAP = 12

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(self.ROW_MIN_HEIGHT, size.height()))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        palette = pal()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        view = option.widget
        rail = isinstance(view, NavRailList)

        row = QRectF(option.rect).adjusted(2, 1, -2, -1)
        radius = row.height() / 2.0

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        if selected and not rail:
            path = QPainterPath()
            path.addRoundedRect(row, radius, radius)
            painter.fillPath(path, QColor(palette["container"]))
        elif hover and not selected:
            path = QPainterPath()
            path.addRoundedRect(row, radius, radius)
            painter.fillPath(path, color(palette["fg"], 0.08))

        content = palette["on_container"] if selected else palette["muted"]

        icon = index.data(Qt.DecorationRole)
        left = row.left() + self.PAD_LEFT
        if icon is not None and not icon.isNull():
            size = view.iconSize() if view is not None else QSize(18, 18)
            dpr = view.devicePixelRatioF() if view is not None else 1.0
            mode = icon.Mode.Selected if selected else icon.Mode.Normal
            pixmap = icon.pixmap(size, dpr, mode)
            painter.drawPixmap(
                QRectF(left, row.top() + (row.height() - size.height()) / 2.0,
                       size.width(), size.height()),
                pixmap, QRectF(pixmap.rect()),
            )
            left += size.width() + self.ICON_GAP

        font = QFont(option.font)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(content))
        right = row.right() - self.BADGE_MARGIN_RIGHT
        if self._badges.get(index.row()):
            right -= self.BADGE_MIN_WIDTH + 6
        text_rect = QRectF(left, row.top(), max(0.0, right - left), row.height())
        text = painter.fontMetrics().elidedText(
            str(index.data(Qt.DisplayRole) or ""), Qt.ElideRight, int(text_rect.width()),
        )
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()

        self._paint_badge(painter, option, index)


class NavRailList(QListWidget):
    """QListWidget with a sliding selection pill.

    The pill's position is a float in "rows"; a spring tween moves it, and its
    height stretches a little mid-flight so it feels like it travels instead of
    teleporting. With reduced motion it jumps.
    """

    STRETCH = 0.16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._pill = Tween(self, 0.0, self.viewport().update, "spring")
        self._keyboard_focus = False
        self.currentRowChanged.connect(self._on_row_changed)

    @property
    def pill_position(self) -> float:
        return self._pill.value

    def _on_row_changed(self, row: int) -> None:
        if row < 0:
            return
        if not self.isVisible():
            self._pill.jump(row)
        else:
            self._pill.to(row)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._pill.jump(max(0, self.currentRow()))

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        # Show the focus ring for keyboard navigation only, not after a click.
        self._keyboard_focus = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason,
        )
        self.viewport().update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._keyboard_focus = False
        self.viewport().update()

    def _pill_rect(self):
        if self.count() == 0 or self.currentRow() < 0:
            return None
        first = self.visualRect(self.model().index(0, 0))
        if first.isNull() or first.height() <= 0:
            return None
        if self.count() > 1:
            step = self.visualRect(self.model().index(1, 0)).top() - first.top()
        else:
            step = first.height()
        position = self._pill.value
        fraction = position - math.floor(position)
        stretch = 1.0 + self.STRETCH * 4.0 * fraction * (1.0 - fraction)
        height = (first.height() - 2) * stretch
        centre = first.top() + first.height() / 2.0 + position * step
        return QRectF(first.left() + 2, centre - height / 2.0, first.width() - 4, height)

    @staticmethod
    def _paint_pill(painter: QPainter, path: QPainterPath, rect: QRectF, palette: dict) -> None:
        """Glass pill: tinted gradient, a light band on top and an accent hairline.
        Solid container colour when transparency is reduced."""
        import glass
        if glass.reduce_transparency():
            painter.fillPath(path, QColor(palette["container"]))
            return
        strength = glass.STRENGTHS[glass.strength()]
        top = QColor(palette["container"])
        bottom = QColor(palette["container"])
        top.setAlphaF(min(1.0, strength["tint_top"] + 0.30))
        bottom.setAlphaF(min(1.0, strength["tint_bottom"] + 0.25))
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, top)
        fill.setColorAt(1.0, bottom)
        painter.fillPath(path, fill)
        painter.save()
        painter.setClipPath(path)
        band = QLinearGradient(rect.topLeft(), rect.center())
        light = QColor("#FFFFFF")
        light.setAlphaF(strength["highlight"] * 1.4)
        clear = QColor(light)
        clear.setAlpha(0)
        band.setColorAt(0.0, light)
        band.setColorAt(1.0, clear)
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.55), band)
        painter.restore()
        edge = QColor(palette["accent"])
        edge.setAlphaF(0.55)
        painter.setPen(QPen(edge, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    def paintEvent(self, event) -> None:  # noqa: N802
        rect = self._pill_rect()
        if rect is not None:
            palette = pal()
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
            self._paint_pill(painter, path, rect, palette)
            if self._keyboard_focus and self.hasFocus():
                painter.setPen(QColor(palette["accent"]))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(
                    rect.adjusted(1, 1, -1, -1), rect.height() / 2.0, rect.height() / 2.0,
                )
            painter.end()
        super().paintEvent(event)

# ============================================================================
# url_drop_text_edit - A QPlainTextEdit that accepts dropped URLs - dragging a link from a
# ============================================================================

def _read_text_file_safely(path: str, max_bytes: int = 1024 * 1024) -> str:
    """L4: read at most `max_bytes` of a .txt file, silently truncating
    anything past the cap. A dropped 500 MB log file would otherwise
    be read fully and regex-scanned synchronously, freezing the UI."""
    try:
        with open(path, "rb") as f:
            data = f.read(max_bytes)
        return data.decode("utf-8-sig", errors="ignore")
    except OSError:
        return ""

def _extract_urls_from_mime(mime) -> List[str]:
    urls: List[str] = []
    if mime.hasUrls():
        for qurl in mime.urls():
            if qurl.isLocalFile() and Path(qurl.toLocalFile()).suffix.lower() == ".txt":
                text = _read_text_file_safely(qurl.toLocalFile())
                if not text:
                    continue
                urls.extend(extract_urls_from_text(text))
                for line in text.splitlines():
                    candidate = line.strip()
                    if validate_url(candidate)[0]:
                        urls.append(validate_url(candidate)[1])
                continue
            text = qurl.toString()
            if text:
                urls.append(text)
    if mime.hasText():
        extracted = extract_urls_from_text(mime.text())
        urls.extend(extracted)
        if not extracted:
            urls.extend(
                validate_url(line.strip())[1]
                for line in mime.text().splitlines()
                if validate_url(line.strip())[0]
            )

    # M19: normalize and validate each candidate, then keep the
    # *validated* form (which has trailing sentence punctuation
    # stripped and a scheme added) rather than the raw input. This
    # matches what main._extract_url_candidates already does for URLs
    # typed into the box, so a URL pasted via drag-and-drop ends up
    # in the same shape as one typed by hand.
    from urllib.parse import urlparse as _urlparse
    unique = []
    seen = set()
    for url in urls:
        ok, checked = validate_url(url)
        if not ok:
            continue
        # L4: drop non-http(s). validate_url accepts ftp:// (a valid URL
        # form), but the download tab and yt-dlp don't — passing it
        # through only creates a guaranteed-failing link check.
        if _urlparse(checked).scheme not in ("http", "https"):
            continue
        key = normalize_url(checked)
        if key and key not in seen:
            seen.add(key)
            unique.append(checked)
    return unique


class UrlDropTextEdit(QPlainTextEdit):
    urls_dropped = Signal(list)  # emitted with the list[str] of dropped lines, after insertion

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        urls = _extract_urls_from_mime(event.mimeData())
        if not urls:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        self.add_urls(urls)

    def add_urls(self, urls: List[str]) -> int:
        """Append ``urls`` not already present, one per line. Returns how
        many were added. Shared by this box's own drop handler and the
        main window's drop-anywhere handler."""
        existing = self.toPlainText()
        existing_lines = set(existing.splitlines())
        new_lines = [u for u in urls if u not in existing_lines]
        if new_lines:
            # L4: insert at the cursor so the user's selection, cursor
            # position, and undo history are preserved. setPlainText
            # wiped all three and left the caret at the end of the
            # rewritten document.
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if existing.strip() and not existing.endswith("\n"):
                cursor.insertText("\n")
            cursor.insertText("\n".join(new_lines))
            self.setTextCursor(cursor)
        return len(new_lines)
        self.urls_dropped.emit(urls)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Icon tools for this app.")
    parser.add_argument("--regenerate", action="store_true", help="rebuild the SYMBOLS data block")
    parser.add_argument("--source", help="the svg-400 folder from @material-symbols/svg-400")
    parser.add_argument("--style", default="outlined", choices=("outlined", "rounded", "sharp"))
    parser.add_argument("--extra", default="", help="comma-separated extra Material icon names")
    args = parser.parse_args()
    if not args.regenerate or not args.source:
        parser.error("use: python icons.py --regenerate --source <svg-400 folder>")
    sys.exit(regenerate(args.source, args.style, args.extra.split(",")))

class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps to a new row when the width runs out.

    Used where a fixed row used to force a horizontal scrollbar or clip button
    labels (tool cards, the torrent toolbar)."""

    def __init__(self, parent=None, h_spacing: int = 8, v_spacing: int = 8) -> None:
        super().__init__(parent)
        self._items: list = []
        self._h = h_spacing
        self._v = v_spacing

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _layout(self, rect: QRect, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, row_height = area.x(), area.y(), 0
        for item in self._items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            if item.hasHeightForWidth():          # word-wrapped text needs more height at this width
                hint.setHeight(max(hint.height(), item.heightForWidth(hint.width())))
            if x + hint.width() > area.right() + 1 and row_height > 0:
                x = area.x()
                y += row_height + self._v
                row_height = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            row_height = max(row_height, hint.height())
        return y + row_height - rect.y() + m.bottom()
