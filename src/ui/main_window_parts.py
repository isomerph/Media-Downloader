"""DownloaderWindowParts.

Split out of main_parts.py; everything here is still importable from main_parts."""

from main_update import (
    UpdateCheckMixin,
)

from main_services import ServicesMixin
from main_exports import ExportsMixin
from main_theme import ThemeMixin
from main_tabs import TabsMixin
from main_checks import ChecksMixin
from main_profiles import ProfilesMixin
from main_options import OptionsMixin
from main_completion import CompletionMixin
from main_fallbacks import FallbacksMixin
from main_enqueue import EnqueueMixin


class DownloaderWindowParts(ServicesMixin, ExportsMixin, ThemeMixin, TabsMixin, ChecksMixin, ProfilesMixin, OptionsMixin, CompletionMixin, FallbacksMixin, EnqueueMixin, UpdateCheckMixin):
    """Methods of DownloaderWindow moved out of main.py (see module docstring).

    The methods live in the mixins above, one file per area; the order matters only for super() calls."""

    pass
