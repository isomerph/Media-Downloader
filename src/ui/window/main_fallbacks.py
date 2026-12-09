"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.fallbacks; this mixin forwards to it."""

from ui.window.controllers.fallbacks import FallbacksController


class FallbacksMixin:
    @property
    def _fallbacks(self):
        ctrl = self.__dict__.get("__fallbacks_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__fallbacks_ctrl"] = FallbacksController(self)
        return ctrl

    def _check_format_fallbacks(self):
        return self._fallbacks._check_format_fallbacks()

    def _check_filter_fallbacks(self):
        return self._fallbacks._check_filter_fallbacks()
