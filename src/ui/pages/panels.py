"""Panels: options_panel, playlist_page, video_tab, link_info_dialog, simple_panel, command_palette.

Merged from separate modules; each section keeps its original name in the banner."""



# --- facade: everything that moved out of this file is re-exported here ---
from ui.dialogs.link_info_dialog import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    LinkInfoDialog,
    _hertz,
    _kbps,
)
from ui.pages.command_palette import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    ROLE_COMMAND,
    CommandPalette,
    RawOptionsDialog,
    _CommandDelegate,
    run_palette,
)
from ui.pages.options_panel import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    OptionsPanel,
    _muted,
)
from ui.pages.playlist_page import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    ROLE_ENTRY,
    ROLE_HAYSTACK,
    ROLE_INDEX,
    ROLE_THUMB,
    EntryDelegate,
    EntryModel,
    EntryView,
    PlaylistPicker,
    SearchProxy,
    ThumbnailCache,
    _check_link,
    _run_background,
    _tr_dialogs,
)
from ui.pages.simple_panel import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    SimpleFormatPicker,
    _tr,
    make_level_switch,
)
from ui.pages.video_tab import (  # noqa: E402,F401 (moved out of this file; still importable from here)
    VideoTabWidget,
)
