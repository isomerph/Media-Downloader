"""Site logins (HTTP Basic for plain files) and per-download edits (new address, limits), end to end on localhost."""
import os
import sys
import tempfile
import threading
import time
import shutil
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _quiet_server import QuietThreadingHTTPServer
from core import logins as L
from core.base import SynchronousScheduler
from core.queue_manager import QueueManager
from core.services import DIRECT_KIND

DATA = os.urandom(150_000)


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "logins.json"
        self.addCleanup(shutil.rmtree, self.path.parent, True)

    def test_round_trip_and_the_file_does_not_hold_the_password_in_clear(self):
        L.set_login("Example.COM", "bob", "p@ss:wd", self.path)
        self.assertEqual(L.load_logins(self.path), [{"host": "example.com", "username": "bob", "password": "p@ss:wd"}])
        self.assertNotIn("p@ss:wd", self.path.read_text())
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_matching_prefers_the_most_specific_login(self):
        L.set_login("*.cdn.example.com", "wild", "1", self.path)
        L.set_login("files.cdn.example.com", "exact", "2", self.path)
        L.set_login("example.com", "root", "3", self.path)
        self.assertEqual(L.login_for("https://a.cdn.example.com/x", self.path)[0], "wild")
        self.assertEqual(L.login_for("https://files.cdn.example.com/x", self.path)[0], "exact")
        self.assertEqual(L.login_for("https://example.com:8443/x", self.path)[0], "root")
        self.assertIsNone(L.login_for("https://cdn.example.com/x", self.path))      # *.x does not match x itself
        self.assertIsNone(L.login_for("https://evil-example.com/x", self.path))
        self.assertIsNone(L.login_for("https://example.com.evil.net/x", self.path))

    def test_set_replaces_and_remove_removes(self):
        L.set_login("h.test", "a", "1", self.path)
        L.set_login("h.test", "b", "2", self.path)
        self.assertEqual([l["username"] for l in L.load_logins(self.path)], ["b"])
        self.assertTrue(L.remove_login("h.test", self.path))
        self.assertFalse(L.remove_login("h.test", self.path))

    def test_credentials_in_an_address(self):
        self.assertEqual(L.split_url_credentials("https://u%40x:p%3Aw@h:81/f?a=1"), ("https://h:81/f?a=1", "u@x", "p:w"))
        self.assertEqual(L.split_url_credentials("https://h/f"), ("https://h/f", None, None))
        self.assertEqual(L.login_for("https://bob:pw@h.test/f", self.path), ("bob", "pw"))
        self.assertEqual(L.adopt_url_credentials("https://bob:pw@h.test/f", self.path), "https://h.test/f")
        self.assertEqual(L.login_for("https://h.test/other", self.path), ("bob", "pw"))
        self.assertEqual(L.with_url_credentials("https://h/f", "a b", "c:d"), "https://a%20b:c%3Ad@h/f")

    def test_header(self):
        self.assertEqual(L.basic_auth_header("Aladdin", "open sesame"), "Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ==")
        L.set_login("h.test", "u", "p", self.path)
        self.assertEqual(list(L.auth_headers_for("https://h.test/x", self.path)), ["Authorization"])
        self.assertEqual(L.auth_headers_for("https://other.test/x", self.path), {})

    def test_damaged_file_is_ignored(self):
        self.path.write_text("not json")
        self.assertEqual(L.load_logins(self.path), [])
        self.path.write_text('[{"host": "h", "username": "u", "password": "zz:nonsense"}, 5, {}]')
        self.assertEqual(L.load_logins(self.path)[0]["password"], "")


