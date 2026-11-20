"""BitTorrent engine: settings, block lists, torrent creation, a real loopback transfer, controls and fast-resume."""
import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from core import torrent as T  # noqa: E402

LOCAL = dict(dht=False, lsd=False, upnp=False, natpmp=False, use_ipv6=False, network_interface="127.0.0.1",
             listen_port=0, resume_save_seconds=10)


def wait_for(engine_list, ident, states, timeout=30.0, engine=None):
    deadline = time.time() + timeout
    row = {}
    while time.time() < deadline:
        for e in engine_list:
            e.tick()
        row = next((t for t in (engine or engine_list[0]).torrents() if t["id"] == ident), {})
        if row.get("state") in states:
            return row
        time.sleep(0.1)
    raise AssertionError(f"timed out; last row: {row}")


class SettingsTests(unittest.TestCase):
    def test_defaults_and_clamping(self):
        s = T.normalize_settings({"listen_port": 99999, "download_limit": -5, "encryption": "nonsense",
                                  "ratio_limit": "abc", "dht": "off", "alt_speed_start": "25:99", "unknown": 1})
        self.assertEqual(s["listen_port"], 65535)
        self.assertEqual(s["download_limit"], 0)
        self.assertEqual(s["encryption"], "prefer")
        self.assertEqual(s["ratio_limit"], 2.0)
        self.assertIs(s["dht"], False)
        self.assertEqual(s["alt_speed_start"], "")
        self.assertNotIn("unknown", s)
        self.assertEqual(T.normalize_settings(None), T.DEFAULTS)
        self.assertEqual(T.normalize_settings(s), s)            # idempotent

    def test_mapping_to_libtorrent_units(self):
        pack = T.to_libtorrent({"download_limit": 100, "upload_limit": 20, "encryption": "require",
                                "proxy_type": "socks5", "listen_port": 7000, "use_ipv6": False,
                                "max_connections": 0, "network_interface": ""})
        self.assertEqual(pack["download_rate_limit"], 100 * 1024)
        self.assertEqual(pack["upload_rate_limit"], 20 * 1024)
        self.assertEqual(pack["out_enc_policy"], 0)             # forced
        self.assertEqual(pack["proxy_type"], 2)
        self.assertEqual(pack["listen_interfaces"], "0.0.0.0:7000")
        self.assertGreater(pack["connections_limit"], 1000)     # 0 means unlimited

    def test_alternative_speed_uses_the_alt_limits_and_the_schedule(self):
        pack = T.to_libtorrent({"download_limit": 100, "alt_download_limit": 7, "alt_speed_enabled": True})
        self.assertEqual(pack["download_rate_limit"], 7 * 1024)
        sched = {"alt_speed_schedule": True, "alt_speed_days": "weekdays", "alt_speed_start": "08:00", "alt_speed_end": "17:00"}
        self.assertTrue(T.effective_alt_speed(sched, datetime(2026, 11, 18, 9, 0)))      # a Wednesday
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 18, 18, 0)))
        self.assertFalse(T.effective_alt_speed(sched, datetime(2026, 11, 21, 9, 0)))     # a Saturday


class IpFilterTests(unittest.TestCase):
    def test_formats(self):
        text = "# comment\n1.2.3.4-1.2.3.9\n001.002.003.000 - 001.002.003.255 , 000 , Name\nSome Name:5.5.5.0-5.5.5.255\n10.0.0.0/24\n9.9.9.9\nnot an address\n"
        self.assertEqual(T.parse_ip_filter(text), [
            ("1.2.3.4", "1.2.3.9"), ("1.2.3.0", "1.2.3.255"), ("5.5.5.0", "5.5.5.255"),
            ("10.0.0.0", "10.0.0.255"), ("9.9.9.9", "9.9.9.9")])

    def test_reversed_range_is_dropped(self):
        self.assertEqual(T.parse_ip_filter("9.9.9.9-1.1.1.1"), [])


