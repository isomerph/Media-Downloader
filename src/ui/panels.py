"""Panels: options_panel, playlist_page, video_tab, link_info_dialog, simple_panel, command_palette.

Merged from separate modules; each section keeps its original name in the banner."""



# --- facade: everything that moved out of this file is re-exported here ---
from command_palette import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    ROLE_COMMAND,
    _CommandDelegate,
    CommandPalette,
    run_palette,
    RawOptionsDialog,
)
from simple_panel import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _tr,
    make_level_switch,
    SimpleFormatPicker,
)
from link_info_dialog import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _hertz,
    _kbps,
    LinkInfoDialog,
)
from video_tab import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    VideoTabWidget,
)
from playlist_page import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    ROLE_ENTRY,
    ROLE_INDEX,
    ROLE_HAYSTACK,
    ROLE_THUMB,
    _tr_dialogs,
    _run_background,
    _check_link,
    ThumbnailCache,
    EntryModel,
    SearchProxy,
    EntryDelegate,
    EntryView,
    PlaylistPicker,
)
from options_panel import (      # noqa: E402,F401 (moved out of this file; still importable from here)
    _muted,
    OptionsPanel,
)