class AuthServer:
    """/secret.bin needs Basic u:pw; /expired.bin answers 403; /moved.bin is the fresh address for the same file."""

    def __init__(self, user="u", password="pw"):
        self.expected = L.basic_auth_header(user, password)
        self.seen = []
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _go(self, head):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                if self.path == "/expired.bin":
                    return self._reply(403, b"", head)
                if self.path in ("/secret.bin", "/moved.bin"):
                    if self.path == "/secret.bin" and self.headers.get("Authorization") != outer.expected:
                        return self._reply(401, b"", head, {"WWW-Authenticate": 'Basic realm="x"'})
                    return self._reply(200, DATA, head, {"Accept-Ranges": "bytes"})
                return self._reply(404, b"", head)

            def _reply(self, code, body, head, extra=None):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if not head:
                    self.wfile.write(body)

            def do_HEAD(self):
                self._go(True)

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng and self.path in ("/secret.bin", "/moved.bin") and (
                        self.path == "/moved.bin" or self.headers.get("Authorization") == outer.expected):
                    outer.seen.append((self.path, self.headers.get("Authorization")))
                    start, _, end = rng.replace("bytes=", "").partition("-")
                    start, end = int(start or 0), int(end) if end else len(DATA) - 1
                    body = DATA[start:end + 1]
                    self.send_response(206)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._go(False)

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        store = patch.object(L, "LOGINS_PATH", self.tmp / "logins.json")
        store.start()
        self.addCleanup(store.stop)
        self.server = AuthServer()
        self.addCleanup(self.server.stop)
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)

    def add(self, url, **extra):
        options = {"_job_kind": DIRECT_KIND, "direct_folder": str(self.tmp), "direct_connections": 2,
                   "direct_retries": 0, **extra}
        return self.manager.enqueue(url, options, "secret.bin", str(self.tmp), website="test")

    def status(self, item_id):
        item = self.manager.get_item(item_id)
        return item["status"] if item else None

    def finished(self, item_id):
        return wait_for(lambda: self.status(item_id) in ("Done", "Completed", "Finished", "Failed", "Error"))

    def test_without_a_login_the_server_refuses(self):
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Failed", "Error"))

    def test_a_saved_login_is_sent_and_the_download_completes(self):
        L.set_login("127.0.0.1", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Done", "Completed", "Finished"), self.manager.get_item(item_id).get("error"))
        self.assertEqual(Path(self.manager.get_item(item_id)["file_path"]).read_bytes(), DATA)
        self.assertIn(self.server.expected, [a for _p, a in self.server.seen])

    def test_credentials_in_the_address_are_moved_out_of_the_queue(self):
        host = self.server.base.split("//")[1]
        item_id = self.add(f"http://u:pw@{host}/secret.bin")
        item = self.manager.get_item(item_id)
        self.assertNotIn("pw@", item["url"])
        self.assertNotIn("pw", str(item["options"]))
        self.assertEqual(L.login_for("http://127.0.0.1/"), ("u", "pw"))
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Done", "Completed", "Finished"))

    def test_a_login_for_another_host_is_not_sent(self):
        L.set_login("other.test", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertTrue(all(a is None for _p, a in self.server.seen))

    def test_editing_a_failed_download_with_a_fresh_address_completes_it(self):
        item_id = self.add(self.server.base + "/expired.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIn(self.status(item_id), ("Failed", "Error"))
        new_id = self.manager.edit_item(item_id, self.server.base + "/moved.bin", {"ratelimit": None})
        self.assertIsNotNone(new_id)
        self.assertIsNone(self.manager.get_item(item_id))                 # the old row is replaced
        self.assertTrue(self.finished(new_id))
        item = self.manager.get_item(new_id)
        self.assertIn(item["status"], ("Done", "Completed", "Finished"), item.get("error"))
        self.assertEqual(Path(item["file_path"]).read_bytes(), DATA)

    def test_editing_options_and_a_login_together(self):
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        L.set_login("127.0.0.1", "u", "pw")                             # what the Properties dialog does on Save
        new_id = self.manager.edit_item(item_id, None, {"direct_connections": 1, "ratelimit": 5_000_000})
        self.assertTrue(self.finished(new_id))
        item = self.manager.get_item(new_id)
        self.assertEqual(item["options"]["direct_connections"], 1)
        self.assertEqual(item["options"]["ratelimit"], 5_000_000)
        self.assertIn(item["status"], ("Done", "Completed", "Finished"), item.get("error"))

    def test_finished_and_unknown_items_cannot_be_edited(self):
        L.set_login("127.0.0.1", "u", "pw")
        item_id = self.add(self.server.base + "/secret.bin")
        self.assertTrue(self.finished(item_id))
        self.assertIsNone(self.manager.edit_item(item_id, self.server.base + "/moved.bin", {}))
        self.assertIsNone(self.manager.edit_item("nope", None, {}))


if __name__ == "__main__":
    unittest.main()
