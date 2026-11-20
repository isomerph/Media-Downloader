"""FTP engine against a real local FTP server, and Metalink parsing and routing (items 24 and 25)."""
import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core import metalink  # noqa: E402
from core.ftp import FtpDownloader, is_ftp_url, split_ftp_url  # noqa: E402
from core.services import Cancelled, DownloadError, DIRECT_KIND  # noqa: E402
from core.queue_manager import QueueManager  # noqa: E402
from core.base import SynchronousScheduler  # noqa: E402
from core.utils import DIRECT, classify_url, check_direct_link, extract_urls_from_text, NetworkPolicy  # noqa: E402

try:
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import ThreadedFTPServer
except ImportError:                       # pragma: no cover
    DummyAuthorizer = None

DATA = os.urandom(1024 * 1024 + 77)
SHA = hashlib.sha256(DATA).hexdigest()


class FtpServer:
    def __init__(self, root, user=None, password=None):
        auth = DummyAuthorizer()
        if user:
            auth.add_user(user, password, str(root), perm="elr")
        else:
            auth.add_anonymous(str(root), perm="elr")
        handler = type("H", (FTPHandler,), {"authorizer": auth})
        handler.passive_ports = range(45100, 45200)
        handler.auth_failed_timeout = 0
        self.server = ThreadedFTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.close_all()


@unittest.skipIf(DummyAuthorizer is None, "pyftpdlib not installed")
class FtpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "srv"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "sub" / "big.bin").write_bytes(DATA)
        self.out = self.tmp / "out"

    def serve(self, **kw):
        s = FtpServer(self.root, **kw)
        self.addCleanup(s.stop)
        return s

    def test_anonymous_download_with_checksum_and_progress(self):
        s = self.serve()
        seen = []
        r = FtpDownloader(f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, expected_sha256=SHA,
                          progress=seen.append, retries=0).run()
        self.assertEqual(r.path.read_bytes(), DATA)
        self.assertEqual(r.sha256, SHA)
        self.assertEqual(seen[-1]["state"], "done")

    def test_login_from_url_and_wrong_password(self):
        s = self.serve(user="bob", password="pw")
        r = FtpDownloader(f"ftp://bob:pw@127.0.0.1:{s.port}/sub/big.bin", self.out, retries=0).run()
        self.assertEqual(r.size, len(DATA))
        with self.assertRaises(DownloadError) as ctx:
            FtpDownloader(f"ftp://bob:no@127.0.0.1:{s.port}/sub/big.bin", self.out, retries=0).run()
        self.assertIn("login", str(ctx.exception))

    def test_missing_file_and_wrong_checksum(self):
        s = self.serve()
        with self.assertRaises(DownloadError):
            FtpDownloader(f"ftp://127.0.0.1:{s.port}/nope.bin", self.out, retries=0).run()
        with self.assertRaises(DownloadError) as ctx:
            FtpDownloader(f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, expected_sha256="0" * 64,
                          retries=0).run()
        self.assertIn("Checksum", str(ctx.exception))
        self.assertEqual(list(self.out.glob("big.bin*")), [])

    def test_resume_from_part_file(self):
        s = self.serve()
        self.out.mkdir()
        (self.out / "big.bin.part").write_bytes(DATA[:300000])
        r = FtpDownloader(f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, expected_sha256=SHA, retries=0).run()
        self.assertTrue(r.resumed)
        self.assertEqual(r.path.read_bytes(), DATA)

    def test_cancel_keeps_part_file(self):
        s = self.serve()
        cancel = threading.Event()
        n = []

        def progress(d):
            n.append(1)
            if d["downloaded"] > 100000:
                cancel.set()
        with self.assertRaises(Cancelled):
            FtpDownloader(f"ftp://127.0.0.1:{s.port}/sub/big.bin", self.out, progress=progress, cancel=cancel,
                          speed_limit=400000, retries=0).run()
        self.assertTrue((self.out / "big.bin.part").exists())

    def test_proxy_setting_is_refused_not_ignored(self):
        with self.assertRaises(DownloadError):
            FtpDownloader("ftp://h/a.bin", self.out, policy=NetworkPolicy(proxy="http://p:1"))

    def test_folder_address_and_non_ftp(self):
        with self.assertRaises(DownloadError):
            split_ftp_url("ftp://h/dir/")
        with self.assertRaises(DownloadError):
            split_ftp_url("http://h/a.bin")

    def test_routing_and_link_check(self):
        s = self.serve()
        url = f"ftp://127.0.0.1:{s.port}/sub/big.bin"
        self.assertEqual(classify_url(url), DIRECT)
        self.assertTrue(is_ftp_url(url))
        self.assertIn(url, extract_urls_from_text(f"get {url} now"))
        res = check_direct_link(url)
        self.assertTrue(res["direct"])
        self.assertEqual(res["size_bytes"], len(DATA))

    def test_queue_item_downloads_over_ftp(self):
        s = self.serve()
        manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(manager.shutdown, 500)
        item = manager.enqueue(f"ftp://127.0.0.1:{s.port}/sub/big.bin",
                               {"_job_kind": DIRECT_KIND, "direct_folder": str(self.out), "direct_sha256": SHA},
                               "file", str(self.out), website="test")
        end = time.monotonic() + 30
        while time.monotonic() < end and (manager.get_item(item) or {}).get("status") not in ("Done", "Failed"):
            time.sleep(0.05)
        self.assertEqual(manager.get_item(item)["status"], "Done")
        self.assertEqual((self.out / "big.bin").read_bytes(), DATA)


