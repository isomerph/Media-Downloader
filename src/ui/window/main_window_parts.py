"""DownloaderWindowParts.

Split out of main_parts.py; everything here is still importable from main_parts."""

from ui.window.main_checks import ChecksMixin
from ui.window.main_completion import CompletionMixin
from ui.window.main_enqueue import EnqueueMixin
from ui.window.main_exports import ExportsMixin
from ui.window.main_fallbacks import FallbacksMixin
from ui.window.main_options import OptionsMixin
from ui.window.main_profiles import ProfilesMixin
from ui.window.main_services import ServicesMixin
from ui.window.main_tabs import TabsMixin
from ui.window.main_theme import ThemeMixin
from ui.window.main_update import (
    UpdateCheckMixin,
)


class DownloaderWindowParts(
    ServicesMixin,
    ExportsMixin,
    ThemeMixin,
    TabsMixin,
    ChecksMixin,
    ProfilesMixin,
    OptionsMixin,
    CompletionMixin,
    FallbacksMixin,
    EnqueueMixin,
    UpdateCheckMixin,
):
    """Methods of DownloaderWindow moved out of main.py (see module docstring).

    The methods live in the mixins above, one file per area; the order matters only for super() calls."""

    pass
