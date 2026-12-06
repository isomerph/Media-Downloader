"""Compatibility hub for the tools-page and app-wide Qt helpers.

The code lives in stats_dashboard, appearance, ui_gallery, qt_bridge and the three *_dialog modules; every
name is re-exported here so `from tools import X` keeps working.
"""

import sys


from ui.pages.stats_dashboard import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _section_title,
    _muted,
    _ranges,
    KpiCard,
    StatisticsDashboard,
    _MONTH_LABELS,
    _fmt_axis_bytes,
    _nice_axis,
    _fmt_tick_label,
    _short_day_label,
    _short_week_label,
    _short_month_label,
    _draw_chart_legend,
    _ChartBase,
    LineChart,
    BarChart,
    StackedBarChart,
    HorizontalBarList,
)

from ui.toolkit.appearance import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    SOURCES,
    GLASS_STRENGTHS,
    MATERIALS,
    DEFAULTS,
    SETTING_KEYS,
    _BASE_THEMES,
    _tr,
    DWMWA_USE_IMMERSIVE_DARK_MODE_OLD,
    DWMWA_USE_IMMERSIVE_DARK_MODE,
    DWMWA_WINDOW_CORNER_PREFERENCE,
    DWMWA_BORDER_COLOR,
    DWMWA_CAPTION_COLOR,
    DWMWA_TEXT_COLOR,
    DWMWA_SYSTEMBACKDROP_TYPE,
    DWMWA_MICA_EFFECT,
    _BACKDROP,
    colorref,
    windows_build,
    _dwm_set,
    _extend_frame,
    WindowEffects,
    mica_overlay,
    _EntranceFilter,
    _ThemeVeil,
    AppearanceManager,
    AppearanceDialog,
)

from ui.toolkit.ui_gallery import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _section,
    _checked,
    Gallery,
    apply,
    gallery_main,
)

from ui.system.qt_bridge import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    QtScheduler,
    QueueManagerAdapter,
    _scheduler,
    init_scheduler,
    run_in_background,
    GuiInvoker,
    WindowBackend,
    ApiController,
    install_qt_translator,
    FAKE_CHECK_RESULT,
    _parse_size,
    screenshot_main,
)

from ui.dialogs.video_processing_dialog import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _DialogSignals,
    VideoProcessingDialog,
)

from ui.dialogs.audio_processing_dialog import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    AudioProcessingDialog,
)

from ui.dialogs.media_tools_dialog import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _MediaFileDialog,
    MediaInspectorDialog,
    FFprobeDialog,
    DuplicateFilesDialog,
    MetadataEditorDialog,
)


if __name__ == "__main__":
    # Developer scripts: `python tools.py gallery` or `python tools.py screenshot [...]`.
    _commands = {"gallery": gallery_main, "screenshot": screenshot_main}
    if len(sys.argv) < 2 or sys.argv[1] not in _commands:
        sys.exit("usage: python tools.py {gallery|screenshot} [args]")
    sys.exit(_commands[sys.argv[1]]([sys.argv[0]] + sys.argv[2:]))

