"""Tests for the Qt Quick interface: bridges, QML loading, navigation, accessibility."""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
_SRC = os.path.join(os.path.dirname(__file__), "..", "src")
for _p in (os.path.join(_SRC, "ui"), _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from bridge.accessibility_bridge import AccessibilityBridge
from bridge.theme_bridge import ThemeBridge

APP = QApplication.instance() or QApplication([])


class AccessibilityBridgeTests(unittest.TestCase):
    def test_follows_os_by_default(self):
        b = AccessibilityBridge("auto", motion_probe=lambda: True, contrast_probe=lambda: False)
        self.assertTrue(b.reducedMotion)
        self.assertTrue(b.osReducedMotion)
        self.assertFalse(b.highContrast)

    def test_user_preference_overrides_without_touching_os_fact(self):
        b = AccessibilityBridge("auto", motion_probe=lambda: True, contrast_probe=lambda: False)
        seen = []
        b.changed.connect(lambda: seen.append(1))
        b.setMotionMode("off")
        self.assertFalse(b.reducedMotion)
        self.assertTrue(b.osReducedMotion)          # the OS setting is reported, never overwritten
        b.setMotionMode("on")
        self.assertTrue(b.reducedMotion)
        b.setMotionMode("bogus")
        self.assertEqual(b.motionMode, "on")
        self.assertEqual(len(seen), 2)

    def test_refresh_notices_os_change(self):
        state = {"m": False}
        b = AccessibilityBridge("auto", motion_probe=lambda: state["m"], contrast_probe=lambda: False)
        seen = []
        b.changed.connect(lambda: seen.append(1))
        b.refresh()
        self.assertEqual(seen, [])
        state["m"] = True
        b.refresh()
        self.assertTrue(b.reducedMotion)
        self.assertEqual(len(seen), 1)

    def test_real_detection_and_env_override(self):
        os.environ["MD_REDUCED_MOTION"] = "1"
        try:
            self.assertTrue(AccessibilityBridge("auto").reducedMotion)
        finally:
            del os.environ["MD_REDUCED_MOTION"]


class ThemeBridgeTests(unittest.TestCase):
    def test_palette_is_derived_from_seed(self):
        from bridge import palette
        b = ThemeBridge("dark")
        dark_bg = b.palette["background"]
        b.setTheme("light")
        self.assertNotEqual(b.palette["background"], dark_bg)
        self.assertFalse(b.dark)
        b.setTheme("dark")
        b.setContentSeed("#2E7D32")
        self.assertEqual(b.seedColor, "#2E7D32")
        self.assertNotEqual(b.palette["primary"], palette.derive_roles(palette.DEFAULT_SEED)["primary"])
        b.clearContentSeed()
        self.assertEqual(b.seedColor, palette.DEFAULT_SEED)
        b.setContentSeed("not a colour")          # ignored
        self.assertEqual(b.seedColor, palette.DEFAULT_SEED)

    def test_wavy_progress_defaults_off(self):
        b = ThemeBridge("dark")
        self.assertFalse(b.wavyProgress)
        b.setWavyProgress(True)
        self.assertTrue(b.wavyProgress)

    def test_profiles_control_effects(self):
        b = ThemeBridge("dark", "full")
        self.assertTrue(b.blurEnabled and b.shadowsEnabled and b.glowEnabled)
        b.setProfile("balanced")
        self.assertFalse(b.blurEnabled)
        self.assertTrue(b.shadowsEnabled)
        b.setProfile("reduced")
        self.assertFalse(b.shadowsEnabled or b.glowEnabled)
        b.setProfile("nope")
        self.assertEqual(b.profile, "reduced")

    def test_invalid_theme_and_tokens(self):
        b = ThemeBridge("purple")
        self.assertEqual(b.themeName, "dark")
        self.assertIn("xl", b.radius)
        self.assertIn("lg", b.spacing)


class QmlShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from bridge.qml_app import QmlApp
        from application.queue_service import QueueService
        from core.queue_manager import QueueManager
        cls.manager = QueueManager()
        cls.manager._try_start_next = lambda: None      # never touch the network in tests
        cls.service = QueueService(cls.manager, os.path.join(os.path.dirname(__file__), "_dl_tmp"))
        from application.history_service import HistoryService
        cls.saved = []
        cls.history = HistoryService(lambda: [], lambda entries: cls.saved.append(len(entries)) or True)
        cls.qml = QmlApp("dark", "balanced", "off", poll_accessibility_ms=0, queue_service=cls.service,
                         history_service=cls.history,
                         accessibility=AccessibilityBridge("off", motion_probe=lambda: False,
                                                           contrast_probe=lambda: False))
        cls.loaded = cls.qml.load()
        APP.processEvents()

    def test_loads_without_qml_warnings(self):
        self.assertTrue(self.loaded, "\n".join(self.qml.warnings))
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))

    def _wait(self, ms=450):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_navigation_between_five_pages(self):
        window = self.qml.window
        window.setProperty("pageIndex", 0)
        for index in range(5):
            window.setProperty("pageIndex", index)
            self._wait(400)
            page = window.findChild(QObject, f"page{index}")
            self.assertIsNotNone(page, f"page{index} missing")
            self.assertGreater(page.property("opacity"), 0.5)
            for other in range(5):
                if other != index:
                    self.assertLess(window.findChild(QObject, f"page{other}").property("opacity"), 0.5)

    def test_settings_controls_drive_bridges(self):
        from PySide6.QtCore import QMetaObject
        window = self.qml.window
        window.setProperty("pageIndex", 4)
        self._wait(100)
        self.qml.theme.setTheme("light")
        self._wait(60)
        self.assertFalse(self.qml.theme.dark)
        choice = window.findChild(QObject, "themeChoice")
        self.assertEqual(choice.property("current"), "light")     # QML follows Python state
        self.qml.theme.setTheme("dark")
        self.qml.accessibility.setMotionMode("on")
        self._wait(60)
        self.assertEqual(window.findChild(QObject, "motionChoice").property("current"), "on")
        self.qml.accessibility.setMotionMode("off")

    def test_nav_indicator_follows_selection_and_sheet_recolours(self):
        window = self.qml.window
        window.setProperty("pageIndex", 2)
        self._wait(900)
        nav = window.findChild(QObject, "nav")
        self.assertIsNotNone(nav)
        self.assertEqual(nav.property("currentIndex"), 2)
        self.assertEqual(window.property("pageIndex"), 2)
        base = self.qml.theme.seedColor
        window.setProperty("sheetOpen", True)
        self._wait(500)
        self.assertNotEqual(self.qml.theme.seedColor, base)        # artwork-style recolour while open
        self.assertTrue(window.findChild(QObject, "sheet").property("visible"))
        window.setProperty("sheetOpen", False)
        self._wait(500)
        self.assertEqual(self.qml.theme.seedColor, base)
        window.setProperty("pageIndex", 0)

    def test_queue_page_and_dock_follow_python_queue(self):
        window = self.qml.window
        q = self.qml.queue
        self.assertFalse(q.hasNow)
        self.assertFalse(window.findChild(QObject, "dock").property("visible"))
        self.assertTrue(q.addUrl("https://example.com/watch?v=one", "video"))
        self._wait(150)
        self.assertEqual(q.model.rowCount(), 1)
        self.assertTrue(q.hasNow)
        self.assertEqual(q.queuedCount, 1)
        self._wait(200)
        self.assertTrue(window.findChild(QObject, "dock").property("visible"))
        self.assertFalse(q.addUrl("https://example.com/watch?v=one"))      # duplicate refused
        self.assertFalse(q.addUrl("not a link"))
        item_id = q.nowId
        self.manager.queue_items[item_id]["status"] = "Failed"
        self.manager.item_changed.emit(item_id)
        self._wait(150)
        self.assertFalse(q.hasNow)
        self.assertEqual(q.failedCount, 1)
        q.setFilter("failed")
        self.assertEqual(q.model.rowCount(), 1)
        q.setFilter("active")
        self.assertEqual(q.model.rowCount(), 0)
        q.setFilter("all")
        q.remove(item_id)
        self._wait(150)
        self.assertEqual(q.model.rowCount(), 0)

    def test_history_page_follows_finished_downloads(self):
        window = self.qml.window
        h = self.qml.history
        self.assertEqual(h.model.rowCount(), 0)
        self.manager.history_entry.emit({"title": "Finished clip", "website": "Example", "size": "12.0 MB",
                                         "format": "MP4", "status": "Completed", "url": "https://example.com/1",
                                         "file_path": None})
        self.manager.history_entry.emit({"title": "Broken one", "website": "Example", "size": "Failed",
                                         "format": "MP4", "status": "Failed", "url": "https://example.com/2"})
        self._wait(200)
        self.assertEqual(h.model.rowCount(), 2)
        self.assertEqual(h.totalCount, 2)
        h.setFilter("failed")
        self.assertEqual(h.model.rowCount(), 1)
        h.setFilter("all")
        h.setQuery("finished")
        self.assertEqual(h.model.rowCount(), 1)
        h.setQuery("")
        entry_id = h.model.data(h.model.index(0, 0), Qt.UserRole + 1)
        h.toggleFavorite(entry_id)
        self.assertEqual(h.favoriteCount, 1)
        h.setFilter("favorites")
        self.assertEqual(h.model.rowCount(), 1)
        h.setFilter("all")
        self._wait(700)                                     # debounced save
        self.assertTrue(self.saved and self.saved[-1] == 2)
        window.setProperty("pageIndex", 2)
        self._wait(500)
        self.assertGreater(window.findChild(QObject, "page2").property("opacity"), 0.5)
        h.remove(entry_id)
        self.assertEqual(h.totalCount, 1)
        window.setProperty("pageIndex", 0)

    def test_wavy_toggle_and_toast_exist(self):
        window = self.qml.window
        self.assertIsNotNone(window.findChild(QObject, "toast"))
        self.assertIsNotNone(window.findChild(QObject, "themeToggle"))
        self.qml.theme.setWavyProgress(True)
        self._wait(60)
        self.qml.theme.setWavyProgress(False)

    def test_theme_singleton_tracks_reduced_motion(self):
        from PySide6.QtQml import QQmlComponent
        engine = self.qml.engine
        comp = QQmlComponent(engine)
        from PySide6.QtCore import QUrl
        comp.setData(b'import QtQuick\nimport "theme"\nItem { property int d: Theme.durMedium; property bool r: Theme.reducedMotion }',
                     QUrl.fromLocalFile(str(self.qml.qml_dir / "t.qml")))
        obj = comp.create()
        self.assertIsNotNone(obj, comp.errorString())
        self.qml.accessibility.setMotionMode("off")
        self.assertEqual(obj.property("d"), 240)
        self.qml.accessibility.setMotionMode("on")
        self.assertEqual(obj.property("d"), 0)
        self.assertTrue(obj.property("r"))
        self.qml.accessibility.setMotionMode("off")


