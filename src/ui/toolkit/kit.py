"""The UI kit facade: theme, fonts, icons, motion, accessibility and the component kit.

The code lives in the modules next to this file (theme, fonts, icons, motion, accessibility, ui_kit, kit_base,
kit_widgets, surfaces, status_widgets, card_nav, sidebar_nav, kit_input). This file re-exports every public name
so ``from ui.toolkit import kit`` and ``kit.Something`` keep working. New code can import the module it needs."""

# ruff: noqa: F401
from ui.toolkit import fonts, icons, motion, ui_kit
from ui.toolkit.accessibility import (
    _gnome_animations_disabled,
    _linux_high_contrast,
    _linux_reduced_motion,
    _macos_reduced_motion,
    _relative_luminance,
    _windows_high_contrast,
    _windows_reduced_motion,
    contrast_ratio,
    high_contrast_enabled,
    meets_wcag_aa,
    reduced_motion_enabled,
)
from ui.toolkit.card_nav import (
    focus_sibling_card,
)
from ui.toolkit.fonts import (
    _MONO_FALLBACK,
    _SYSTEM_FALLBACK,
    FONTS_DIR,
    _loaded,
    _loaded_families,
    ensure_loaded,
    has_family,
    load_bundled_fonts,
    mono_font_stack,
    ui_font_stack,
)
from ui.toolkit.icons import (
    _BEGIN,
    _END,
    ICON_NAMES,
    LEGACY_TO_MATERIAL,
    STYLE,
    SYMBOLS,
    VIEWBOX,
    has_symbol,
    icon,
    material_name,
    pixmap,
    regenerate,
    symbol_markup,
)
from ui.toolkit.kit_base import (
    _CONTENT_ROLE,
    STATE,
    ButtonEffects,
    StateLayerOverlay,
    _app_closing,
    _HoverLift,
    color,
    hover_lift,
    pal,
    rounded,
    theme_signal,
)
from ui.toolkit.kit_input import (
    FlowLayout,
    NavItemDelegate,
    UrlDropTextEdit,
    _extract_urls_from_mime,
    _read_text_file_safely,
)
from ui.toolkit.kit_widgets import (
    ChipGroup,
    ElevatedCard,
    FilterChip,
    Segmented,
    Skeleton,
    Switch,
    TextField,
    WavyProgress,
    _focus_ring,
    _icon_pixmap,
    _keyboard_focus,
)
from ui.toolkit.motion import (
    _CACHE_SECONDS,
    Tween,
    _cached_at,
    _cached_reduced,
    duration,
    easing,
    reduced,
    reset_cache,
)
from ui.toolkit.sidebar_nav import (
    NavRailDelegate,
    NavRailList,
)
from ui.toolkit.status_widgets import (
    _NUMBER,
    _TONES,
    CardProgress,
    CountUpLabel,
    StatusChip,
    format_number,
    parse_number,
    tone_colors,
    tone_for_status,
)
from ui.toolkit.surfaces import (
    RADIUS_XL,
    BottomSheet,
    ExpressiveDialog,
    FadeStack,
    _animate,
    _Header,
    _menu_styler,
    _MenuStyler,
    _SheetPanel,
    _Surface,
    _Veil,
    install_menu_style,
)
from ui.toolkit.theme import (
    _ASSET_ROOT,
    COMPACT_PADDING_SCALE,
    _font_family,
    _mix,
    _svg,
    _write_assets,
    apply_density,
    build_stylesheet,
    level_colors,
    status_colors,
)
from ui.toolkit.ui_kit import (
    _KIND_ICON_NAMES,
    _LEVEL_ICON,
    _VARIANT_ICON_ROLE,
    Banner,
    Card,
    Chip,
    EmptyState,
    IconPushButton,
    Toast,
    ToastManager,
    _AccessibilityNamer,
    _accessible_label_for,
    _cell_or_view_name,
    _form_layout_label,
    _Message,
    _state,
    _state_object,
    _theme_name,
    _ThemeState,
    audit_accessibility,
    current_theme,
    file_kind_pixmap,
    help_button,
    icon_button,
    install_accessibility_namer,
    page_header,
    palette,
    repolish,
    set_property,
    set_theme,
    theme_changed,
    themed_icon,
)
