"""The real entry point (`python src/ui/main.py`) starts and shows the main window."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DRIVER = r'''
import runpy, sys
from pathlib import Path
src = Path(sys.argv[1]) / "src"
sys.path.insert(0, str(src))
from core.base import save_settings, validate_settings           # an existing config skips the first-run wizard
save_settings(validate_settings({}))
from PySide6.QtWidgets import QApplication
seen = {}
def fake_exec(self):
    from PySide6.QtWidgets import QApplication as A
    seen["windows"] = [type(w).__name__ for w in A.topLevelWidgets() if w.isVisible()]
    return 0
QApplication.exec = fake_exec
sys.argv = [str(src / "ui" / "main.py")]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
print("VISIBLE:" + ",".join(seen.get("windows", [])))
'''


class LaunchTests(unittest.TestCase):
    def test_main_window_appears(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, XDG_CONFIG_HOME=str(Path(home) / "cfg"),
                       APPDATA=home, LOCALAPPDATA=home, QT_QPA_PLATFORM="offscreen")
            out = subprocess.run([sys.executable, "-c", DRIVER, str(ROOT)], capture_output=True, text=True,
                                 env=env, timeout=120, cwd=home)
        self.assertIn("VISIBLE:", out.stdout, out.stderr[-2000:])
        self.assertIn("DownloaderWindow", out.stdout.split("VISIBLE:")[-1], out.stderr[-2000:])
        self.assertNotIn("Traceback", out.stderr)


class NoHiddenHeadlessModeTests(unittest.TestCase):
    """Importing the app must never switch Qt to the invisible 'offscreen' platform: the window would never appear."""

    def test_importing_every_ui_module_leaves_the_platform_alone(self):
        code = (
            "import os, sys\n"
            f"sys.path[:0] = [{str(ROOT / 'src')!r}, {str(ROOT / 'src' / 'ui')!r}]\n"
            "import main, tools, panels, lists, dialogs, main_parts, kit\n"
            "print('PLATFORM=' + repr(os.environ.get('QT_QPA_PLATFORM')))\n"
        )
        env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
        with tempfile.TemporaryDirectory() as home:
            env.update(HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home)
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                                 timeout=120, cwd=home)
        self.assertIn("PLATFORM=None", out.stdout, out.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