class PreferencesTests(unittest.TestCase):
    def test_saved_preferences_defaults(self):
        from unittest import mock
        from bridge import qml_app
        with mock.patch("core.persistence.load_settings", return_value={"theme": "light", "qml_effects": "full"}):
            self.assertEqual(qml_app._saved_preferences(), ("light", "full", "auto"))
        with mock.patch("core.persistence.load_settings", side_effect=OSError):
            self.assertEqual(qml_app._saved_preferences(), ("dark", "balanced", "auto"))


class QueueServiceTests(unittest.TestCase):
    def test_formatting_and_status_mapping(self):
        from application import queue_service as qs
        self.assertEqual(qs.status_key("Verifying"), "downloading")
        self.assertEqual(qs.status_key("Canceled"), "canceled")
        self.assertEqual(qs.status_key("???"), "queued")
        self.assertEqual(qs.format_speed(2_621_440), "2.5 MB/s")
        self.assertEqual(qs.format_speed(None), "")
        self.assertEqual(qs.format_eta(75), "1m 15s left")
        self.assertEqual(qs.format_eta(-1), "")
        self.assertEqual(qs.format_eta(7500), "2h 05m left")

    def test_row_and_options(self):
        from application import queue_service as qs
        row = qs.row_for("a", {"url": "https://www.example.com/x", "title": "T", "status": "Downloading",
                               "percentage": 150, "speed": 1024, "eta": 5, "website": "Unknown"})
        self.assertEqual(row["progress"], 1.0)
        self.assertEqual(row["site"], "example.com")
        self.assertEqual(row["filter"], "active")
        failed = qs.row_for("b", {"url": "u", "status": "Failed", "error": "boom\nmore"})
        self.assertEqual(failed["subtitle"], "boom")
        from pathlib import Path
        self.assertIn("FFmpegExtractAudio", str(qs.build_options("audio", Path("x"))))
        self.assertIn("720", qs.build_options("quick720", Path("x"))["format"])
        self.assertTrue(qs.looks_like_url("https://a.b/c"))
        self.assertFalse(qs.looks_like_url("ftp://a.b"))
        self.assertFalse(qs.looks_like_url("https://a b"))

    def test_service_actions_against_real_manager(self):
        import tempfile
        from application.queue_service import QueueService
        from core.queue_manager import QueueManager
        m = QueueManager()
        m._try_start_next = lambda: None
        svc = QueueService(m, tempfile.mkdtemp())
        result = svc.add_url("https://example.com/a")
        self.assertTrue(result["ok"])
        self.assertEqual(svc.summary()["queued"], 1)
        self.assertEqual(svc.summary()["now"]["itemId"], result["itemId"])
        m.queue_items[result["itemId"]]["status"] = "Failed"
        m.queue_items[result["itemId"]]["error"] = "boom"
        self.assertEqual(svc.summary()["failed"], 1)
        self.assertEqual(svc.summary()["now"], None)
        self.assertEqual(svc.remove(result["itemId"]), "")
        self.assertEqual(svc.rows(), [])
        self.assertNotEqual(svc.pause("missing"), None)      # never raises


