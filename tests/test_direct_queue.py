"""Direct-file jobs through the real QueueManager, plus link routing (no network needed)."""
import sys
import tempfile
import time
import shutil
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core.utils import DIRECT, MEDIA, classify_url, direct_filename, file_extension
from core.services import DIRECT_KIND
from core.queue_manager import QueueManager
from core.base import SynchronousScheduler
from test_direct_download import DATA, SHA, Server


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class RouterTests(unittest.TestCase):
    never = staticmethod(lambda url: False)
    always = staticmethod(lambda url: True)

    def test_archives_and_installers_are_direct(self):
        for url in ("https://example.com/a/tool.zip", "https://example.com/Setup.EXE?x=1", "http://h/x.iso"):
            self.assertEqual(classify_url(url, self.never), DIRECT, url)

    def test_pages_and_media_stay_with_ytdlp(self):
        for url in ("https://example.com/watch?v=1", "https://example.com/", "https://example.com/clip.mp4"):
            self.assertEqual(classify_url(url, self.never), MEDIA, url)

    def test_a_site_with_its_own_extractor_wins(self):
        self.assertEqual(classify_url("https://example.com/a.zip", self.always), MEDIA)

    def test_only_http_and_ftp_are_direct(self):
        self.assertEqual(classify_url("file:///etc/a.zip", self.never), MEDIA)
        self.assertEqual(classify_url("ftp://example.com/a.zip", self.never), DIRECT)
        self.assertEqual(classify_url("ftp://example.com/dir/", self.never), MEDIA)

    def test_helpers(self):
        self.assertEqual(file_extension("https://h/p/My%20File.TAR.GZ"), ".gz")
        self.assertEqual(direct_filename("https://h/p/My%20File.zip"), "My File.zip")
        self.assertEqual(file_extension("https://h/p/"), "")


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)
        self.history = []
        self.manager.history_entry.connect(lambda *a: self.history.append(a))

    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.stop)
        return s

    def add(self, url, **extra):
        options = {"_job_kind": DIRECT_KIND, "direct_folder": str(self.tmp), "direct_connections": 4, **extra}
        return self.manager.enqueue(url, options, "file", str(self.tmp), website="test")

    def status(self, item_id):
        item = self.manager.get_item(item_id)
        return item["status"] if item else None

    def test_download_completes_and_records_result(self):
        s = self.serve()
        item_id = self.add(s.url, direct_sha256=SHA)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")),
                        self.status(item_id))
        item = self.manager.get_item(item_id)
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)
        self.assertEqual(item["file_size_bytes"], len(DATA))
        self.assertEqual(item["verification_status"], "passed")
        self.assertEqual(item["file_sha256"], SHA)
        self.assertTrue(self.history, "history entry was not emitted")

    def test_without_checksum_verification_is_marked_skipped(self):
        s = self.serve()
        item_id = self.add(s.url)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")))
        self.assertEqual(self.manager.get_item(item_id)["verification_status"], "skipped")

    def test_media_operations_never_touch_a_plain_file(self):
        """Audio/video rules, remux, conversion and media verification must leave a zip or iso alone."""
        from unittest.mock import patch
        from core import media
        rules = [
            {"name": "any", "kind": "any", "action": "convert_audio"},
            {"name": "audio", "kind": "audio", "action": "convert_audio"},
            {"name": "video", "kind": "video", "action": "remux"},
        ]
        self.manager.set_post_download_rules_provider(lambda: rules)
        s = self.serve()
        with patch.object(media, "_apply_one", side_effect=AssertionError("a media rule ran on a plain file")) as applied, \
                patch("core.queue_manager._verify_downloaded_media",
                      side_effect=AssertionError("media verification ran on a plain file")) as verified:
            item_id = self.add(s.url)
            self.assertTrue(wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished")),
                            self.status(item_id))
            time.sleep(0.3)
            applied.assert_not_called()
            verified.assert_not_called()
        item = self.manager.get_item(item_id)
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)

    def test_rule_kinds_never_match_archives_or_disc_images(self):
        from core.media import rule_matches
        for name in ("a.zip", "b.iso", "c.exe", "d.pdf"):
            for kind in ("any", "audio", "video"):
                self.assertFalse(rule_matches({"kind": kind}, name, actual_kind=None), (name, kind))

    def test_wrong_checksum_fails_the_item(self):
        s = self.serve()
        item_id = self.add(s.url, direct_sha256="0" * 64, ratelimit=0)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Failed"), self.status(item_id))
        self.assertIn("Checksum", self.manager.get_item(item_id)["error"] or "")
        self.assertEqual(list(self.tmp.glob("file*")), [])

    def test_cancel_stops_the_transfer(self):
        s = self.serve(slow=0.02)
        item_id = self.add(s.url)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Downloading"))
        self.manager.cancel_item(item_id)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Canceled", "Cancelled")), self.status(item_id))

    def test_pause_then_resume_finishes(self):
        s = self.serve(slow=0.01)
        item_id = self.add(s.url, direct_sha256=SHA)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Downloading"))
        self.manager.pause_item(item_id)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Paused"), self.status(item_id))
        self.manager.resume_item(item_id)
        self.assertTrue(wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished"), 40),
                        self.status(item_id))
        self.assertEqual(Path(self.manager.get_item(item_id)["file_path"]).read_bytes(), DATA)

    def test_server_error_fails_cleanly(self):
        import socket
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()                       # nothing listens here: connection refused
        item_id = self.add(f"http://127.0.0.1:{port}/file", direct_retries=1, direct_backoff=0.05)
        self.assertTrue(wait_for(lambda: self.status(item_id) == "Failed"), self.status(item_id))


if __name__ == "__main__":
    unittest.main()
