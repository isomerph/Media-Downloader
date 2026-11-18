"""The core runs with no Qt: job options match the window's, and a file downloads end to end."""
import _qt_test_setup
_qt_test_setup.install_quiet_qt_handler()   # quiet Qt messages; imports also put src/ and src/ui on sys.path
import json
import os
import subprocess
import sys
import tempfile
import shutil
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core.queue_manager import HeadlessCore, SettingsPanel, build_download_job
from test_direct_download import DATA, Server

SETTINGS = [
    {},
    {"media_type": "audio", "audio_format": "MP3", "mp3_quality": "192 kbps", "embed_metadata": True},
    {"preferred_quality": "720p", "container": "MP4", "download_subs": True, "sub_lang": "en, de", "sub_format": "SRT"},
    {"filename_format": "Custom", "custom_filename_template": "%(uploader)s - %(title)s", "proxy": "http://127.0.0.1:3128",
     "user_agent": "UA/1", "referer": "https://r.test", "custom_headers": "X-A: 1", "force_ip_mode": "ipv4"},
    {"sponsorblock": True, "sponsorblock_cats": "Sponsors only", "split_chapters": True, "clip_enabled": True,
     "clip_start": "0:10", "clip_end": "0:20", "download_archive_enabled": True, "download_archive_path": "/tmp/a.txt"},
    {"min_request_interval_ms": 500, "max_request_interval_ms": 900, "concurrent_fragment_downloads": 4, "max_size_mb": 50},
]


class ParityTests(unittest.TestCase):
    def test_options_match_the_window_panel(self):
        from PySide6.QtWidgets import QApplication
        from panels import OptionsPanel
        QApplication.instance() or QApplication([])
        for settings in SETTINGS:
            with self.subTest(settings=settings):
                gui = OptionsPanel()
                gui.apply_settings(settings)
                head = SettingsPanel(settings)
                a = build_download_job(gui, "/f", gui.current_outtmpl(), gui.retry_policy(), "https://x.test/v").options
                b = build_download_job(head, "/f", head.current_outtmpl(), head.retry_policy(), "https://x.test/v").options
                self.assertEqual(json.dumps(a, sort_keys=True, default=lambda o: type(o).__name__), json.dumps(b, sort_keys=True, default=lambda o: type(o).__name__))


class HeadlessRunTests(unittest.TestCase):
    def test_file_downloads_through_the_core_without_qt(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"])
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        self.assertEqual(done[0]["status"], "Completed", done[0])
        files = [f for f in tmp.iterdir() if f.is_file()]
        self.assertEqual(len(files), 1, files)
        self.assertEqual(files[0].read_bytes(), DATA)

    def _download_with_hash(self, expected):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        srv = Server()
        self.addCleanup(srv.stop)
        core = HeadlessCore({"folder": str(tmp)})
        self.addCleanup(core.shutdown)
        done = []
        core.manager.history_entry.connect(lambda e: done.append(e))
        core.add_urls([srv.url + ".bin"], sha256=expected)
        end = time.monotonic() + 30
        while not done and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(done)
        return done[0]

    def test_matching_sha256_completes_and_wrong_one_fails(self):
        import hashlib
        good = hashlib.sha256(DATA).hexdigest()
        self.assertEqual(self._download_with_hash(good)["status"], "Completed")
        self.assertEqual(self._download_with_hash("0" * 64)["status"], "Failed")

    def test_cli_rejects_a_bad_sha256(self):
        from core.integration import cli_main
        self.assertEqual(cli_main(["--url", "https://x.test/a.bin", "--sha256", "nothex", "--dry-run"]), 2)
        self.assertEqual(cli_main(["--url", "https://x.test/a.bin", "--url", "https://x.test/b.bin",
                                   "--sha256", "0" * 64, "--dry-run"]), 2)

    def test_importing_the_core_never_loads_qt(self):
        code = ("import sys; sys.path[:0]=[%r, %r]; import core.queue_manager, core.integration;"
                "print('PySide6' in sys.modules)") % (str(HERE.parent / "src"), str(HERE.parent / "src" / "ui"))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)


if __name__ == "__main__":
    unittest.main()