V4 = b"""<?xml version="1.0"?>
<metalink xmlns="urn:ietf:params:xml:ns:metalink">
 <file name="tool.bin"><size>10</size><hash type="sha-256">%s</hash>
  <url priority="30">http://c.test/tool.bin</url><url priority="1" location="us">http://a.test/tool.bin</url>
  <url priority="5">ftp://b.test/tool.bin</url><url priority="2">gopher://x/tool.bin</url>
  <metaurl mediatype="torrent">http://a.test/t.torrent</metaurl></file>
 <file name="two.bin"><hash type="sha-1">abc</hash><url>https://a.test/two.bin</url></file>
 <file name="nourl.bin"></file>
</metalink>""" % SHA.encode()

V3 = b"""<?xml version="1.0"?>
<metalink version="3.0" xmlns="http://www.metalinker.org/"><files>
 <file name="old.iso"><size>5</size><verification><hash type="sha256">%s</hash></verification>
  <resources><url type="http" preference="10">http://low.test/old.iso</url>
   <url type="https" preference="90">https://high.test/old.iso</url>
   <url type="bittorrent" preference="100">http://t.test/x.torrent</url></resources></file>
</files></metalink>""" % SHA.encode()


class MetalinkTests(unittest.TestCase):
    def test_v4_orders_mirrors_and_reads_hash(self):
        files = metalink.parse_metalink(V4)
        self.assertEqual([f.name for f in files], ["tool.bin", "two.bin"])
        first = files[0]
        self.assertEqual(first.urls, ["http://a.test/tool.bin", "ftp://b.test/tool.bin", "http://c.test/tool.bin"])
        self.assertEqual((first.size, first.sha256), (10, SHA))
        self.assertEqual(files[1].sha256, "")
        self.assertEqual(files[1].other_hash, "sha-1")

    def test_v3_uses_preference_and_skips_torrent_urls(self):
        (f,) = metalink.parse_metalink(V3)
        self.assertEqual(f.urls, ["https://high.test/old.iso", "http://low.test/old.iso"])
        self.assertEqual(f.sha256, SHA)

    def test_rejects_garbage_entities_and_empty(self):
        for bad in (b"not xml", b"<html/>", b"<metalink xmlns='urn:ietf:params:xml:ns:metalink'></metalink>",
                    b'<!DOCTYPE x [<!ENTITY a "b">]><metalink/>'):
            with self.assertRaises(metalink.MetalinkError):
                metalink.parse_metalink(bad)

    def test_link_detection_and_routing(self):
        self.assertTrue(metalink.is_metalink_url("https://h/x.meta4?a=1"))
        self.assertTrue(metalink.is_metalink_url("https://h/x.METALINK"))
        self.assertFalse(metalink.is_metalink_url("https://h/x.zip"))
        self.assertEqual(classify_url("https://h/x.meta4", lambda u: False), DIRECT)

    def test_jobs_carry_mirrors_checksum_and_name(self):
        from core.queue_manager import build_metalink_jobs

        class Panel:
            def user_agent(self): return ""
            def referer(self): return ""
            def custom_headers(self): return ""
            def proxy(self): return ""
        from unittest import mock
        with mock.patch.object(metalink, "fetch_metalink", return_value=metalink.parse_metalink(V4)):
            jobs = build_metalink_jobs(Panel(), self.tmp_dir(), {}, "https://h/x.meta4")
        self.assertEqual(len(jobs), 2)
        j = jobs[0]
        self.assertEqual(j.url, "http://a.test/tool.bin")
        self.assertEqual(j.options["direct_mirrors"], ["ftp://b.test/tool.bin", "http://c.test/tool.bin"])
        self.assertEqual((j.options["direct_sha256"], j.options["direct_filename"]), (SHA, "tool.bin"))
        self.assertEqual(build_metalink_jobs(Panel(), ".", {}, "https://h/x.zip"), [])

    def tmp_dir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return d


if __name__ == "__main__":
    unittest.main()
