"""The window's paste box sends plain-file links to the direct engine and media links to yt-dlp."""
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

import _qt_test_setup
_qt_test_setup.install_quiet_qt_handler()
from _quiet_server import QuietThreadingHTTPServer
from PySide6.QtWidgets import QApplication, QMessageBox

import kit as theme

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))


class _Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "1234")
        self.end_headers()

    def log_message(self, *args):
        pass


class WindowLinkRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main
        cls.patchers = [
            patch("lists.save_history", return_value=True),
            patch("main.load_settings", return_value={}),
            patch("main.save_settings", return_value=True),
            patch("main.backup_config", return_value=None),
            patch("core.queue_manager.save_queue_state", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()
        cls.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()

    def _wait_for_check(self, url):
        deadline = time.time() + 15
        while time.time() < deadline:
            app.processEvents()
            tab = self.win.video_tabs.get(url)
            if tab is not None and tab.check_result:
                return tab.check_result
            time.sleep(0.02)
        self.fail("link check never finished")

    def test_file_link_is_checked_without_yt_dlp_and_queued_as_a_direct_job(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/archive.zip"
        self.win.url_text.setPlainText(url)
        self.win._scan_urls()
        result = self._wait_for_check(url)
        self.assertTrue(result["valid"] and result["direct"])
        self.assertEqual(result["size_bytes"], 1234)
        self.assertEqual(result["info"]["title"], "archive.zip")
        queued = []
        with patch("core.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)):
            self.win._add_all_to_queue()
        self.assertEqual(len(queued), 1)
        job = queued[0]
        self.assertEqual(job.options["_job_kind"], "direct")
        self.assertEqual(job.url, url)
        self.assertEqual(job.options["direct_folder"], str(folder))
        self.win.url_text.setPlainText("")
        self.win._scan_urls()

    def test_a_sha256_after_the_link_is_passed_to_the_direct_job(self):
        digest = "cd" * 32
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        self.win.folder_edit.setText(str(folder))
        url = self.base + "/with-hash.zip"
        self.win.url_text.setPlainText(f"{url} sha256:{digest.upper()}")
        self.win._scan_urls()
        self._wait_for_check(url)
        queued = []
        with patch("core.queue_manager.DownloadJob.enqueue_with", lambda job, manager, **kw: queued.append(job)):
            self.win._add_all_to_queue()
        self.assertEqual(queued[0].options["direct_sha256"], digest)
        self.win.url_text.setPlainText("")
        self.win._scan_urls()


class ChecksumTextTests(unittest.TestCase):
    def test_only_unambiguous_lines_get_a_hash(self):
        from core.utils import checksums_from_text
        h = "ab" * 32
        text = (f"https://a.test/x.iso sha256:{h.upper()}\n"
                f"https://a.test/two {h} {h}\n"
                f"https://a.test/1 https://a.test/2 {h}\n"
                "https://a.test/plain\n"
                f"https://a.test/short {h[:63]}")
        self.assertEqual(checksums_from_text(text), {"https://a.test/x.iso": h})


class ClassifyTests(unittest.TestCase):
    def test_media_pages_and_files(self):
        from core.utils import DIRECT, MEDIA, classify_url
        self.assertEqual(classify_url("https://example.com/a.zip", is_media_site=lambda u: False), DIRECT)
        self.assertEqual(classify_url("https://example.com/watch?v=1"), MEDIA)


if __name__ == "__main__":
    unittest.main()
