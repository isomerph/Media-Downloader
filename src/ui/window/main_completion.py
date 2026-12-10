"""One slice of DownloaderWindowParts's methods; DownloaderWindowParts inherits them all.

The code is in ui.window.controllers.completion; this mixin forwards to it."""

from ui.window.controllers.completion import CompletionController


class CompletionMixin:
    @property
    def _completion(self):
        ctrl = self.__dict__.get("__completion_ctrl")
        if ctrl is None:
            ctrl = self.__dict__["__completion_ctrl"] = CompletionController(self)
        return ctrl

    def _on_queue_complete(self):
        return self._completion._on_queue_complete()

    def _refresh_completion_banner(self):
        return self._completion._refresh_completion_banner()

    def _completion_still_valid(self, action):
        return self._completion._completion_still_valid(action)

    def _tick_completion_action(self):
        return self._completion._tick_completion_action()

    def _cancel_completion_action(self):
        return self._completion._cancel_completion_action()

    def _execute_completion_action(self):
        return self._completion._execute_completion_action()

    def _check_thumbnail_embed_compatibility(self):
        return self._completion._check_thumbnail_embed_compatibility()

    def _detect_thumbnail_incompatibility(self):
        return self._completion._detect_thumbnail_incompatibility()

    def _apply_thumbnail_embed_container_choice(self):
        return self._completion._apply_thumbnail_embed_container_choice()