def fake_video(url, cookies=None):
    formats = [{"format_id": "v1", "height": 1080, "vcodec": "avc1", "acodec": "none", "ext": "mp4", "filesize": 80_000_000},
               {"format_id": "v2", "height": 720, "vcodec": "vp9", "acodec": "none", "ext": "webm", "filesize": 40_000_000},
               {"format_id": "a1", "vcodec": "none", "acodec": "mp4a", "ext": "m4a", "abr": 128, "filesize": 4_000_000}]
    if "list" in url:
        entries = [{"id": f"id{i}", "title": f"Track {i}", "url": f"https://example.com/watch?v=id{i}", "duration": 100 + i}
                   for i in range(3)]
        return {"valid": True, "is_playlist": True, "url_type": "playlist", "playlist_count": 3, "entries": entries,
                "website": "Example", "video_id": None, "formats": formats, "audio_formats": [formats[2]],
                "subtitle_langs": [], "info": {"title": "My list", "uploader": "Me"}}
    if "bad" in url:
        return {"valid": False, "error": "Unsupported URL"}
    return {"valid": True, "is_playlist": False, "url_type": "video", "playlist_count": None, "entries": None,
            "website": "Example", "video_id": "vid1", "formats": formats, "audio_formats": [formats[2]],
            "subtitle_langs": ["en"], "info": {"title": "Nice clip", "uploader": "Chan", "duration": 125,
                                               "thumbnail": "https://example.com/t.jpg"}}


class AnalyzeFlowTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from application.analyze_service import AnalyzeService
        from application.download_options import PanelOptions
        from application.queue_service import QueueService
        from bridge.analyze_bridge import AnalyzeBridge
        from core.queue_manager import QueueManager
        self.manager = QueueManager()
        self.manager._try_start_next = lambda: None
        self.folder = tempfile.mkdtemp()
        self.history = []
        self.svc = QueueService(self.manager, self.folder, options_source=PanelOptions({"folder": self.folder}),
                                history_lookup=lambda: self.history)
        self.bridge = AnalyzeBridge(AnalyzeService(check=fake_video), self.svc)

    def _analyze(self, url):
        from PySide6.QtCore import QEventLoop, QTimer
        self.bridge.analyze(url)
        loop = QEventLoop()
        self.bridge.changed.connect(lambda: None if self.bridge.busy else loop.quit())
        QTimer.singleShot(3000, loop.quit)
        loop.exec()

    def test_summary_and_choices(self):
        self._analyze("https://example.com/watch?v=vid1")
        b = self.bridge
        self.assertTrue(b.ready)
        self.assertEqual((b.title, b.uploader, b.duration), ("Nice clip", "Chan", "2:05"))
        self.assertEqual([q["value"] for q in b.qualities], ["Best", "1080p", "720p"])
        self.assertIn("MP4", [c["value"] for c in b.containers if c["available"]])
        b.setQuality("720p")
        self.assertEqual(b.quality, "720p")
        b.setContainer("WebM")
        b.setQuality("1080p")                    # WebM has no 1080p stream here -> falls back
        self.assertEqual(b.container, "Auto")

    def test_bad_link_reports_error(self):
        self._analyze("https://example.com/bad")
        self.assertFalse(self.bridge.ready)
        self.assertEqual(self.bridge.error, "Unsupported URL")

    def test_add_single_with_choices_and_reservation(self):
        self._analyze("https://example.com/watch?v=vid1")
        b = self.bridge
        b.setQuality("720p")
        self.assertTrue(b.confirm("download"))
        item = list(self.manager.queue_items.values())[0]
        self.assertIn("height<=720", item["options"]["format"])
        self.assertEqual(item["title"], "Nice clip")
        self.assertEqual(item["video_id"], "vid1")
        self.assertFalse(b.ready)                # card resets after adding

    def test_duplicate_detection_and_actions(self):
        import os
        self.history.append({"status": "Completed", "video_id": "vid1", "url": "https://example.com/watch?v=vid1",
                             "date": "2026-11-03 10:00"})
        self._analyze("https://example.com/watch?v=vid1")
        b = self.bridge
        self.assertTrue(b.duplicate)
        self.assertIn("You already downloaded this on 3 Nov 2026.", b.duplicateText)
        self.assertFalse(b.confirm("skip"))
        self.assertEqual(self.manager.queue_items, {})
        self._analyze("https://example.com/watch?v=vid1")
        self.assertTrue(b.confirm("anyway"))
        self.assertEqual(len(self.manager.queue_items), 1)
        self._analyze("https://example.com/watch?v=vid1")           # now also queued
        self.assertIn("already in the queue", b.duplicateText)
        self.assertFalse(b.canOverwrite)

    def test_existing_file_offers_overwrite(self):
        import os
        open(os.path.join(self.folder, "Nice clip.mp4"), "wb").close()
        self._analyze("https://example.com/watch?v=vid1")
        b = self.bridge
        self.assertTrue(b.duplicate and b.canOverwrite)
        self.assertIn("already exists", b.duplicateText)
        self.assertTrue(b.confirm("overwrite"))
        item = list(self.manager.queue_items.values())[0]
        self.assertTrue(item["options"]["overwrites"])

    def test_playlist_selection_and_group(self):
        self.history.append({"status": "Completed", "video_id": "id1", "url": "x", "date": "2026-11-01 10:00"})
        self._analyze("https://example.com/playlist?list=1")
        b = self.bridge
        self.assertTrue(b.isPlaylist)
        self.assertEqual(b.playlistCount, 3)
        self.assertEqual(b.selectedCount, 2)               # the already-downloaded one starts unchecked
        b.selectAll(True)
        self.assertEqual(b.selectedCount, 3)
        b.toggleEntry(2)
        self.assertEqual(b.selectedCount, 2)
        self.assertTrue(b.confirm("download"))
        items = list(self.manager.queue_items.values())
        self.assertEqual(len(items), 2)
        self.assertEqual({i["group_title"] for i in items}, {"My list"})
        self.assertEqual(len({i["group_id"] for i in items}), 1)
        self.assertTrue(all("My list" in i["folder"] for i in items))

    def test_playlist_requires_selection(self):
        self._analyze("https://example.com/playlist?list=1")
        self.bridge.selectAll(False)
        seen = []
        self.bridge.message.connect(seen.append)
        self.assertFalse(self.bridge.confirm("download"))
        self.assertEqual(seen, ["Select at least one item."])

    def test_not_connected_is_safe(self):
        from bridge.analyze_bridge import AnalyzeBridge
        b = AnalyzeBridge(None, None)
        seen = []
        b.message.connect(seen.append)
        b.analyze("https://example.com/x")
        self.assertFalse(b.confirm())
        self.assertEqual(len(seen), 1)


