"""Compatibility hub for the tools-page and app-wide Qt helpers.

The code lives in stats_dashboard, appearance, ui_gallery, qt_bridge and the three *_dialog modules; every
name is re-exported here so `from tools import X` keeps working.
"""

import sys

from ui.dialogs.audio_processing_dialog import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    AudioProcessingDialog,
)
from ui.dialogs.media_tools_dialog import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    DuplicateFilesDialog,
    FFprobeDialog,
    MediaInspectorDialog,
    MetadataEditorDialog,
    _MediaFileDialog,
)
from ui.dialogs.video_processing_dialog import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    VideoProcessingDialog,
    _DialogSignals,
)
from ui.pages.stats_dashboard import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    _MONTH_LABELS,
    BarChart,
    HorizontalBarList,
    KpiCard,
    LineChart,
    StackedBarChart,
    StatisticsDashboard,
    _ChartBase,
    _draw_chart_legend,
    _fmt_axis_bytes,
    _fmt_tick_label,
    _muted,
    _nice_axis,
    _ranges,
    _section_title,
    _short_day_label,
    _short_month_label,
    _short_week_label,
)
from ui.system.qt_bridge import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    FAKE_CHECK_RESULT,
    ApiController,
    GuiInvoker,
    QtScheduler,
    QueueManagerAdapter,
    WindowBackend,
    _parse_size,
    _scheduler,
    init_scheduler,
    install_qt_translator,
    run_in_background,
    screenshot_main,
)
from ui.toolkit.appearance import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    _BACKDROP,
    _BASE_THEMES,
    DEFAULTS,
    DWMWA_BORDER_COLOR,
    DWMWA_CAPTION_COLOR,
    DWMWA_MICA_EFFECT,
    DWMWA_SYSTEMBACKDROP_TYPE,
    DWMWA_TEXT_COLOR,
    DWMWA_USE_IMMERSIVE_DARK_MODE,
    DWMWA_USE_IMMERSIVE_DARK_MODE_OLD,
    DWMWA_WINDOW_CORNER_PREFERENCE,
    GLASS_STRENGTHS,
    MATERIALS,
    SETTING_KEYS,
    SOURCES,
    AppearanceDialog,
    AppearanceManager,
    WindowEffects,
    _dwm_set,
    _EntranceFilter,
    _extend_frame,
    _ThemeVeil,
    _tr,
    colorref,
    mica_overlay,
    windows_build,
)
from ui.toolkit.ui_gallery import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    Gallery,
    _checked,
    _section,
    apply,
    gallery_main,
)

if __name__ == "__main__":
    # Developer scripts: `python tools.py gallery` or `python tools.py screenshot [...]`.
    _commands = {"gallery": gallery_main, "screenshot": screenshot_main}
    if len(sys.argv) < 2 or sys.argv[1] not in _commands:
        sys.exit("usage: python tools.py {gallery|screenshot} [args]")
    sys.exit(_commands[sys.argv[1]]([sys.argv[0]] + sys.argv[2:]))

