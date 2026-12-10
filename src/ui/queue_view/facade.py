"""One shared forwarder for the old module names used by the queue-view split files."""

import importlib


class FacadeProxy:
    """Looks attributes up on a module at call time, so split files can use the
    old names (e.g. ``library_dialogs.x``) without importing it at load time
    (which would be circular)."""

    def __init__(self, module_name: str = "ui.queue_view.lists"):
        self._module_name = module_name

    def __getattr__(self, name):
        if name.startswith("__") or name == "_module_name":
            raise AttributeError(name)
        return getattr(importlib.import_module(self._module_name), name)