class SettingsServiceTests(unittest.TestCase):
    def _svc(self, initial=None):
        from application.settings_service import SettingsService
        self.store = dict(initial or {})
        self.applied = []

        def save(d):
            self.store = dict(d)
            return True
        return SettingsService(lambda: dict(self.store), save, self.applied.append)

    def test_set_validates_saves_and_applies(self):
        svc = self._svc()
        self.assertTrue(svc.set("embed_metadata", True)["ok"])
        self.assertTrue(self.store["embed_metadata"])
        self.assertEqual(len(self.applied), 1)
        self.assertTrue(svc.values()["embed_metadata"])
        r = svc.set("max_concurrent_downloads", 99)                  # clamped like the classic window
        self.assertLessEqual(r["value"], 10)
        self.assertFalse(svc.set("max_concurrent_downloads", "abc")["ok"])
        self.assertFalse(svc.set("speed_limit", "Warp 9")["ok"])
        self.assertTrue(svc.set("speed_limit", "1 MB/s")["ok"])
        self.assertFalse(svc.set("not_a_key", 1)["ok"])
        self.assertEqual(self.store["speed_limit"], "1 MB/s")

    def test_bridge_roundtrip(self):
        from bridge.settings_bridge import SettingsBridge
        b = SettingsBridge(self._svc())
        seen = []
        b.changed.connect(lambda: seen.append(1))
        b.setValue("sponsorblock", True)
        self.assertTrue(b.values["sponsorblock"])
        self.assertEqual(len(seen), 1)
        b.setFolderUrl("file:///tmp/my_downloads")
        self.assertEqual(self.store["folder"], "/tmp/my_downloads")
        self.assertTrue(any(s["key"] == "speed_limit" and "Unlimited" in s["choices"] for s in b.specs))
        none = SettingsBridge(None)
        msgs = []
        none.message.connect(msgs.append)
        none.setValue("proxy", "x")
        self.assertEqual(len(msgs), 1)


