"""Window mixins that became controllers: every forwarding method reaches the controller method of the same name."""

import inspect
import os
import sys
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from ui.window.controllers.checks import ChecksController
from ui.window.controllers.exports import ExportsController
from ui.window.controllers.services import ServicesController
from ui.window.controllers.update import UpdateController
from ui.window.main_checks import ChecksMixin
from ui.window.main_exports import ExportsMixin
from ui.window.main_services import ServicesMixin
from ui.window.main_update import UpdateCheckMixin

PAIRS = [
    (UpdateCheckMixin, UpdateController, "_update"),
    (ExportsMixin, ExportsController, "_exports"),
    (ChecksMixin, ChecksController, "_checks"),
    (ServicesMixin, ServicesController, "_services"),
]


class ControllerForwardingTests(unittest.TestCase):
    def test_every_forwarding_method_reaches_its_controller(self):
        for mixin, controller, attr in PAIRS:
            names = [n for n, f in vars(mixin).items() if inspect.isfunction(f)]
            self.assertTrue(names, mixin.__name__)
            for name in names:
                with self.subTest(mixin=mixin.__name__, method=name):
                    self.assertTrue(hasattr(controller, name), f"{controller.__name__} lacks {name}")
                    target = MagicMock()

                    class Host(mixin):
                        pass

                    host = Host.__new__(Host)
                    host.__dict__[f"_{attr}_ctrl"] = target
                    params = [p for p in inspect.signature(vars(mixin)[name]).parameters.values()][1:]
                    args = [
                        object()
                        for p in params
                        if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
                    ]
                    getattr(host, name)(*args)
                    getattr(target, name).assert_called_once()

    def test_controller_is_created_once_per_window(self):
        class Host(UpdateCheckMixin):
            pass

        host = Host.__new__(Host)
        self.assertIsInstance(host._update, UpdateController)
        self.assertIs(host._update, host._update)


if __name__ == "__main__":
    unittest.main()
