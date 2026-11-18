"""Torrents through the local API: add, list, detail, controls, settings, link routing, and errors."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from core import torrent as T  # noqa: E402
from core.integration import ApiBackend, ApiService  # noqa: E402

TOKEN = "t" * 32
HEADERS = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}
LOCAL = dict(dht=False, lsd=False, upnp=False, natpmp=False, use_ipv6=False, network_interface="127.0.0.1", listen_port=0)


class Manager:
    queue_items = {}
    queue_paused = False

    def summary_counts(self):
        return {}

    def get_item(self, _i):
        return None


class Backend(ApiBackend):
    def __init__(self, hub):
        self._hub = hub
        self.added = []

    def manager(self):
        return Manager()

    def add_urls(self, urls, folder, **kw):
        self.added.append(urls)
        return []

    def torrents(self):
        return self._hub


@unittest.skipUnless(T.available(), "libtorrent is not installed")
class TorrentApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        src = self.tmp / "share"
        src.mkdir()
        (src / "one.bin").write_bytes(os.urandom(300_000))
        (src / "two.bin").write_bytes(os.urandom(100_000))
        self.torrent = self.tmp / "t.torrent"
        self.info = T.create_torrent(str(src), str(self.torrent))
        self.hub = T.TorrentHub(self.tmp / "eng", {**LOCAL, "save_path": str(self.tmp / "dl")})
        self.addCleanup(self.hub.shutdown)
        self.backend = Backend(self.hub)
        self.svc = ApiService(self.backend, TOKEN)

    def call(self, method, path, body=None):
        code, data = self.svc.handle(method, "/v1" + path, HEADERS, json.dumps(body).encode() if body is not None else b"")
        return code, data

    def test_add_list_detail_and_remove(self):
        code, data = self.call("POST", "/torrents", {"sources": [str(self.torrent)], "paused": True, "label": "docs",
                                                       "file_priorities": [4, 0]})
        self.assertEqual(code, 200, data)
        item = data["items"][0]
        self.assertEqual((item["kind"], item["label"], item["id"]), ("torrent", "docs", self.info["info_hash"]))
        code, data = self.call("GET", "/torrents")
        self.assertEqual([t["id"] for t in data["torrents"]], [self.info["info_hash"]])
        self.assertIn("down_rate", data["status"])
        code, detail = self.call("GET", "/torrents/" + self.info["info_hash"])
        self.assertEqual([f["priority_name"] for f in detail["files"]], ["normal", "skip"])
        self.assertEqual(detail["info"]["pieces"], self.info["pieces"])
        code, data = self.call("DELETE", "/torrents/" + self.info["info_hash"])
        self.assertEqual((code, data["removed"]), (200, self.info["info_hash"]))
        self.assertEqual(self.call("GET", "/torrents")[1]["torrents"], [])

    def test_controls(self):
        ident = self.call("POST", "/torrents", {"source": str(self.torrent), "paused": True})[1]["items"][0]["id"]
        base = f"/torrents/{ident}/"
        self.assertTrue(self.call("POST", base + "resume")[1]["paused"] is False)
        self.assertTrue(self.call("POST", base + "pause")[1]["paused"])
        self.assertTrue(self.call("POST", base + "sequential", {"on": True})[1]["sequential"])
        self.assertEqual(self.call("POST", base + "label", {"label": "x"})[1]["label"], "x")
        self.assertEqual(self.call("POST", base + "limits", {"download_kib": 100, "upload_kib": 5})[0], 200)
        self.assertEqual(self.call("POST", base + "seeding", {"ratio": 2.0, "minutes": 60})[0], 200)
        self.assertEqual(self.call("POST", base + "files", {"priorities": {"1": "max"}})[0], 200)
        self.assertEqual(self.call("POST", base + "trackers", {"mode": "add", "urls": ["http://127.0.0.1:9/a"]})[0], 200)
        self.assertEqual(self.call("POST", base + "queue", {"where": "top"})[0], 200)
        self.assertIn(ident, self.call("POST", base + "magnet")[1]["magnet"])
        self.assertEqual(self.call("POST", base + "recheck")[0], 200)

    def test_bad_requests_are_clear_errors(self):
        ident = self.call("POST", "/torrents", {"source": str(self.torrent), "paused": True})[1]["items"][0]["id"]
        self.assertEqual(self.call("POST", "/torrents", {"sources": []})[0], 400)
        self.assertEqual(self.call("POST", "/torrents", {"sources": [1]})[0], 400)
        self.assertEqual(self.call("POST", "/torrents", {"sources": [str(self.torrent)] * 2, "file_priorities": [4, 4]})[0], 400)
        code, data = self.call("POST", "/torrents", {"sources": ["magnet:?dn=bad"]})
        self.assertEqual(data["items"][0]["status"], "Rejected")
        self.assertEqual(self.call("POST", f"/torrents/{ident}/explode")[0], 400)
        self.assertEqual(self.call("POST", f"/torrents/{ident}/files", {"priorities": {"9": "skip"}})[0], 400)
        self.assertEqual(self.call("POST", f"/torrents/{ident}/trackers", {"mode": "add", "urls": ["ftp://x"]})[0], 400)
        self.assertEqual(self.call("GET", "/torrents/" + "0" * 40)[0], 400)           # not in the list
        self.assertEqual(self.call("GET", "/torrents/nonsense")[0], 404)

    def test_magnet_and_torrent_links_sent_to_downloads_are_routed_here(self):
        code, data = self.call("POST", "/downloads", {"urls": [self.info["magnet"]]})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["items"][0]["kind"], "torrent")
        self.assertEqual(self.backend.added, [])                                      # nothing went to yt-dlp
        code, data = self.call("POST", "/downloads", {"urls": [self.info["magnet"], "https://example.com/video"]})
        self.assertEqual(code, 200, data)
        self.assertEqual(self.backend.added, [["https://example.com/video"]])
        self.assertIn("torrent", {i.get("kind") for i in data["items"]})

    def test_settings_round_trip_and_apply(self):
        self.call("POST", "/torrents", {"source": str(self.torrent), "paused": True})
        code, data = self.call("PUT", "/torrents/settings", {"settings": {"download_limit": 321, "listen_port": 70000}})
        self.assertEqual(code, 200)
        self.assertEqual(data["settings"]["download_limit"], 321)
        self.assertEqual(data["settings"]["listen_port"], 65535)                      # clamped
        self.assertEqual(self.hub.engine().session.get_settings()["download_rate_limit"], 321 * 1024)
        self.assertEqual(self.call("PUT", "/torrents/settings", {"settings": 5})[0], 400)
        self.assertEqual(self.call("GET", "/torrents/settings")[1]["settings"]["download_limit"], 321)

    def test_link_helper(self):
        self.assertTrue(T.is_torrent_link("magnet:?xt=urn:btih:" + "a" * 40))
        self.assertTrue(T.is_torrent_link("https://example.com/dir/file.torrent?x=1"))
        self.assertFalse(T.is_torrent_link("https://example.com/video.mp4"))

    def test_needs_the_api_token(self):
        code, _ = self.svc.handle("GET", "/v1/torrents", {"host": "127.0.0.1:8765"}, b"")
        self.assertEqual(code, 401)


@unittest.skipUnless(T.available(), "libtorrent is not installed")
class TorrentCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        src = self.tmp / "share"
        src.mkdir()
        (src / "f.bin").write_bytes(os.urandom(200_000))
        self.torrent = self.tmp / "t.torrent"
        self.info = T.create_torrent(str(src), str(self.torrent))

    def run_cli(self, args_list, source):
        from core import integration
        args = integration.build_parser().parse_args(args_list)
        hub = T.TorrentHub(self.tmp / "eng", {**LOCAL, "save_path": str(self.tmp / "dl")})
        return integration.run_torrents_cli([source], str(self.tmp / "share_out"), args, hub=hub)

    def test_a_torrent_with_data_already_in_place_finishes_and_exits_zero(self):
        # The "download" folder already holds the files, so the torrent checks them and completes at once.
        (self.tmp / "share_out").mkdir()
        shutil.copytree(self.tmp / "share", self.tmp / "share_out" / "share")
        code = self.run_cli(["--quiet", "--timeout", "30"], str(self.torrent))
        self.assertEqual(code, 0)

    def test_a_torrent_that_cannot_finish_times_out_with_code_three(self):
        code = self.run_cli(["--quiet", "--timeout", "2"], str(self.torrent))
        self.assertEqual(code, 3)

    def test_a_bad_source_fails_with_code_one(self):
        self.assertEqual(self.run_cli(["--quiet"], "magnet:?dn=bad"), 1)

    def test_arguments_are_recognised(self):
        from core import integration
        self.assertTrue(integration._is_torrent_arg("magnet:?xt=urn:btih:" + "a" * 40))
        self.assertTrue(integration._is_torrent_arg(str(self.torrent)))
        self.assertFalse(integration._is_torrent_arg("https://example.com/video"))
        self.assertFalse(integration._is_torrent_arg(str(self.tmp / "missing.torrent")))
        parsed = integration.build_parser().parse_args(["--seed-minutes", "5", "--seed-ratio", "1.5"])
        self.assertEqual((parsed.seed_minutes, parsed.seed_ratio), (5, 1.5))


class WithoutLibtorrentTests(unittest.TestCase):
    def test_clear_message_when_the_package_is_missing(self):
        saved = T.lt
        T.lt = None
        try:
            self.assertFalse(T.available())
            with self.assertRaises(T.TorrentError):
                T.TorrentEngine(Path(tempfile.mkdtemp()))
            hub = T.TorrentHub(Path(tempfile.mkdtemp()), {})
            svc = ApiService(Backend(hub), TOKEN)
            code, data = svc.handle("GET", "/v1/torrents", HEADERS, b"")
            self.assertEqual(code, 501)
            self.assertIn("libtorrent", data["error"])
        finally:
            T.lt = saved


if __name__ == "__main__":
    unittest.main()