class ToolsTests(unittest.TestCase):
    def _bridge(self, entries=None, fetch=None):
        import tempfile
        from application.history_service import HistoryService
        from bridge.tools_bridge import ToolsBridge
        self.subs_store = []
        hist = HistoryService(lambda: list(entries or []), lambda e: True)
        return hist, ToolsBridge(hist, None, None, load_subs=lambda: list(self.subs_store),
                                 save_subs=lambda s: self.subs_store.__setitem__(slice(None), s) or True, fetch=fetch)

    def _wait(self, ms=300):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_storage_summary(self):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.mp4")
        with open(p, "wb") as fh:
            fh.write(b"x" * 2048)
        hist, b = self._bridge([{"status": "Completed", "website": "Site", "file_path": p, "title": "A"},
                                {"status": "Completed", "website": "Site", "file_path": p + ".gone", "title": "B"}])
        b.refreshStorage()
        st = b.storage
        self.assertEqual(st["files"], 1)
        self.assertEqual(st["missing"], 1)
        self.assertEqual(st["total"], "2.0 KB")
        self.assertEqual(st["sites"][0]["name"], "Site")

    def test_export_and_import_roundtrip(self):
        import tempfile
        d = tempfile.mkdtemp()
        entries = [{"id": "1", "title": "One", "url": "https://e.com/1", "status": "Completed", "date": "2026-11-01 10:00", "website": "E"},
                   {"id": "2", "title": "Two", "url": "https://e.com/2", "status": "Completed", "date": "2026-11-02 10:00", "website": "E"}]
        hist, b = self._bridge(entries)
        for name in ("h.json", "h.html", "h.csv"):
            b.exportHistory(os.path.join(d, name))
            self.assertTrue(os.path.getsize(os.path.join(d, name)) > 20, name)
        hist2, b2 = self._bridge([])
        msgs = []
        b2.message.connect(msgs.append)
        b2.importHistory(os.path.join(d, "h.json"))
        self.assertEqual(len(hist2.entries), 2)
        b2.importHistory(os.path.join(d, "h.json"))                    # no duplicates the second time
        self.assertEqual(len(hist2.entries), 2)
        self.assertIn("Imported 0 entries, skipped 2", msgs[-1])
        b2.importHistory(os.path.join(d, "missing.json"))
        self.assertTrue(msgs[-1].startswith("Import failed"))

    def test_integrity_scan_reports_problems(self):
        import tempfile
        from application import tools_service as ts
        d = tempfile.mkdtemp()
        open(os.path.join(d, "good.mp4"), "wb").close()
        open(os.path.join(d, "bad.mp4"), "wb").close()
        fake = lambda folder, rec, abort, prog: {"results": [
            {"path": os.path.join(d, "good.mp4"), "size": 1, "status": "passed", "error": ""},
            {"path": os.path.join(d, "bad.mp4"), "size": 0, "status": "failed", "error": "empty file"}],
            "partial": [], "checked": 2, "aborted": False}
        out = ts.run_integrity(d, scan=fake)
        self.assertEqual((out["checked"], out["failed"]), (2, 1))
        self.assertEqual(out["failedFiles"][0]["name"], "bad.mp4")

    def test_subscriptions_lifecycle(self):
        feed = {"title": "Chan", "entries": [{"id": "a", "url": "https://e.com/a", "title": "A"},
                                              {"id": "b", "url": "https://e.com/b", "title": "B"}]}
        hist, b = self._bridge(fetch=lambda url, cookies: feed)
        msgs = []
        b.message.connect(msgs.append)
        self.assertFalse(b.addSubscription("nope"))
        self.assertTrue(b.addSubscription("https://e.com/c/chan"))
        self.assertFalse(b.addSubscription("https://e.com/c/chan"))
        sid = b.subscriptions[0]["id"]
        self.assertEqual(len(self.subs_store), 1)
        b.checkSubscription(sid)
        self._wait(600)
        row = b.subscriptions[0]
        self.assertEqual(row["name"], "Chan")
        self.assertEqual(row["error"], "")
        b.toggleSubscription(sid)
        self.assertFalse(b.subscriptions[0]["enabled"])
        b.removeSubscription(sid)
        self.assertEqual(b.subscriptions, [])
        self.assertEqual(self.subs_store, [])

    def test_failed_check_is_reported(self):
        def boom(url, cookies):
            raise RuntimeError("ERROR: HTTP 404")
        hist, b = self._bridge(fetch=boom)
        b.addSubscription("https://e.com/c/x")
        b.checkSubscription(b.subscriptions[0]["id"])
        self._wait(600)
        self.assertIn("HTTP 404", b.subscriptions[0]["error"])

    def test_queue_pending_items(self):
        import tempfile
        from application.queue_service import QueueService
        from bridge.tools_bridge import ToolsBridge
        from core import subscriptions as sc
        from core.queue_manager import QueueManager
        m = QueueManager()
        m._try_start_next = lambda: None
        q = QueueService(m, tempfile.mkdtemp())
        sub = sc.new_subscription("https://e.com/c/x")
        sub["pending"] = [{"id": "a", "url": "https://e.com/watch?v=a", "title": "A"}]
        store = [sub]
        b = ToolsBridge(None, None, q, load_subs=lambda: store, save_subs=lambda s: True)
        b.queuePending(sub["id"])
        self.assertEqual(len(m.queue_items), 1)
        self.assertEqual(b.subscriptions[0]["pending"], 0)


