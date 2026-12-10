"""Torrents tests (merged from: test_torrent_engine, test_torrent_api, test_torrents_ui).

- BitTorrent engine: settings, block lists, torrent creation, a real loopback transfer, controls and fast-resume.
- Torrents through the local API: add, list, detail, controls, settings, link routing, and errors.
- Torrents page, dialogs and main-window wiring (offscreen).
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


from core.downloads import torrent as T  # noqa: E402

LOCAL = dict(
    dht=False,
    lsd=False,
    upnp=False,
    natpmp=False,
    use_ipv6=False,
    network_interface="127.0.0.1",
    listen_port=0,
    resume_save_seconds=10,
)


def read_when_flushed(path, expected, timeout=10.0):
    """Read a downloaded file, waiting for the disk cache to catch up (Windows maps files into memory)."""
    deadline = time.time() + timeout
    data = b""
    while time.time() < deadline:
        try:
            data = Path(path).read_bytes()
        except OSError:
            data = b""
        if data == expected:
            break
        time.sleep(0.2)
    return data


def wait_for(engine_list, ident, states, timeout=30.0, engine=None):
    deadline = time.time() + timeout
    row = {}
    while time.time() < deadline:
        for e in engine_list:
            e.tick()
        row = next((t for t in (engine or engine_list[0]).torrents() if t["id"] == ident), {})
        if row.get("state") in states:
            for _ in range(5):  # let the disk writes and the file table settle on a slow machine
                time.sleep(0.1)
                for e in engine_list:
                    e.tick()
            return next((t for t in (engine or engine_list[0]).torrents() if t["id"] == ident), row)
        time.sleep(0.1)
    raise AssertionError(f"timed out; last row: {row}")


class SettingsTests(unittest.TestCase):
    def test_defaults_and_clamping(self):
        s = T.normalize_settings(
            {
                "listen_port": 99999,
                "download_limit": -5,
                "encryption": "nonsense",
                "ratio_limit": "abc",
                "dht": "off",
                "alt_speed_start": "25:99",
                "unknown": 1,
            }
        )
        self.assertEqual(s["listen_port"], 65535)
        self.assertEqual(s["download_limit"], 0)
        self.assertEqual(s["encryption"], "prefer")
        self.assertEqual(s["ratio_limit"], 2.0)
        self.assertIs(s["dht"], False)
        self.assertEqual(s["alt_speed_start"], "")
        self.assertNotIn("unknown", s)
        self.assertEqual(T.normalize_settings(None), T.DEFAULTS)
        self.assertEqual(T.normalize_settings(s), s)  # idempotent

    def test_mapping_to_libtorrent_units(self):
        pack = T.to_libtorrent(
            {
                "download_limit": 100,
                "upload_limit": 20,
                "encryption": "require",
                "proxy_type": "socks5",
                "listen_port": 7000,
                "use_ipv6": False,
                "max_connections": 0,
                "network_interface": "",
            }
        )
        self.assertEqual(pack["download_rate_limit"], 100 * 1024)
        self.assertEqual(pack["upload_rate_limit"], 20 * 1024)
        self.assertEqual(pack["out_enc_policy"], 0)  # forced
        self.assertEqual(pack["proxy_type"], 2)
        self.assertEqual(pack["listen_interfaces"], "0.0.0.0:7000")
        self.assertGreater(pack["connections_limit"], 1000)  # 0 means unlimited

    def test_alternative_speed_uses_the_alt_limits_and_the_schedule(self):
        pack = T.to_libtorrent({"download_limit": 100, "alt_download_limit": 7, "alt_speed_enabled": True})
        self.assertEqual(pack["download_rate_limit"], 7 * 1024)
        sched = {
            "alt_speed_schedule": True,
            "alt_speed_days": "weekdays",
            "alt_speed_start": "08:00",
            "alt_speed_end": "17:00",
        }
        self.assertTrue(T.effective_alt_speed(sched, datetime(2026, 11, 18, 9, 0)))  # a Wednesday
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 18, 18, 0)))
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 21, 9, 0)))  # a Saturday


class OldDefaultsTests(unittest.TestCase):
    def test_saved_old_defaults_move_to_the_new_ones_but_chosen_values_stay(self):
        got = T.upgrade_old_defaults(
            {"max_connections": 200, "max_uploads": 8, "file_pool_size": 40, "upload_limit": 5}
        )
        self.assertEqual((got["max_connections"], got["max_uploads"], got["file_pool_size"]), (500, 20, 100))
        self.assertEqual(got["upload_limit"], 5)
        kept = T.upgrade_old_defaults({"max_connections": 150, "max_uploads": 6})
        self.assertEqual((kept["max_connections"], kept["max_uploads"]), (150, 6))


class IpFilterTests(unittest.TestCase):
    def test_formats(self):
        text = "# comment\n1.2.3.4-1.2.3.9\n001.002.003.000 - 001.002.003.255 , 000 , Name\nSome Name:5.5.5.0-5.5.5.255\n10.0.0.0/24\n9.9.9.9\nnot an address\n"
        self.assertEqual(
            T.parse_ip_filter(text),
            [
                ("1.2.3.4", "1.2.3.9"),
                ("1.2.3.0", "1.2.3.255"),
                ("5.5.5.0", "5.5.5.255"),
                ("10.0.0.0", "10.0.0.255"),
                ("9.9.9.9", "9.9.9.9"),
            ],
        )

    def test_reversed_range_is_dropped(self):
        self.assertEqual(T.parse_ip_filter("9.9.9.9-1.1.1.1"), [])


class PatternTests(unittest.TestCase):
    def test_skip_matches_names_and_paths_case_insensitively(self):
        self.assertTrue(T.skip_matches("*.EXE", "Game/setup.exe"))
        self.assertTrue(T.skip_matches("*russian*", "Game/Data/Russian.pak"))
        self.assertTrue(T.skip_matches("# x\n\ngame/data/*", "Game/Data/a.pak") is True)
        self.assertFalse(T.skip_matches("*.exe", "Game/readme.txt"))
        self.assertFalse(T.skip_matches("", "a.bin"))

    def test_label_folder_lookup(self):
        mapping = 'Games = D:/Games\n  movies="E:/Films"\nbroken'
        self.assertEqual(T.label_folder(mapping, "games"), "D:/Games")
        self.assertEqual(T.label_folder(mapping, " Movies "), "E:/Films")
        self.assertEqual(T.label_folder(mapping, "broken"), "")
        self.assertEqual(T.label_folder(mapping, ""), "")


RSS_SAMPLE = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Show S01E01 1080p</title><guid>g1</guid><enclosure url="https://x.example/a.torrent" type="application/x-bittorrent"/></item>
<item><title>Show S01E02 720p</title><guid>g2</guid><link>magnet:?xt=urn:btih:%s&amp;dn=e2</link></item>
<item><title>No torrent here</title><guid>g3</guid><link>https://x.example/page.html</link></item>
</channel></rss>""" % (b"ab" * 20)
ATOM_SAMPLE = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom one</title><id>a1</id>
<link href="https://y.example/one.torrent"/></entry></feed>"""


class ProxyIsHonouredTests(unittest.TestCase):
    """RSS polling and .torrent fetching use the proxy chosen in the options panel instead of connecting directly."""

    def setUp(self):
        from core.net import netpolicy

        self.netpolicy = netpolicy
        self.addCleanup(netpolicy.set_default_proxy, "")

    def opener_used(self, call):
        import urllib.request

        seen = {}

        def fake_open(opener, request, *args, **kwargs):
            seen["proxies"] = [h.proxies for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
            raise OSError("stop here")

        with unittest.mock.patch.object(urllib.request.OpenerDirector, "open", fake_open):
            try:
                call()
            except Exception:  # noqa: BLE001
                pass
        return seen.get("proxies")

    def test_feed_requests_go_through_the_proxy(self):
        from core.net import rss

        self.netpolicy.set_default_proxy("http://127.0.0.1:9")
        self.assertEqual(
            self.opener_used(lambda: rss.fetch_feed("https://feeds.example/rss")),
            [{"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}],
        )

    def test_torrent_file_requests_go_through_the_proxy(self):
        self.netpolicy.set_default_proxy("http://127.0.0.1:9")
        engine = T.TorrentEngine.__new__(T.TorrentEngine)
        self.assertEqual(
            self.opener_used(lambda: engine._fetch_torrent("https://t.example/a.torrent")),
            [{"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}],
        )

    def test_no_proxy_means_no_proxy_handler(self):
        from core.net import rss

        self.netpolicy.set_default_proxy("")
        used = self.opener_used(lambda: rss.fetch_feed("https://feeds.example/rss"))
        self.assertNotIn({"http": "http://127.0.0.1:9", "https": "http://127.0.0.1:9"}, used)  # only the system's own


class RssCoreTests(unittest.TestCase):
    def setUp(self):
        from core.net import rss

        self.rss = rss
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def feed(self, **extra):
        return self.rss.clean_feed({"url": "https://f.example/rss", "name": "f", **extra})

    def test_parse_rss_and_atom_and_refuse_entities(self):
        items = self.rss.parse_feed(RSS_SAMPLE)
        self.assertEqual([i["title"] for i in items], ["Show S01E01 1080p", "Show S01E02 720p"])
        self.assertEqual(items[0]["link"], "https://x.example/a.torrent")
        self.assertTrue(items[1]["link"].startswith("magnet:?xt=urn:btih:"))
        self.assertEqual(self.rss.parse_feed(ATOM_SAMPLE)[0]["link"], "https://y.example/one.torrent")
        with self.assertRaises(self.rss.FeedError):
            self.rss.parse_feed(b'<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel/></rss>')
        with self.assertRaises(self.rss.FeedError):
            self.rss.parse_feed(b"not xml")

    def test_patterns(self):
        feed = self.feed(include="1080p\nS02*", exclude="*cam*")
        self.assertTrue(self.rss.matches(feed, "Show S01E01 1080p"))
        self.assertTrue(self.rss.matches(feed, "S02 pack"))
        self.assertFalse(self.rss.matches(feed, "Show 720p"))
        self.assertFalse(self.rss.matches(feed, "Show 1080p CAM release"))
        self.assertTrue(self.rss.matches(self.feed(), "anything"))

    def test_first_check_only_marks_items_seen_then_new_ones_are_added(self):
        feed = self.feed(include="1080p")
        self.assertEqual(self.rss.check_feed(feed, lambda url: RSS_SAMPLE), [])  # back catalogue is not added
        self.assertEqual(len(feed["seen"]), 2)
        newer = RSS_SAMPLE.replace(
            b"</channel>",
            b"<item><title>Show S01E03 1080p</title><guid>g4</guid>"
            b'<enclosure url="https://x.example/c.torrent"/></item></channel>',
        )
        fresh = self.rss.check_feed(feed, lambda url: newer)
        self.assertEqual([i["title"] for i in fresh], ["Show S01E03 1080p"])
        self.assertEqual(self.rss.check_feed(feed, lambda url: newer), [])  # not added twice
        every = self.feed(add_existing=True)
        self.assertEqual(len(self.rss.check_feed(every, lambda url: RSS_SAMPLE)), 2)

    def test_errors_are_recorded_and_due_follows_the_interval(self):
        feed = self.feed(interval_min=10)

        def boom(url):
            raise self.rss.FeedError("down")

        self.assertEqual(self.rss.check_feed(feed, boom, now=1000.0), [])
        self.assertEqual(feed["last_error"], "down")
        self.assertFalse(self.rss.due(feed, now=1000.0 + 599))
        self.assertTrue(self.rss.due(feed, now=1000.0 + 600))
        self.assertFalse(self.rss.due({**feed, "enabled": False}, now=99999.0))
        self.assertIsNone(self.rss.clean_feed({"url": "ftp://x"}))
        self.assertEqual(self.feed(interval_min=1)["interval_min"], self.rss.MIN_INTERVAL)

    def test_saved_state_does_not_undo_edits_made_while_checking(self):
        path = self.tmp / "rss.json"
        feed = self.feed(id="one")
        self.rss.save_feeds([feed], path)
        checked = self.rss.load_feeds(path)
        self.rss.save_feeds([{**feed, "name": "renamed"}], path)  # edited during the check
        checked[0]["seen"], checked[0]["last_checked"] = ["x"], 5.0
        self.rss.save_state(checked, path)
        latest = self.rss.load_feeds(path)[0]
        self.assertEqual((latest["name"], latest["seen"], latest["last_checked"]), ("renamed", ["x"], 5.0))


class MagnetTests(unittest.TestCase):
    def test_info_hash_extraction(self):
        h = "ab" * 20
        self.assertEqual(T.magnet_info_hash(f"magnet:?xt=urn:btih:{h.upper()}&dn=x"), h)
        self.assertEqual(T.magnet_info_hash("magnet:?dn=x"), "")
        self.assertTrue(T.is_magnet(" MAGNET:?xt=urn:btih:" + h))
        self.assertFalse(T.is_magnet("https://example.com/a.torrent"))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.engines = []
        self.src = self.tmp / "share"
        self.src.mkdir()
        self.payload = os.urandom(2 * 1024 * 1024)
        (self.src / "a.bin").write_bytes(self.payload)
        (self.src / "b.bin").write_bytes(os.urandom(512 * 1024))
        self.torrent = self.tmp / "share.torrent"
        self.info = T.create_torrent(
            str(self.src), str(self.torrent), comment="test", trackers=["http://127.0.0.1:9/announce"]
        )

    def engine(self, name, **extra):
        e = T.TorrentEngine(self.tmp / name, {**LOCAL, **extra})
        self.engines.append(e)
        self.addCleanup(e.shutdown, 3.0)
        return e

    def seeder(self):
        seed = self.engine("seed")
        sid = seed.add(str(self.torrent), str(self.tmp))
        wait_for([seed], sid, {"Seeding", "Completed"})
        return seed, sid

    def test_tracker_labels_set_the_label_and_its_folder(self):
        self.assertEqual(T.tracker_label("127.0.0.1 = Local\nother.org = X", ["http://127.0.0.1:9/announce"]), "Local")
        self.assertEqual(T.tracker_label("nope.org = X", ["http://127.0.0.1:9/announce"]), "")
        self.assertEqual(T.tracker_label("", ["http://a"]), "")
        e = self.engine("tl", tracker_labels="127.0.0.1:9 = Tracked", label_folders=f"Tracked = {self.tmp / 'tracked'}")
        ident = e.add(str(self.torrent))
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertEqual(row["label"], "Tracked")
        self.assertEqual(Path(row["save_path"]), self.tmp / "tracked")
        chosen = self.engine("tl2", tracker_labels="127.0.0.1:9 = Tracked").add(
            str(self.torrent), str(self.tmp / "z"), label="Mine"
        )
        self.assertEqual(
            next(t for t in self.engines[-1].torrents() if t["id"] == chosen)["label"], "Mine"
        )  # a given label wins

    # -- creating --------------------------------------------------------------

    def test_created_torrent_has_the_requested_details(self):
        self.assertEqual(self.info["size"], 2 * 1024 * 1024 + 512 * 1024)
        self.assertTrue(self.info["magnet"].startswith("magnet:?xt=urn:btih:"))
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.src), str(self.tmp / "x.torrent"), piece_size_kib=100)
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.tmp / "missing"), str(self.tmp / "x.torrent"))

    def test_private_flag(self):
        out = self.tmp / "p.torrent"
        T.create_torrent(str(self.src), str(out), private=True)
        seed = self.engine("p")
        ident = seed.add(str(out), str(self.tmp))
        self.assertTrue(next(t for t in seed.torrents() if t["id"] == ident)["private"])

    def test_hybrid_torrent_hides_padding_files_and_maps_priorities_to_real_files(self):
        out = self.tmp / "hybrid.torrent"
        (self.src / "c.bin").write_bytes(os.urandom(70_001))  # sizes that do not fill a piece force padding
        T.create_torrent(str(self.src), str(out), version="hybrid")
        e = self.engine("h")
        ident = e.add(str(out), str(self.tmp / "dl"), paused=True, file_priorities=[4, 0, 7])
        files = e.detail(ident)["files"]
        self.assertEqual([f["path"].split("/")[-1].split("\\")[-1] for f in files], ["a.bin", "b.bin", "c.bin"])
        self.assertEqual([f["priority_name"] for f in files], ["normal", "skip", "max"])
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.src), str(self.tmp / "x.torrent"), version="v3")

    def test_files_in_a_new_torrent_are_in_name_order(self):
        folder = self.tmp / "ordered"
        folder.mkdir()
        for name in ("z.bin", "a.bin", "m.bin"):  # written out of order on purpose
            (folder / name).write_bytes(os.urandom(2048))
        (folder / "sub").mkdir()
        (folder / "sub" / "b.bin").write_bytes(os.urandom(2048))
        out = self.tmp / "ordered.torrent"
        T.create_torrent(str(folder), str(out), version="v1")
        ident = self.engine("order").add(str(out), str(self.tmp / "dl"), paused=True)
        names = [f["path"].replace("\\", "/") for f in self.engines[-1].detail(ident)["files"]]
        self.assertEqual(names, ["ordered/a.bin", "ordered/m.bin", "ordered/sub/b.bin", "ordered/z.bin"])
        single = self.tmp / "one.bin"
        single.write_bytes(os.urandom(4096))
        T.create_torrent(str(single), str(self.tmp / "one.torrent"))
        ident = self.engine("single").add(str(self.tmp / "one.torrent"), str(self.tmp / "dl"), paused=True)
        self.assertEqual([f["path"] for f in self.engines[-1].detail(ident)["files"]], ["one.bin"])

    def test_v1_torrents_have_no_padding(self):
        e = self.engine("v1")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        self.assertEqual(len(e.detail(ident)["files"]), 2)

    # -- a real transfer ------------------------------------------------------------

    def test_download_from_a_seeder_over_loopback(self):
        seed, _sid = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        self.assertEqual(row["progress"], 100.0)
        got = read_when_flushed(self.tmp / "dl" / "share" / "a.bin", self.payload)
        self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(self.payload).hexdigest())
        self.assertTrue(any(e["type"] == "finished" for e in leech.events()))

    def test_files_the_user_skipped_are_not_scanned_or_counted_for_disk_space(self):
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"), file_priorities=[4, 0], paused=True)
        handle = leech._handles[ident]
        paths = [Path(p).name for p in leech._file_paths(handle)]
        self.assertEqual(paths, ["a.bin"])
        sizes = {Path(f["path"]).name: f["size"] for f in leech.detail(ident)["files"]}
        seen = {}
        from core.downloads import guards

        original = guards.space_problem

        def spy(folder, needed, reserve):
            seen["needed"] = needed
            return original(folder, needed, reserve)

        with unittest.mock.patch.object(guards, "space_problem", spy):
            other = self.engine("other")
            other.add(str(self.torrent), str(self.tmp / "dl2"), file_priorities=[0, 4], paused=True)
        self.assertEqual(seen["needed"], sizes["b.bin"])

    def test_skipped_file_is_not_downloaded(self):
        seed, _ = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"), file_priorities=[4, 0])
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        files = {f["path"].replace("\\", "/"): f for f in leech.detail(ident)["files"]}
        self.assertEqual(files["share/b.bin"]["priority_name"], "skip")
        self.assertEqual(files["share/b.bin"]["done"], 0)
        self.assertEqual(files["share/a.bin"]["done"], files["share/a.bin"]["size"])
        leech.set_file_priorities(ident, {1: "high"})
        self.assertEqual(leech.detail(ident)["files"][1]["priority_name"], "high")
        with self.assertRaises(T.TorrentError):
            leech.set_file_priorities(ident, {9: "high"})
        with self.assertRaises(T.TorrentError):
            leech.set_file_priorities(ident, {0: "urgent"})

    # -- controls ------------------------------------------------------------

    def test_pause_resume_force_label_sequential_limits(self):
        e = self.engine("c")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True, label="linux isos")
        row = lambda: next(t for t in e.torrents() if t["id"] == ident)  # noqa: E731
        self.assertEqual(row()["label"], "linux isos")
        self.assertTrue(row()["paused"])
        e.resume(ident)
        self.assertFalse(row()["paused"])
        e.pause(ident)
        self.assertTrue(row()["paused"])
        e.force_start(ident)
        self.assertTrue(row()["force_start"])
        e.set_sequential(ident, True)
        self.assertTrue(row()["sequential"])
        e.set_limits(ident, download_kib=50, upload_kib=10, max_connections=20)
        self.assertEqual((row()["download_limit"], row()["upload_limit"]), (50 * 1024, 10 * 1024))
        e.set_limits(ident, download_kib=0)
        self.assertLessEqual(row()["download_limit"], 0)
        e.set_label(ident, "other")
        self.assertEqual(row()["label"], "other")
        e.set_seeding_rules(ident, ratio=1.5, minutes=30)
        self.assertEqual((row()["ratio_limit"], row()["seed_time_limit"]), (1.5, 30))
        e.recheck(ident)
        e.reannounce(ident)
        self.assertEqual(e.add(str(self.torrent), str(self.tmp / "dl")), ident)  # duplicate: same id, no second copy
        self.assertEqual(len(e.torrents()), 1)

    def test_tracker_editing_and_peer_validation(self):
        e = self.engine("t")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        e.add_trackers(ident, ["udp://127.0.0.1:9/announce", "http://127.0.0.1:9/announce"])
        urls = [t["url"] for t in e.detail(ident)["trackers"]]
        self.assertIn("udp://127.0.0.1:9/announce", urls)
        self.assertEqual(urls.count("http://127.0.0.1:9/announce"), 1)  # already there: not added twice
        e.remove_trackers(ident, ["udp://127.0.0.1:9/announce"])
        self.assertNotIn("udp://127.0.0.1:9/announce", [t["url"] for t in e.detail(ident)["trackers"]])
        with self.assertRaises(T.TorrentError):
            e.add_trackers(ident, ["ftp://nope"])
        with self.assertRaises(T.TorrentError):
            e.add_peer(ident, "not-an-ip", 6881)
        with self.assertRaises(T.TorrentError):
            e.add_peer(ident, "127.0.0.1", 0)
        with self.assertRaises(T.TorrentError):
            e.add_web_seed(ident, "ftp://x")
        e.ban_peer("10.1.2.3")
        self.assertIn("10.1.2.3", e.settings["banned_ips"])

    def test_bad_sources_give_clear_errors(self):
        e = self.engine("bad")
        for source in ("", "magnet:?dn=nothing", str(self.tmp / "missing.torrent"), b"not bencoded"):
            with self.assertRaises(T.TorrentError, msg=repr(source)):
                e.add(source, str(self.tmp / "dl"))
        junk = self.tmp / "junk.torrent"
        junk.write_bytes(b"d4:spam4:eggse")
        with self.assertRaises(T.TorrentError):
            e.add(str(junk), str(self.tmp / "dl"))

    def test_magnet_link_is_added_and_waits_for_metadata(self):
        e = self.engine("m")
        ident = e.add(self.info["magnet"], str(self.tmp / "dl"))
        self.assertEqual(ident, self.info["info_hash"])
        self.assertIn(
            next(t for t in e.torrents() if t["id"] == ident)["state"],
            ("Getting info", "Stalled", "Queued", "Checking"),
        )
        self.assertFalse(next(t for t in e.torrents() if t["id"] == ident)["has_metadata"])
        self.assertIn(ident, e.magnet_uri(ident))
        with self.assertRaises(T.TorrentError):
            e.export_torrent(ident, str(self.tmp / "out.torrent"))

    def test_magnet_gets_metadata_from_a_peer_and_can_be_exported(self):
        seed, _ = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(self.info["magnet"], str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        out = leech.export_torrent(ident, str(self.tmp / "exported.torrent"))
        self.assertTrue(Path(out).stat().st_size > 100)
        self.assertTrue(any(e["type"] == "metadata" for e in leech.events()))

    def test_magnet_waits_for_a_file_choice_then_downloads_only_the_chosen_files(self):
        seed, _ = self.seeder()
        leech = self.engine("choose")
        ident = leech.add(self.info["magnet"], str(self.tmp / "dl"), choose_files=True)
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        deadline = time.time() + 30
        row = {}
        while time.time() < deadline:
            for e in (leech, seed):
                e.tick()
            row = next(t for t in leech.torrents() if t["id"] == ident)
            if row["awaiting_files"]:
                break
            time.sleep(0.1)
        self.assertTrue(row["awaiting_files"], row)
        time.sleep(1.0)
        row = next(t for t in leech.torrents() if t["id"] == ident)
        self.assertTrue(row["paused"], row)  # nothing is downloaded before the choice
        self.assertEqual(row["downloaded"], 0)
        files = leech.detail(ident)["files"]
        skip = next(f["index"] for f in files if f["path"].endswith("b.bin"))
        with self.assertRaises(T.TorrentError):
            leech.finish_file_choice(ident, {f["index"]: 0 for f in files})
        leech.finish_file_choice(ident, {skip: 0})
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        self.assertFalse(row["awaiting_files"])
        self.assertEqual(read_when_flushed(next((self.tmp / "dl").rglob("a.bin")), self.payload), self.payload)
        after = {f["index"]: f for f in leech.detail(ident)["files"]}
        self.assertEqual(after[skip]["priority_name"], "skip")  # the other file stays unwanted

    def test_skip_patterns_leave_out_matching_files_but_never_all(self):
        e = self.engine("skip", skip_patterns="B.*\n*.nope")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in e.detail(ident)["files"]}
        self.assertEqual((files["a.bin"]["priority_name"], files["b.bin"]["priority_name"]), ("normal", "skip"))
        every = self.engine("skipall", skip_patterns="*.bin")
        ident = every.add(str(self.torrent), str(self.tmp / "dl2"), paused=True)
        self.assertTrue(all(f["priority"] > 0 for f in every.detail(ident)["files"]))

    def test_label_with_a_folder_decides_the_save_folder(self):
        target = self.tmp / "games"
        e = self.engine("labels", label_folders=f"Games = {target}\nOther=x")
        ident = e.add(str(self.torrent), "", paused=True, label="games")
        self.assertEqual(next(t for t in e.torrents() if t["id"] == ident)["save_path"], str(target))

    def test_activity_counts_and_finished_means_every_wanted_file_is_done(self):
        from types import SimpleNamespace as N

        self.assertTrue(T.all_wanted_done(N(is_finished=False, total_wanted=10, total_wanted_done=10)))
        self.assertTrue(T.all_wanted_done(N(is_finished=True, total_wanted=0, total_wanted_done=0)))
        self.assertFalse(T.all_wanted_done(N(is_finished=False, total_wanted=10, total_wanted_done=9)))
        self.assertFalse(T.all_wanted_done(N(is_finished=False, total_wanted=0, total_wanted_done=0)))
        seed, sid = self.seeder()
        self.assertEqual(seed.activity(), {"active": 0, "queued": 0, "paused": 0, "seeding": 1})
        seed.stop_seeding(sid)  # a stopped finished torrent is not "paused work"
        self.assertEqual(seed.activity(), {"active": 0, "queued": 0, "paused": 0, "seeding": 0})
        row = next(t for t in seed.torrents() if t["id"] == sid)
        self.assertEqual(row["progress"], 100.0)
        waiting = self.engine("wait")
        waiting.add(self.info["magnet"], str(self.tmp / "w"))  # no peers: still getting its details
        self.assertEqual(waiting.activity()["active"], 1)

    def test_seeding_limit_pauses_a_finished_torrent(self):
        e = self.engine("lim", ratio_limit_enabled=True, ratio_limit=0.0)
        ident = e.add(str(self.torrent), str(self.src.parent))
        row = wait_for([e], ident, {"Completed"}, timeout=30.0, engine=e)
        self.assertEqual(row["state"], "Completed")
        self.assertTrue(any(ev["type"] == "limit_pause" for ev in e.events()))

    def test_stop_when_complete_stops_downloads_but_not_pure_seeds(self):
        seed, _ = self.seeder()
        leech = self.engine("leech", stop_when_complete=True)
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Completed"}, timeout=40.0, engine=leech)
        self.assertEqual(row["progress"], 100.0)
        self.assertTrue(any(ev["type"] == "limit_pause" and "Finished" in str(ev) for ev in leech.events()))
        # a torrent that was only ever seeded is left alone
        solo = self.engine("solo", stop_when_complete=True)
        sid = solo.add(str(self.torrent), str(self.src.parent))
        wait_for([solo], sid, {"Seeding", "Completed"}, engine=solo)
        time.sleep(2.5)
        self.assertNotIn(next(t for t in solo.torrents() if t["id"] == sid)["state"], "Paused")

    def test_stop_seeding_pauses_a_finished_torrent_and_refuses_a_downloading_one(self):
        e = self.engine("seedstop")
        ident = e.add(str(self.torrent), str(self.src.parent))
        wait_for([e], ident, {"Seeding", "Completed"}, engine=e)
        T.apply_action(e, ident, "stop-seeding")
        state = lambda: next(t for t in e.torrents() if t["id"] == ident)["state"]
        self.assertEqual(state(), "Completed")  # stopped on purpose: finished, not "Paused"
        e.resume(ident)
        self.assertNotEqual(state(), "Paused")
        e.pause(ident)
        self.assertEqual(state(), "Paused")  # an ordinary pause still says Paused
        incomplete = self.engine("incomplete")
        other = incomplete.add(str(self.torrent), str(self.tmp / "empty"))
        with self.assertRaises(T.TorrentError):
            incomplete.stop_seeding(other)

    def test_adding_the_same_torrent_twice_is_flagged(self):
        e = self.engine("dup")
        first = e.add(str(self.torrent), str(self.tmp / "dl"))
        self.assertFalse(e.last_add_was_duplicate)
        self.assertEqual(e.add(str(self.torrent), str(self.tmp / "dl")), first)
        self.assertTrue(e.last_add_was_duplicate)

    def test_a_torrent_that_cannot_fit_is_refused_and_a_full_drive_pauses_then_resumes(self):
        e = self.engine("space", min_free_space_mb=1)
        with patch(
            "core.downloads.guards.free_bytes", return_value=2 * 1024 * 1024
        ):  # 2 MB free, reserve 1 MB, torrent 2.5 MB
            with self.assertRaises(T.TorrentError) as ctx:
                e.add(str(self.torrent), str(self.tmp / "dl"))
        self.assertIn("needs about", str(ctx.exception))
        ident = e.add(str(self.torrent), str(self.tmp / "dl2"))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=1024):
            e.tick()
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertTrue(row["paused"] and row["waiting_for_disk"])
        self.assertTrue(any(ev["type"] == "low_disk" for ev in e.events()))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=10 * 1024**3):
            e.tick()
        row = next(t for t in e.torrents() if t["id"] == ident)
        self.assertFalse(row["paused"] or row["waiting_for_disk"])

    def test_disk_check_can_be_turned_off(self):
        e = self.engine("nospace", min_free_space_mb=0)
        ident = e.add(str(self.torrent), str(self.tmp / "dl"))
        e._last_disk_check = 0.0
        with patch("core.downloads.guards.free_bytes", return_value=1):
            e.tick()
        self.assertFalse(next(t for t in e.torrents() if t["id"] == ident)["paused"])

    def _leech_with_scan(self, verdict, **rules):
        seed, _ = self.seeder()
        leech = self.engine("scanleech")
        leech.scan_rules_provider = lambda: {"mode": "All files", **rules}
        fake = SimpleNamespace(kind="clamav", path="x", label="FakeScan")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        with (
            patch("core.processing.scanner.find_scanner", return_value=fake),
            patch("core.processing.scanner.scan_file", return_value=verdict),
        ):
            leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
            wait_for([leech, seed], ident, {"Seeding", "Completed", "Paused"}, timeout=40.0, engine=leech)
            deadline = time.time() + 10
            row = {}
            while time.time() < deadline:
                leech.tick()
                row = next(t for t in leech.torrents() if t["id"] == ident)
                if row["scan_status"] not in ("", "running"):
                    break
                time.sleep(0.1)
        return leech, ident, row

    def test_finished_torrent_is_scanned_and_marked_clean(self):
        _leech, _ident, row = self._leech_with_scan({"status": "clean", "detail": ""})
        self.assertEqual(row["scan_status"], "clean")
        self.assertIn("FakeScan", row["scan_detail"])
        self.assertFalse(row["paused"])

    def test_infected_torrent_is_paused_and_reported(self):
        leech, _ident, row = self._leech_with_scan({"status": "infected", "detail": "Eicar"})
        self.assertEqual(row["scan_status"], "infected")
        self.assertTrue(row["paused"])
        self.assertTrue(any(ev["type"] == "virus" for ev in leech.events()))

    def test_shutdown_during_a_scan_saves_it_as_interrupted_and_stops_the_scanner(self):
        e = self.engine("scanstop")
        started, stopped = threading.Event(), threading.Event()

        def slow_scan(_path, abort_event=None, **_kw):
            started.set()
            if abort_event is not None and abort_event.wait(20):
                stopped.set()
            return {"status": "error", "detail": "aborted"}

        fake = SimpleNamespace(kind="clamav", path="x", label="FakeScan")
        e._meta["abc"] = {"scan_status": "running"}
        with (
            patch("core.processing.scanner.find_scanner", return_value=fake),
            patch("core.processing.scanner.scan_file", side_effect=slow_scan),
        ):
            th = threading.Thread(target=e._scan_files, args=("abc", ["a", "b"], False))
            th.start()
            self.assertTrue(started.wait(10))
            e.shutdown(timeout=1.0)
            th.join(10)
        self.assertTrue(stopped.is_set())
        self.assertFalse(th.is_alive())
        self.assertEqual(e._meta["abc"]["scan_status"], "interrupted")
        saved = json.loads(e._meta_path().read_text(encoding="utf-8"))
        self.assertEqual(saved["abc"]["scan_status"], "interrupted")

    def test_a_scan_left_running_by_a_crash_loads_as_interrupted(self):
        e = self.engine("scancrash")
        e._meta_path().write_text(json.dumps({"abc": {"scan_status": "running"}}), encoding="utf-8")
        e._load_meta()
        self.assertEqual(e._meta["abc"]["scan_status"], "interrupted")

    def test_scan_off_means_no_scan(self):
        seed, _ = self.seeder()
        leech = self.engine("noscan")
        leech.scan_rules_provider = lambda: {"mode": "Off"}
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Seeding", "Completed"}, timeout=40.0, engine=leech)
        self.assertEqual(row["scan_status"], "")

    def test_a_site_rule_sets_folder_for_a_torrent_link(self):
        from core.downloads import siterules

        e = self.engine("rule")
        with patch.object(
            siterules, "load_rules", return_value=[{"host": "t.test", "folder": str(self.tmp / "ruled")}]
        ):
            self.assertEqual(siterules.rule_for("https://t.test/x.torrent")["folder"], str(self.tmp / "ruled"))
        self.assertTrue(e.settings["min_free_space_mb"] >= 0)

    def test_a_torrent_can_override_stop_when_complete(self):
        seed, _ = self.seeder()
        leech = self.engine("leech", stop_when_complete=True)
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.set_seeding_rules(ident, ratio=-1)
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        time.sleep(2.5)
        self.assertNotEqual(next(t for t in leech.torrents() if t["id"] == ident)["state"], "Paused")

    def test_remove_with_and_without_files(self):
        seed, sid = self.seeder()
        leech = self.engine("leech")
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        leech.remove(ident, delete_files=False)
        self.assertEqual(leech.torrents(), [])
        self.assertTrue((self.tmp / "dl" / "share" / "a.bin").exists())
        with self.assertRaises(T.TorrentError):
            leech.pause(ident)

    def test_settings_apply_to_the_running_session(self):
        e = self.engine("s")
        e.apply_settings({**LOCAL, "download_limit": 123, "max_active_downloads": 7})
        values = e.session.get_settings()
        self.assertEqual(values["download_rate_limit"], 123 * 1024)
        self.assertEqual(values["active_downloads"], 7)
        e.apply_settings({**LOCAL, "alt_speed_enabled": True, "alt_download_limit": 9})
        self.assertEqual(e.session.get_settings()["download_rate_limit"], 9 * 1024)

    # -- restarting ------------------------------------------------------------

    def test_progress_and_choices_survive_a_restart(self):
        first = T.TorrentEngine(self.tmp / "persist", LOCAL)
        ident = first.add(str(self.torrent), str(self.src.parent), label="keep me")
        wait_for([first], ident, {"Seeding", "Completed"}, engine=first)
        first.set_seeding_rules(ident, ratio=3.0)
        first.shutdown(5.0)
        second = self.engine("persist")
        rows = second.torrents()
        self.assertEqual([r["id"] for r in rows], [ident])
        self.assertEqual(rows[0]["label"], "keep me")
        self.assertEqual(rows[0]["ratio_limit"], 3.0)
        row = wait_for([second], ident, {"Seeding", "Completed"}, engine=second)
        self.assertEqual(row["progress"], 100.0)

    def test_a_torrent_finished_in_an_earlier_session_does_not_announce_itself_again(self):
        first = T.TorrentEngine(self.tmp / "again", LOCAL)
        ident = first.add(str(self.torrent), str(self.src.parent))
        # Downloaded earlier: pretend the finish was recorded in a previous session.
        wait_for([first], ident, {"Seeding", "Completed"}, engine=first)
        first._meta.setdefault(ident, {})["completed_on"] = int(time.time()) - 3600
        first._save_meta()
        first.shutdown(5.0)
        second = self.engine("again")
        wait_for([second], ident, {"Seeding", "Completed"}, engine=second)
        time.sleep(1.5)
        self.assertFalse([e for e in second.events() if e["type"] == "finished"])

    def test_incomplete_folder_is_used_then_files_move_to_the_save_folder(self):
        seed, _sid = self.seeder()
        incomplete = self.tmp / "partial"
        leech = self.engine("leech", incomplete_path=str(incomplete))
        final = self.tmp / "final"
        ident = leech.add(str(self.torrent), str(final))
        # The same folder can be spelled two ways (Windows short names RUNNER~1 / runneradmin, macOS /var and
        # /private/var), so compare the folders themselves, not the text.
        self.assertTrue(incomplete.is_dir())
        self.assertTrue(os.path.samefile(leech._meta[ident]["incomplete"], incomplete))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        wait_for([leech, seed], ident, {"Seeding", "Completed"}, engine=leech)
        deadline = time.time() + 15
        while time.time() < deadline and not (final / "share" / "a.bin").exists():
            time.sleep(0.2)
        self.assertEqual(leech._meta[ident]["incomplete"], "")
        got = read_when_flushed(final / "share" / "a.bin", self.payload)
        self.assertEqual(got, self.payload)


sys.path.insert(0, str(Path(__file__).resolve().parent))


from core.system.integration import ApiBackend, ApiService  # noqa: E402

TOKEN = "t" * 32


HEADERS = {"host": "127.0.0.1:8765", "authorization": f"Bearer {TOKEN}"}


LOCAL_torrent_api = dict(
    dht=False, lsd=False, upnp=False, natpmp=False, use_ipv6=False, network_interface="127.0.0.1", listen_port=0
)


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
        self.hub = T.TorrentHub(self.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(self.tmp / "dl")})
        self.addCleanup(self.hub.shutdown)
        self.backend = Backend(self.hub)
        self.svc = ApiService(self.backend, TOKEN)

    def call(self, method, path, body=None):
        code, data = self.svc.handle(
            method, "/v1" + path, HEADERS, json.dumps(body).encode() if body is not None else b""
        )
        return code, data

    def test_add_list_detail_and_remove(self):
        code, data = self.call(
            "POST",
            "/torrents",
            {"sources": [str(self.torrent)], "paused": True, "label": "docs", "file_priorities": [4, 0]},
        )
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
        self.assertEqual(
            self.call("POST", base + "trackers", {"mode": "add", "urls": ["http://127.0.0.1:9/a"]})[0], 200
        )
        self.assertEqual(self.call("POST", base + "queue", {"where": "top"})[0], 200)
        self.assertIn(ident, self.call("POST", base + "magnet")[1]["magnet"])
        self.assertEqual(self.call("POST", base + "recheck")[0], 200)

    def test_bad_requests_are_clear_errors(self):
        ident = self.call("POST", "/torrents", {"source": str(self.torrent), "paused": True})[1]["items"][0]["id"]
        self.assertEqual(self.call("POST", "/torrents", {"sources": []})[0], 400)
        self.assertEqual(self.call("POST", "/torrents", {"sources": [1]})[0], 400)
        self.assertEqual(
            self.call("POST", "/torrents", {"sources": [str(self.torrent)] * 2, "file_priorities": [4, 4]})[0], 400
        )
        code, data = self.call("POST", "/torrents", {"sources": ["magnet:?dn=bad"]})
        self.assertEqual(data["items"][0]["status"], "Rejected")
        self.assertEqual(self.call("POST", f"/torrents/{ident}/explode")[0], 400)
        self.assertEqual(self.call("POST", f"/torrents/{ident}/files", {"priorities": {"9": "skip"}})[0], 400)
        self.assertEqual(self.call("POST", f"/torrents/{ident}/trackers", {"mode": "add", "urls": ["ftp://x"]})[0], 400)
        self.assertEqual(self.call("GET", "/torrents/" + "0" * 40)[0], 400)  # not in the list
        self.assertEqual(self.call("GET", "/torrents/nonsense")[0], 404)

    def test_magnet_and_torrent_links_sent_to_downloads_are_routed_here(self):
        code, data = self.call("POST", "/downloads", {"urls": [self.info["magnet"]]})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["items"][0]["kind"], "torrent")
        self.assertEqual(self.backend.added, [])  # nothing went to yt-dlp
        code, data = self.call("POST", "/downloads", {"urls": [self.info["magnet"], "https://example.com/video"]})
        self.assertEqual(code, 200, data)
        self.assertEqual(self.backend.added, [["https://example.com/video"]])
        self.assertIn("torrent", {i.get("kind") for i in data["items"]})

    def test_settings_round_trip_and_apply(self):
        self.call("POST", "/torrents", {"source": str(self.torrent), "paused": True})
        code, data = self.call("PUT", "/torrents/settings", {"settings": {"download_limit": 321, "listen_port": 70000}})
        self.assertEqual(code, 200)
        self.assertEqual(data["settings"]["download_limit"], 321)
        self.assertEqual(data["settings"]["listen_port"], 65535)  # clamped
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
        from core.system import integration

        args = integration.build_parser().parse_args(args_list)
        hub = T.TorrentHub(self.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(self.tmp / "dl")})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):  # the command-line messages are expected output
            code = integration.run_torrents_cli([source], str(self.tmp / "share_out"), args, hub=hub)
        self.cli_stderr = err.getvalue()
        return code

    def test_a_torrent_with_data_already_in_place_finishes_and_exits_zero(self):
        # The "download" folder already holds the files, so the torrent checks them and completes at once.
        (self.tmp / "share_out").mkdir()
        shutil.copytree(self.tmp / "share", self.tmp / "share_out" / "share")
        code = self.run_cli(["--quiet", "--timeout", "30"], str(self.torrent))
        self.assertEqual(code, 0)

    def test_a_torrent_that_cannot_finish_times_out_with_code_three(self):
        code = self.run_cli(["--quiet", "--timeout", "2"], str(self.torrent))
        self.assertEqual(code, 3)
        self.assertIn("timeout reached", self.cli_stderr)

    def test_a_bad_source_fails_with_code_one(self):
        self.assertEqual(self.run_cli(["--quiet"], "magnet:?dn=bad"), 1)
        self.assertIn("not valid", self.cli_stderr)

    def test_arguments_are_recognised(self):
        from core.system import integration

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


from unittest.mock import patch

import _testkit  # noqa: E402
from main_patch import main_patch

_testkit.install_quiet_qt_handler()


from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox, QSplitter  # noqa: E402

from ui.pages import torrents as ui  # noqa: E402
from ui.toolkit import kit  # noqa: E402


def dispose(test, widget):
    """Close and delete a top-level widget when the test ends, so none are left for interpreter shutdown to destroy."""

    def _go():
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(None, 0)
        QApplication.processEvents()

    test.addCleanup(_go)
    return widget


def _setup_torrents_ui():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(kit.build_stylesheet("light"))
    kit.set_theme("light")


class SettingsDialogTests(unittest.TestCase):
    def test_every_setting_has_a_label_and_a_tab(self):
        keys = {row[0] for row in T.SETTINGS_TABLE}
        self.assertEqual(keys, set(ui.SETTING_UI), "settings table and dialog labels are out of step")
        for key, (tab, label, _tip, _suffix) in ui.SETTING_UI.items():
            self.assertIn(tab, ui.TAB_ORDER, key)
            self.assertTrue(label, key)

    def test_unchanged_dialog_returns_the_same_settings(self):
        initial = T.normalize_settings(
            {
                "save_path": "C:/dl",
                "download_limit": 250,
                "encryption": "require",
                "extra_trackers": "udp://a/announce\nudp://b/announce",
                "proxy_type": "socks5",
                "ratio_limit": 1.5,
                "alt_speed_days": "weekdays",
                "alt_speed_start": "08:00",
            }
        )
        dlg = dispose(self, ui.TorrentSettingsDialog(initial))
        self.assertEqual(dlg.values(), initial)

    def test_edits_come_back_clamped_and_restore_defaults_keeps_the_save_folder(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({"save_path": "D:/keep"}))
        dlg._widgets["listen_port"].setValue(7000)
        dlg._widgets["dht"].setChecked(False)
        dlg._widgets["encryption"].setCurrentIndex(dlg._widgets["encryption"].findData("disable"))
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["encryption"]), (7000, False, "disable"))
        dlg._restore_defaults()
        values = dlg.values()
        self.assertEqual((values["listen_port"], values["dht"], values["save_path"]), (6881, True, "D:/keep"))

    def test_every_control_has_an_accessible_name(self):
        dlg = dispose(self, ui.TorrentSettingsDialog({}))
        self.assertEqual([k for k, w in dlg._widgets.items() if not w.accessibleName()], [])


class PageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        src = self.tmp / "share"
        src.mkdir()
        (src / "one.bin").write_bytes(os.urandom(300_000))
        (src / "two.bin").write_bytes(os.urandom(100_000))
        self.torrent = self.tmp / "t.torrent"
        self.info = T.create_torrent(str(src), str(self.torrent))
        self.hub = T.TorrentHub(self.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(self.tmp / "dl")})
        self.page = ui.TorrentsPage(self.hub, lambda: str(self.tmp / "dl"))
        self.page.show()
        self.addCleanup(self.hub.shutdown)
        self.addCleanup(self.page.timer.stop)
        dispose(self, self.page)
        warn = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        warn.start()
        self.addCleanup(warn.stop)

    def add(self, **kw):
        ids = self.page.add_sources([str(self.torrent)], paused=True, **kw)
        self.assertEqual(ids, [self.info["info_hash"]])
        return ids[0]

    def select(self, row=0):
        self.page.table.selectRow(row)
        QApplication.processEvents()

    def test_the_details_divider_resizes_smoothly_and_never_collapses(self):
        self.page.resize(1000, 700)
        self.page.show()
        QApplication.processEvents()
        split = self.page.findChild(QSplitter, "torrentSplit")
        self.assertFalse(split.childrenCollapsible())
        for position in (0, 100, 250, 400, 690):
            split.moveSplitter(position, 1)
            top, bottom = split.sizes()
            self.assertGreaterEqual(top, 100)
            self.assertGreaterEqual(bottom, 100)
        split.moveSplitter(250, 1)
        self.assertAlmostEqual(split.sizes()[0], 250, delta=2)

    def test_filter_chips_drive_the_filter_and_follow_it(self):
        self.add(label="docs")
        self.page.filter_chips.setValue("Seeding")
        self.assertEqual(self.page.filter_combo.currentData(), "Seeding")
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Paused"))
        self.assertEqual(self.page.filter_chips.value(), "Paused")
        self.assertFalse(self.page.table.isRowHidden(0))

    def test_added_torrent_shows_in_the_list_and_filters(self):
        self.add(label="docs")
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 11).text(), "docs")
        self.assertEqual(self.page.table.item(0, 4).text(), "Paused")
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Seeding"))
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.filter_combo.setCurrentIndex(self.page.filter_combo.findData("Paused"))
        self.assertFalse(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("nomatch")
        self.assertTrue(self.page.table.isRowHidden(0))
        self.page.search_edit.setText("")
        self.assertFalse(self.page.table.isRowHidden(0))

    def test_choosing_files_for_a_magnet_applies_the_choice_and_starts_it(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True  # what add(choose_files=True) leaves once the list arrived
        engine._meta[ident]["start_paused"] = False
        shown = {}

        def fake_exec(dialog):
            shown["files"] = sorted(dialog._leaves)
            two = next(i for i, leaf in dialog._leaves.items() if leaf.text(0) == "two.bin")
            dialog._leaves[two].setCheckState(0, Qt.Unchecked)
            return QDialog.Accepted

        with patch.object(ui.ChooseFilesDialog, "exec", fake_exec):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(len(shown["files"]), 2)
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in engine.detail(ident)["files"]}
        self.assertEqual(files["two.bin"]["priority_name"], "skip")
        self.assertEqual(files["one.bin"]["priority_name"], "normal")
        self.assertNotIn("await_files", engine._meta[ident])
        self.assertFalse(next(t for t in engine.torrents() if t["id"] == ident)["awaiting_files"])

    def test_cancelling_the_file_choice_removes_the_torrent(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True

        def remove_it(dialog):  # Esc only defers; the explicit remove button removes
            dialog.remove_requested = True
            return QDialog.Rejected

        with patch.object(ui.ChooseFilesDialog, "exec", remove_it):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(engine.ids(), [])

    def test_escaping_the_file_choice_keeps_the_torrent_for_later(self):
        ident = self.add()
        engine = self.page.engine()
        engine._meta[ident]["await_files"] = True
        with patch.object(ui.ChooseFilesDialog, "exec", lambda dialog: QDialog.Rejected):
            self.page.refresh()
            QApplication.processEvents()
        self.assertEqual(engine.ids(), [ident])

    def test_the_choose_files_dialog_needs_at_least_one_file(self):
        files = [{"index": 0, "path": "a/x.bin", "size": 10}, {"index": 1, "path": "a/y.bin", "size": 20}]
        dlg = dispose(self, ui.ChooseFilesDialog("t", files))
        self.assertTrue(dlg.buttons.button(QDialogButtonBox.Ok).isEnabled())
        dlg.set_all(False)
        self.assertFalse(dlg.buttons.button(QDialogButtonBox.Ok).isEnabled())
        self.assertEqual(dlg.priorities(), {0: 0, 1: 0})
        dlg._leaves[1].setCheckState(0, Qt.Checked)
        self.assertEqual(dlg.priorities(), {0: 0, 1: 4})

    def test_choose_files_menu_changes_an_existing_torrent(self):
        ident = self.add()
        self.select()
        seen = {}

        def fake_exec(dialog):
            seen["checked"] = sorted(i for i, leaf in dialog._leaves.items() if leaf.checkState(0) == Qt.Checked)
            seen["folder_size"] = dialog.tree.topLevelItem(0).text(1)
            two = next(i for i, leaf in dialog._leaves.items() if leaf.text(0) == "two.bin")
            dialog._leaves[two].setCheckState(0, Qt.Unchecked)
            return QDialog.Accepted

        with patch.object(ui.ChooseFilesDialog, "exec", fake_exec):
            self.page._choose_files()
        self.assertEqual(len(seen["checked"]), 2)
        self.assertEqual(seen["folder_size"], "390.6 KB")  # the folder row adds up its files
        files = {f["path"].replace("\\", "/").split("/")[-1]: f for f in self.page.engine().detail(ident)["files"]}
        self.assertEqual(files["two.bin"]["priority_name"], "skip")

    def test_add_dialog_remembers_its_ticks(self):
        from PySide6.QtCore import QSettings

        QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(self.tmp / "prefs"))
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(self.tmp / "prefs"))
        first = dispose(self, ui.AddTorrentDialog(str(self.tmp)))
        first.sequential_check.setChecked(True)
        first.choose_check.setChecked(False)
        first.accept()
        second = dispose(self, ui.AddTorrentDialog(str(self.tmp)))
        self.assertTrue(second.sequential_check.isChecked())
        self.assertFalse(second.choose_check.isChecked())
        self.assertFalse(second.paused_check.isChecked())

    def test_chooser_filter_narrows_select_all_and_skip_patterns_start_unticked(self):
        files = [
            {"index": 0, "path": "G/Data/English.pak", "size": 10},
            {"index": 1, "path": "G/Data/French.pak", "size": 20},
            {"index": 2, "path": "G/setup.exe", "size": 5},
        ]
        dlg = dispose(self, ui.ChooseFilesDialog("g", files, skip_patterns="*.exe"))
        self.assertEqual(dlg.priorities(), {0: 4, 1: 4, 2: 0})
        dlg.set_all(False)
        dlg.filter_edit.setText("english")
        self.assertTrue(dlg._leaves[1].isHidden())
        dlg.set_all(True)
        self.assertEqual(dlg.priorities(), {0: 4, 1: 0, 2: 0})
        dlg.filter_edit.setText("")
        self.assertFalse(dlg._leaves[1].isHidden())

    def test_add_dialog_uses_the_label_folder_only_when_the_folder_was_left_alone(self):
        dlg = dispose(self, ui.AddTorrentDialog("C:/dl", None, None, "Games = D:/Games"))
        dlg.label_edit.setText("games")
        self.assertEqual(dlg.options()["folder"], "D:/Games")
        dlg.folder_edit.setText("E:/mine")
        self.assertEqual(dlg.options()["folder"], "E:/mine")

    def test_rss_check_adds_new_matching_torrents_from_a_background_thread(self):
        from core.net import rss

        path = self.tmp / "rss.json"
        rss.save_feeds(
            [
                {
                    "id": "f1",
                    "url": "https://f.example/rss",
                    "name": "Shows",
                    "label": "tv",
                    "include": "1080p",
                    "add_existing": True,
                }
            ],
            path,
        )
        added = []
        self.page.add_sources_later = lambda links, **kw: (
            added.append((links, {k: v for k, v in kw.items() if k != "done"})) or True
        )
        self.page.rss_check(True, fetch=lambda url: RSS_SAMPLE, path=path)
        deadline = time.time() + 10
        while self.page._rss_busy and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)
        self.assertEqual(added, [(["https://x.example/a.torrent"], {"label": "tv", "folder": ""})])
        self.assertTrue(rss.load_feeds(path)[0]["seen"])  # remembered, so it is not added again

    def test_rss_dialog_adds_edits_and_removes_feeds(self):
        from core.net import rss

        path = self.tmp / "dialog.json"
        dlg = dispose(self, ui.RssDialog(None, None, path))

        def accept_with(values):
            def fake_exec(editor):
                editor.url_edit.setText(values["url"])
                editor.name_edit.setText(values["name"])
                return QDialog.Accepted

            return patch.object(ui.FeedEditDialog, "exec", fake_exec)

        with accept_with({"url": "https://a.example/rss", "name": "A"}):
            dlg.add_feed()
        self.assertEqual([f["name"] for f in rss.load_feeds(path)], ["A"])
        dlg.table.selectRow(0)
        with accept_with({"url": "https://b.example/rss", "name": "B"}):
            dlg.edit_feed()
        self.assertEqual([f["url"] for f in rss.load_feeds(path)], ["https://b.example/rss"])
        dlg.remove_feed()
        self.assertEqual(rss.load_feeds(path), [])

    def test_finished_torrents_are_counted_in_the_statistics(self):
        calls = []
        self.page.record_stats = lambda *args: calls.append(args)
        ident = self.add()
        self.page.engine()._event("finished", ident, "x")
        self.page.refresh()
        self.assertEqual(len(calls), 1)
        success, size, seconds, site, fmt = calls[0]
        self.assertTrue(success)
        self.assertGreater(size, 0)
        self.assertEqual((site, fmt), ("BitTorrent", "Torrent"))

    def test_finished_torrents_go_to_history_and_buttons_follow_the_state(self):
        entries = []
        self.page.history_entry.connect(entries.append)
        ident = self.add()
        self.select()
        self.page.engine()._event("finished", ident, "x")
        self.page.refresh()
        self.assertEqual(len(entries), 1)
        self.assertEqual(
            (entries[0]["status"], entries[0]["format"], entries[0]["website"]), ("Completed", "Torrent", "BitTorrent")
        )
        flags = self.page._action_flags
        fake = lambda **kw: dict({"id": "a", "paused": False, "is_finished": True, "state": "Seeding"}, **kw)  # noqa: E731
        self.page._row_info = {
            "a": fake(),
            "b": fake(id="b", paused=True, state="Completed"),
            "c": fake(id="c", is_finished=False, state="Downloading"),
        }
        self.assertEqual(
            flags(["b"]),
            {"resume": True, "pause": False, "stopseed": False, "force": True, "retry": False, "finished": True},
        )  # stopped: only Resume
        self.assertEqual(
            flags(["a"]),
            {"resume": False, "pause": True, "stopseed": True, "force": False, "retry": False, "finished": True},
        )  # seeding
        self.assertEqual(
            flags(["c"]),
            {"resume": False, "pause": True, "stopseed": False, "force": False, "retry": False, "finished": False},
        )  # downloading

    def test_status_counts_completed_and_retry_and_backfill_work(self):
        ident = self.add()
        self.select()
        self.page.refresh()
        self.page._row_info[ident]["state"] = "Completed"
        self.page._refresh_status(self.page.engine())
        self.assertIn("1 completed", self.page.status_label.text())
        entries, shown = [], []
        self.page.history_entry.connect(entries.append)
        self.page.show_in_history.connect(shown.append)
        self.page._row_info[ident].update(is_finished=True)
        self.page._add_selected_to_history()
        self.page._show_in_history()
        self.assertEqual(len(entries), 1)
        self.assertEqual(shown, [self.page._row_info[ident]["name"]])
        self.page._row_info[ident].update(state="Error")
        self.assertTrue(self.page._action_flags([ident])["retry"])
        self.page._retry()  # must not raise on a paused torrent
        self.assertFalse(next(x for x in self.hub.engine().torrents() if x["id"] == ident)["paused"])

    def test_filling_the_detail_tables_twice_makes_no_qt_warnings(self):
        from PySide6.QtCore import qInstallMessageHandler

        seen = []
        qInstallMessageHandler(lambda mode, ctx, msg: seen.append(msg))
        try:
            tr = [{"url": "udp://t", "tier": 0, "status": "ok", "seeds": 1, "peers": 2, "message": ""}]
            pe = [
                {
                    "address": "1.2.3.4",
                    "client": "c",
                    "progress": 50,
                    "down_rate": 0,
                    "up_rate": 0,
                    "connection": "",
                    "flags": "",
                    "country": "",
                }
            ]
            for _ in range(2):
                self.page._fill_trackers(tr)
                self.page._fill_peers(pe)
        finally:
            qInstallMessageHandler(None)
        self.assertEqual([m for m in seen if "already owned" in m], [])

    def test_toolbar_has_one_primary_action_and_a_more_menu(self):
        visible = [k for k, b in self.page.buttons.items() if not b.isHidden()]
        self.assertEqual(visible, ["add", "resume", "pause", "remove"])
        self.assertEqual(self.page.buttons["add"].property("variant"), "accent")
        self.assertLessEqual(len(visible) + 1, 5)  # plus the More button
        names = [a.text() for a in self.page.more_btn.menu().actions() if a.text()]
        for text in ("Force start", "Stop seeding", "Recheck", "Create...", "Alt speed", "RSS...", "Settings..."):
            self.assertIn(text, names)

    def test_empty_list_shows_the_first_run_state(self):
        self.page.refresh()
        self.assertFalse(self.page.empty_state.isHidden())
        self.assertTrue(self.page.split.isHidden())
        self.assertFalse(self.page.empty_state.action_button.isHidden())
        self.assertFalse(self.page.open_file_btn.isHidden())
        self.add()
        self.page.refresh()
        self.assertTrue(self.page.empty_state.isHidden())
        self.assertFalse(self.page.split.isHidden())

    def test_selection_buttons_are_disabled_until_something_is_selected(self):
        self.add()
        self.page.refresh()
        self.page.table.clearSelection()
        self.page._update_actions()
        for key in ("resume", "pause", "force", "remove"):
            self.assertFalse(self.page.buttons[key].isEnabled(), key)
        self.select()
        self.assertTrue(self.page.buttons["remove"].isEnabled())

    def test_alt_speed_menu_entry_follows_the_button(self):
        self.page.buttons["alt"].setChecked(True)
        self.assertTrue(self.page.more_actions["alt"].isChecked())
        self.page.buttons["alt"].setChecked(False)
        self.assertFalse(self.page.more_actions["alt"].isChecked())

    def test_buttons_act_on_the_selected_torrent(self):
        ident = self.add()
        self.select()
        engine = self.hub.engine()
        row = lambda: next(t for t in engine.torrents() if t["id"] == ident)  # noqa: E731
        self.page.buttons["resume"].click()
        self.assertFalse(row()["paused"])
        self.page.buttons["pause"].click()
        self.assertTrue(row()["paused"])
        self.page.buttons["force"].click()
        self.assertTrue(row()["force_start"])
        self.page.buttons["recheck"].click()

    def test_general_tab_reads_cleanly(self):
        self.assertFalse(self.page.general_hint.isHidden())  # nothing selected yet
        self.assertTrue(self.page.general_body.isHidden())
        self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_hint.isHidden())
        g = self.page.general
        self.assertEqual(g["done"].text(), "0 B (0.0%)")  # not "Unknown"
        self.assertEqual(g["uploaded"].text(), "0 B")
        for key in ("comment", "error", "completed"):  # empty rows are hidden, not blank gaps
            caption, value = self.page._general_rows[key]
            self.assertTrue(caption.isHidden() and value.isHidden(), key)
        self.assertFalse(self.page._general_rows["added"][1].isHidden())
        self.assertEqual(self.page.general_progress.value(), 0)
        self.page.piece_bar.set_buckets([1.0, 0.5, 0.0])
        self.assertTrue(self.page.piece_bar.grab().toImage().pixelColor(2, 9).alpha() > 0)
        self.page.table.clearSelection()
        self.page._refresh_detail(force=True)
        self.assertTrue(self.page.general_body.isHidden())

    def test_details_fill_in_and_content_priorities_apply(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.assertEqual(self.page.general["hash"].text(), ident)
        self.assertEqual(self.page.files_tree.topLevelItemCount(), 2)
        self.page.files_tree.topLevelItem(1).setSelected(True)
        self.page.priority_combo.setCurrentIndex(self.page.priority_combo.findData("skip"))
        self.page._apply_priority()
        self.assertEqual(self.page.files_tree.topLevelItem(1).text(3), "skip")
        self.assertEqual(self.page.files_tree.topLevelItem(0).text(3), "normal")

    def test_options_tab_applies_limits_and_label(self):
        ident = self.add()
        self.select()
        self.page._refresh_detail(force=True)
        self.page.opt_down.setValue(120)
        self.page.opt_up.setValue(30)
        self.page.opt_label.setText("linux")
        self.page.opt_seq.setChecked(True)
        self.page.opt_ratio.setValue(2.0)
        self.page._apply_options()
        row = next(t for t in self.hub.engine().torrents() if t["id"] == ident)
        self.assertEqual(
            (row["download_limit"], row["upload_limit"], row["label"], row["sequential"], row["ratio_limit"]),
            (120 * 1024, 30 * 1024, "linux", True, 2.0),
        )

    def test_remove_asks_and_removes(self):
        self.add()
        self.select()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            self.page.remove_selected()
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(self.hub.engine().torrents(), [])

    def test_bad_source_is_reported_once_not_raised(self):
        self.assertEqual(self.page.add_sources(["magnet:?dn=bad", "nothing.torrent"]), [])

    def test_alt_speed_button_changes_the_limits(self):
        self.add()
        self.page.buttons["alt"].setChecked(True)
        self.page.buttons["alt"].click()  # click toggles checked back to False, then handler reads it
        self.page.buttons["alt"].setChecked(True)
        self.page._toggle_alt()
        self.assertTrue(self.hub.settings()["alt_speed_enabled"])
        self.assertTrue(self.hub.engine()._alt_active)

    def test_sorting_orders_numbers_as_numbers(self):
        a = ui._SortItem("10")
        b = ui._SortItem("9")
        a.setData(ui.SORT_ROLE, 10)
        b.setData(ui.SORT_ROLE, 9)
        self.assertTrue(b < a)

    def test_status_line_and_finish_signal(self):
        self.add()
        self.page.refresh()
        self.assertIn("DHT", self.page.status_label.text())

    def test_add_dialog_lists_files_and_returns_priorities(self):
        dlg = dispose(self, ui.AddTorrentDialog(str(self.tmp / "dl"), sources=[str(self.torrent)]))
        self.assertEqual(dlg.tree.topLevelItemCount(), 2)
        self.assertIsNone(dlg.file_priorities())  # everything wanted -> no list
        dlg.tree.topLevelItem(1).setCheckState(0, Qt.Unchecked)
        self.assertEqual(dlg.file_priorities(), [4, 0])
        dlg.sources_edit.setPlainText(str(self.torrent) + "\nmagnet:?xt=urn:btih:" + "a" * 40)
        dlg._refresh_timer.stop()
        dlg._refresh_files()  # the list refresh is debounced; run it now
        self.assertTrue(dlg.tree.isHidden())  # several sources: no per-file choice
        self.assertEqual(len(dlg.sources()), 2)
        dlg.sources_edit.setPlainText(str(self.torrent) + "\n" + str(self.torrent))
        self.assertEqual(len(dlg.sources()), 1)  # duplicates dropped

    def test_create_dialog_builds_a_torrent_and_can_seed_it(self):
        dlg = dispose(self, ui.CreateTorrentDialog())
        out = self.tmp / "made.torrent"
        got = []
        dlg.created.connect(lambda info, seed: got.append((info, seed)))
        dlg.path_edit.setText(str(self.tmp / "share"))
        dlg.version_combo.setCurrentIndex(dlg.version_combo.findData("v1"))
        with patch("ui.pages.torrents.QFileDialog.getSaveFileName", return_value=(str(out), "")):
            dlg._create()
            deadline = time.time() + 20
            while not got and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.05)
        self.assertTrue(got, dlg.status.text())
        self.assertTrue(out.exists())
        self.page._on_created(got[0][0], True)
        self.assertEqual(len(self.hub.engine().torrents()), 1)


class MainWindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui import main

        kit.ButtonEffects.install(QApplication.instance())
        kit.install_menu_style(QApplication.instance())
        cls.tmp = Path(tempfile.mkdtemp())
        cls.hub = T.TorrentHub(cls.tmp / "eng", {**LOCAL_torrent_api, "save_path": str(cls.tmp / "dl")})
        cls.patchers = [
            patch("ui.queue_view.lists_history.save_history", return_value=True),
            main_patch("load_settings", return_value={}),
            main_patch("save_settings", return_value=True),
            main_patch("backup_config", return_value=None),
            patch("core.downloads.state_store.save_queue_state", return_value=True),
            patch("core.downloads.torrent.hub", return_value=cls.hub),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in cls.patchers:
            p.start()
        cls.win = main.DownloaderWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win._force_exit = True
        for p in cls.patchers:
            p.stop()
        cls.win.close()
        cls.hub.shutdown()
        shutil.rmtree(cls.tmp, True)

    def test_a_finished_torrent_is_added_to_history_only_once(self):
        history = self.win.history_widget
        before = len(history.history)
        self.addCleanup(lambda: setattr(history, "history", [e for e in history.history if e.get("title") != "Dup"]))
        entry = {"title": "Dup", "folder": "/x", "format": "Torrent", "status": "Completed", "website": "BitTorrent"}
        self.win._add_torrent_history(dict(entry))
        self.win._add_torrent_history(dict(entry))
        self.assertEqual(len(self.win.history_widget.history), before + 1)
        self.win._show_torrent_in_history("Dup")
        self.assertEqual(self.win.history_widget.search_edit.text(), "Dup")

    def test_torrents_has_its_own_page_in_the_rail(self):
        self.assertIn("torrents", self.win._nav_rows)
        self.win._show_page("torrents")
        self.assertIs(self.win.pages.currentWidget(), self.win.torrents_page)
        self.win._show_page("download")

    def test_pasted_magnet_links_offer_the_torrents_page_and_make_no_video_card(self):
        magnet = "magnet:?xt=urn:btih:" + "ab" * 20 + "&dn=Example"
        link = "https://x.test/files/a.torrent"
        self.win.url_text.setPlainText(magnet + "\n" + link)
        self.win._scan_urls()  # no video link here, so nothing is fetched from the network
        self.assertFalse(self.win._torrent_links_btn.isHidden())
        self.assertIn("2", self.win._torrent_links_btn.text())
        self.assertNotIn(magnet, self.win.video_tabs)
        self.assertNotIn(link, self.win.video_tabs)  # a .torrent link is not a file-download card
        self.win.url_text.setPlainText("")
        self.win._scan_urls()
        self.assertTrue(self.win._torrent_links_btn.isHidden())

    def test_sending_links_adds_them_and_clears_them_from_the_box(self):
        magnet = "magnet:?xt=urn:btih:" + "cd" * 20 + "&dn=Other"
        self.win.url_text.setPlainText(magnet)
        self.win._scan_urls()
        with patch.object(
            self.win.torrents_page,
            "add_dialog",
            side_effect=lambda links: bool(self.win.torrents_page.add_sources(links, paused=True)),
        ):
            self.win._send_torrent_links()
        self.assertEqual(self.win.url_text.toPlainText().strip(), "")
        self.assertEqual([t["id"] for t in self.hub.engine().torrents()], ["cd" * 20])


class LinkExtractionTests(unittest.TestCase):
    def test_links_in_pasted_text(self):
        text = (
            "see magnet:?xt=urn:btih:" + "a" * 40 + "&dn=x, and https://x.test/a.torrent?z=1.\n"
            "also https://x.test/video.mp4 and (https://y.test/b.torrent)"
        )
        links = T.torrent_links_from_text(text)
        self.assertEqual(len(links), 3)
        self.assertTrue(links[0].startswith("magnet:?xt=urn:btih:"))
        self.assertIn("https://x.test/a.torrent?z=1", links)
        self.assertIn("https://y.test/b.torrent", links)
        self.assertEqual(T.torrent_links_from_text("nothing here"), [])


def setUpModule():
    _setup_torrents_ui()


if __name__ == "__main__":
    unittest.main()