class MagnetTests(unittest.TestCase):
    def test_info_hash_extraction(self):
        h = "ab" * 20
        self.assertEqual(T.magnet_info_hash(f"magnet:?xt=urn:btih:{h.upper()}&dn=x"), h)
        self.assertEqual(T.magnet_info_hash("magnet:?dn=x"), "")
        self.assertTrue(T.is_magnet(" MAGNET:?xt=urn:btih:" + h))
        self.assertFalse(T.is_magnet("https://example.com/a.torrent"))


@unittest.skipUnless(T.available(), "libtorrent is not installed")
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
        self.info = T.create_torrent(str(self.src), str(self.torrent), comment="test", trackers=["http://127.0.0.1:9/announce"])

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
        (self.src / "c.bin").write_bytes(os.urandom(70_001))          # sizes that do not fill a piece force padding
        T.create_torrent(str(self.src), str(out), version="hybrid")
        e = self.engine("h")
        ident = e.add(str(out), str(self.tmp / "dl"), paused=True, file_priorities=[4, 0, 7])
        files = e.detail(ident)["files"]
        self.assertEqual([f["path"].split("/")[-1].split("\\")[-1] for f in files], ["a.bin", "b.bin", "c.bin"])
        self.assertEqual([f["priority_name"] for f in files], ["normal", "skip", "max"])
        with self.assertRaises(T.TorrentError):
            T.create_torrent(str(self.src), str(self.tmp / "x.torrent"), version="v3")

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
        got = (self.tmp / "dl" / "share" / "a.bin").read_bytes()
        self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(self.payload).hexdigest())
        self.assertTrue(any(e["type"] == "finished" for e in leech.events()))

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
        self.assertEqual(e.add(str(self.torrent), str(self.tmp / "dl")), ident)        # duplicate: same id, no second copy
        self.assertEqual(len(e.torrents()), 1)

    def test_tracker_editing_and_peer_validation(self):
        e = self.engine("t")
        ident = e.add(str(self.torrent), str(self.tmp / "dl"), paused=True)
        e.add_trackers(ident, ["udp://127.0.0.1:9/announce", "http://127.0.0.1:9/announce"])
        urls = [t["url"] for t in e.detail(ident)["trackers"]]
        self.assertIn("udp://127.0.0.1:9/announce", urls)
        self.assertEqual(urls.count("http://127.0.0.1:9/announce"), 1)       # already there: not added twice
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
        self.assertIn(next(t for t in e.torrents() if t["id"] == ident)["state"], ("Getting info", "Stalled", "Queued", "Checking"))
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

    def test_seeding_limit_pauses_a_finished_torrent(self):
        e = self.engine("lim", ratio_limit_enabled=True, ratio_limit=0.0)
        ident = e.add(str(self.torrent), str(self.src.parent))
        row = wait_for([e], ident, {"Paused"}, timeout=30.0, engine=e)
        self.assertEqual(row["state"], "Paused")
        self.assertTrue(any(ev["type"] == "limit_pause" for ev in e.events()))

    def test_stop_when_complete_stops_downloads_but_not_pure_seeds(self):
        seed, _ = self.seeder()
        leech = self.engine("leech", stop_when_complete=True)
        ident = leech.add(str(self.torrent), str(self.tmp / "dl"))
        leech.add_peer(ident, "127.0.0.1", seed.global_status()["listen_port"])
        row = wait_for([leech, seed], ident, {"Paused"}, timeout=40.0, engine=leech)
        self.assertEqual(row["progress"], 100.0)
        self.assertTrue(any(ev["type"] == "limit_pause" and "Finished" in str(ev) for ev in leech.events()))
        # a torrent that was only ever seeded is left alone
        solo = self.engine("solo", stop_when_complete=True)
        sid = solo.add(str(self.torrent), str(self.src.parent))
        wait_for([solo], sid, {"Seeding", "Completed"}, engine=solo)
        time.sleep(2.5)
        self.assertNotEqual(next(t for t in solo.torrents() if t["id"] == sid)["state"], "Paused")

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


if __name__ == "__main__":
    unittest.main()