class PanelOptionsTests(unittest.TestCase):
    def _opts(self, **settings):
        import tempfile
        from application.download_options import PanelOptions
        base = {"folder": tempfile.mkdtemp()}
        base.update(settings)
        return PanelOptions(base)

    def test_uses_saved_settings_like_the_classic_window(self):
        po = self._opts(embed_metadata=True, download_thumb=True, sponsorblock=True,
                        proxy="http://127.0.0.1:8080", container="MP4")
        built = po.build("https://www.example.com/v", "video")
        o = built["options"]
        self.assertEqual(o["proxy"], "http://127.0.0.1:8080")
        self.assertTrue(o["writethumbnail"])
        keys = [pp["key"] for pp in o["postprocessors"]]
        for k in ("FFmpegVideoRemuxer", "FFmpegMetadata", "SponsorBlock", "ModifyChapters"):
            self.assertIn(k, keys)
        self.assertEqual(built["website"], "Example")
        self.assertEqual(built["download_settings"]["quick_preset"], "video")
        self.assertTrue(built["folder"].startswith(po.settings["folder"]))

    def test_presets_choose_media_type_and_quality(self):
        po = self._opts()
        self.assertIn("height<=720", po.build("https://a.com/x", "quick720")["options"]["format"])
        audio = po.build("https://a.com/x", "audio")["options"]
        self.assertEqual(audio["format"], "bestaudio/best")
        self.assertIn("FFmpegExtractAudio", [p["key"] for p in audio["postprocessors"]])
        self.assertEqual(po.build("https://a.com/x", "video_only")["options"]["format"], "bestvideo/best")

    def test_subtitles_need_a_language_like_before(self):
        self.assertNotIn("writesubtitles", self._opts(download_subs=True, sub_lang="").build("https://a.com/x")["options"])
        o = self._opts(download_subs=True, sub_lang="en, fr").build("https://a.com/x")["options"]
        self.assertTrue(o["writesubtitles"])
        self.assertEqual(o["subtitleslangs"], ["en", "fr"])

    def test_service_enqueues_with_full_options(self):
        import tempfile
        from application.queue_service import QueueService
        from core.queue_manager import QueueManager
        m = QueueManager()
        m._try_start_next = lambda: None
        svc = QueueService(m, tempfile.mkdtemp(), options_source=self._opts(proxy="http://p:1"))
        r = svc.add_url("https://example.com/watch?v=1", "audio")
        self.assertTrue(r["ok"], r)
        item = m.get_item(r["itemId"])
        self.assertEqual(item["options"]["proxy"], "http://p:1")
        self.assertEqual(item["website"], "Example")
        self.assertEqual(item["download_settings"]["quick_preset"], "audio")


class HistoryServiceTests(unittest.TestCase):
    def test_service_roundtrip_and_rows(self):
        from application.history_service import HistoryService, row_for
        store = []
        svc = HistoryService(lambda: list(store), lambda e: store.__setitem__(slice(None), e) or True)
        a = svc.add_entry({"title": "A", "website": "Site", "status": "Completed", "format": "mp3", "size": "5.0 MB"})
        svc.add_entry({"title": "B", "status": "Failed: boom", "format": "mp4"})
        self.assertTrue(svc.dirty)
        self.assertEqual(svc.counts()["failed"], 1)
        self.assertEqual([e["title"] for e in svc.query()], ["B", "A"])        # newest first
        self.assertEqual([e["title"] for e in svc.query(filter_key="audio")], ["A"])
        self.assertTrue(svc.toggle_favorite(a["id"]))
        self.assertTrue(svc.toggle_watch_later(a["id"]))
        self.assertEqual(svc.counts()["favorites"], 1)
        row = row_for(svc.get(a["id"]))
        self.assertTrue(row["favorite"] and row["watchLater"])
        self.assertIn("Site", row["subtitle"])
        self.assertTrue(svc.save())
        self.assertFalse(svc.dirty)
        self.assertEqual(len(store), 2)
        self.assertTrue(svc.remove(a["id"]))
        self.assertFalse(svc.remove("nope"))

    def test_bridge_without_service_is_safe(self):
        from bridge.history_bridge import HistoryBridge
        b = HistoryBridge(None)
        b.toggleFavorite("x"); b.remove("x"); b.play("x"); b.copyPath("x"); b.setFilter("bogus")
        self.assertEqual(b.model.rowCount(), 0)
        self.assertEqual(b.filterKey, "all")


class QueueBridgeTests(unittest.TestCase):
    def test_empty_bridge_is_safe(self):
        from bridge.queue_bridge import QueueBridge
        b = QueueBridge(None)
        seen = []
        b.message.connect(seen.append)
        self.assertFalse(b.addUrl("https://example.com/x"))
        b.pause("x"); b.retry("x"); b.toggleNow(); b.pauseAll()
        self.assertEqual(b.model.rowCount(), 0)
        self.assertFalse(b.hasNow)
        self.assertEqual(len(seen), 1)


class PaletteTests(unittest.TestCase):
    def test_roles_are_readable_for_any_seed(self):
        from bridge import palette
        for seed in ("#A8503F", "#E8A33D", "#2E7D32", "#1565C0", "#8E24AA"):
            for dark in (True, False):
                r = palette.derive_roles(seed, dark)
                self.assertGreaterEqual(palette.contrast_ratio(r["text"], r["background"]), 7, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["text_muted"], r["surface_container"]), 4.5, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["on_primary"], r["primary"]), 4.5, (seed, dark))
                self.assertGreaterEqual(palette.contrast_ratio(r["on_primary_container"], r["primary_container"]), 4.5, (seed, dark))

    def test_dark_surfaces_are_dark_and_tonal(self):
        from bridge import palette
        r = palette.derive_roles(dark=True)
        lum = lambda k: palette.relative_luminance(palette.hex_to_rgb(r[k]))
        self.assertLess(lum("background"), 0.02)
        self.assertLess(lum("background"), lum("surface_container"))
        self.assertLess(lum("surface_container"), lum("surface_highest"))

    def test_dominant_color(self):
        from bridge import palette
        px = [(10, 10, 10)] * 50 + [(240, 240, 240)] * 50 + [(200, 40, 40)] * 30 + [(40, 40, 200)] * 5
        c = palette.dominant_color(px)
        r, g, b = palette.hex_to_rgb(c)
        self.assertGreater(r, g)
        self.assertIsNone(palette.dominant_color([(10, 10, 10), (128, 128, 128)] * 20))


if __name__ == "__main__":
    unittest.main()
