"""Tests for the Qt Quick interface: bridges, QML loading, navigation, accessibility."""
import os
import sys
import time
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
        from application.settings_service import SettingsService
        from bridge.qml_app import _make_editor_registry
        cls.store = {"ui_level": "simple"}
        cls.svc = SettingsService(lambda: dict(cls.store), lambda s: cls.store.update(s) or True)
        cls.qml = QmlApp("dark", "balanced", "off", poll_accessibility_ms=0, queue_service=cls.service,
                         history_service=cls.history, settings_service=cls.svc,
                         editor_registry=_make_editor_registry(cls.svc),
                         accessibility=AccessibilityBridge("off", motion_probe=lambda: False,
                                                           contrast_probe=lambda: False))
        cls.loaded = cls.qml.load()
        APP.processEvents()

    def test_loads_without_qml_warnings(self):
        self.assertTrue(self.loaded, "\n".join(self.qml.warnings))
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))

    def test_download_options_panel_lists_every_per_download_setting(self):
        window = self.qml.window
        window.setProperty("pageIndex", 0)
        self._wait(400)
        panel = window.findChild(QObject, "optionsPanel")
        self.assertIsNotNone(panel)
        keys = list(panel.property("visibleKeys").toVariant()) if hasattr(panel.property("visibleKeys"), "toVariant") \
            else list(panel.property("visibleKeys"))
        for k in ("container", "embed_thumb_in_file", "download_subs", "sponsorblock", "clip_enabled", "max_retries",
                  "proxy", "cookie_source", "auto_verify_enabled", "categorize_enabled", "filename_format"):
            self.assertIn(k, keys)
        self.assertNotIn("theme_mode", keys)
        self.qml.analyze.setOverride("proxy", "http://127.0.0.1:65000")
        self._wait(100)
        self.assertEqual(self.qml.analyze.overrideCount, 1)
        panel.setProperty("expanded", True)
        self._wait(200)
        self.assertTrue(panel.property("expanded"))
        self.qml.analyze.resetOverrides()
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))

    def test_menu_button_palette_and_pages_via_commands(self):
        window = self.qml.window
        self.assertIsNotNone(window.findChild(QObject, "menuButton"))
        self.assertIsNotNone(window.findChild(QObject, "appMenu"))
        palette = window.findChild(QObject, "commandPalette")
        self.assertIsNotNone(palette)
        self.assertGreaterEqual(len(palette.property("shown").toVariant()), 20)
        self.qml.app.run("page:2")
        self._wait(500)
        self.assertEqual(window.property("pageIndex"), 2)
        self.qml.app.run("page:0")
        self._wait(300)
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))

    def test_tools_page_loads_insights_and_subscription_editor(self):
        window = self.qml.window
        self.qml.app.run("page:3")
        self._wait(800)
        self.assertEqual(self.qml.warnings, [], "\n".join(self.qml.warnings))
        self.assertIsNotNone(window.findChild(QObject, "statsRange"))
        self.assertIsNotNone(window.findChild(QObject, "cleanupCard"))
        self.assertIsNotNone(window.findChild(QObject, "siteSearch"))
        self.assertIsNotNone(window.findChild(QObject, "subscriptionEditor"))
        self.qml.app.run("page:0")
        self._wait(200)

    def test_queue_page_has_undo_bar_options_and_actions(self):
        window = self.qml.window
        window.setProperty("pageIndex", 1)
        self._wait(400)
        for name in ("undoBar", "toggleQueueOptions", "exportReport", "cleanPartials", "queueOptions"):
            self.assertIsNotNone(window.findChild(QObject, name), name)
        keys = window.findChild(QObject, "queueOptions").property("visibleKeys")
        keys = list(keys.toVariant()) if hasattr(keys, "toVariant") else list(keys)
        for k in ("max_concurrent_downloads", "max_concurrent_per_domain", "speed_limit", "scheduled_start", "notify_on_complete"):
            self.assertIn(k, keys)
        window.setProperty("pageIndex", 0)
        self._wait(300)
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
        self.assertEqual(window.findChild(QObject, "mainWindow") or window, window)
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
        window.setProperty("pageIndex", 1)                      # the global bar hides on the Queue tab
        self._wait(100)
        self.assertFalse(window.findChild(QObject, "dock").property("visible"))
        window.setProperty("pageIndex", 0)
        self._wait(100)
        self.assertGreaterEqual(q.overallProgress, 0.0)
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

    def _add(self, text):
        from PySide6.QtCore import QEventLoop, QTimer
        n = self.bridge.addLinks(text)
        loop = QEventLoop()
        self.bridge.changed.connect(lambda: None if self.bridge.busy else loop.quit())
        QTimer.singleShot(4000, loop.quit)
        if self.bridge.busy:
            loop.exec()
        return n

    def _job(self, i=0):
        return self.bridge.jobs.rows[i]

    def test_split_input_handles_many_links_and_search(self):
        from bridge.analyze_bridge import split_input
        found = split_input("https://a.com/x  https://b.com/y,\nhttps://a.com/x\nfunny cats\nwww.c.com/z")
        self.assertEqual([(f["kind"], f["value"]) for f in found],
                         [("url", "https://a.com/x"), ("url", "https://b.com/y"), ("search", "funny cats"),
                          ("url", "https://www.c.com/z")])

    def test_each_link_analyses_itself_and_bad_ones_fail_alone(self):
        self.assertEqual(self._add("https://example.com/watch?v=vid1\nhttps://example.com/bad\nhttps://example.com/watch?v=vid1"), 2)
        states = {r["url"]: r["state"] for r in self.bridge.jobs.rows}
        self.assertEqual(states, {"https://example.com/watch?v=vid1": "ready", "https://example.com/bad": "error"})
        bad = next(r for r in self.bridge.jobs.rows if r["state"] == "error")
        self.assertEqual(bad["error"], "Unsupported URL")
        self.assertEqual((self.bridge.count, self.bridge.readyCount), (2, 1))

    def test_summary_and_choices(self):
        self._add("https://example.com/watch?v=vid1")
        r = self._job()
        self.assertEqual((r["title"], r["uploader"], r["duration"]), ("Nice clip", "Chan", "2:05"))
        self.assertEqual([q["value"] for q in r["qualities"]], ["Best", "1080p", "720p"])
        self.assertIn("MP4", [c["value"] for c in r["containers"] if c["available"]])
        b = self.bridge
        b.setQuality(r["jobId"], "720p")
        b.setContainer(r["jobId"], "WebM")
        self.assertEqual(self._job()["container"], "WebM")
        b.setQuality(r["jobId"], "1080p")                    # WebM has no 1080p stream here -> falls back
        self.assertEqual(self._job()["container"], "Auto")

    def test_defaults_apply_to_new_links_only(self):
        b = self.bridge
        b.setDefaultMedia("audio")
        b.setDefaultQuality("720p")
        self._add("https://example.com/watch?v=vid1")
        self.assertEqual((self._job()["media"], self._job()["quality"]), ("audio", "720p"))
        self.assertEqual(self.svc.options_source.settings.get("folder"), self.folder)   # global settings untouched

    def test_add_single_with_choices_and_reservation(self):
        self._add("https://example.com/watch?v=vid1")
        b, jid = self.bridge, self._job()["jobId"]
        b.setQuality(jid, "720p")
        self.assertTrue(b.confirm(jid, "download"))
        item = list(self.manager.queue_items.values())[0]
        self.assertIn("height<=720", item["options"]["format"])
        self.assertEqual(item["title"], "Nice clip")
        self.assertEqual(item["video_id"], "vid1")
        self.assertEqual(b.count, 0)                         # card goes away after adding

    def test_save_to_override_is_used_and_resettable(self):
        import os, tempfile
        target = tempfile.mkdtemp()
        self.bridge.setSaveFolderUrl(target)
        self.assertEqual(self.bridge.saveFolder, target)
        self._add("https://example.com/watch?v=vid1")
        self.assertTrue(self.bridge.confirm(self._job()["jobId"], "download"))
        item = list(self.manager.queue_items.values())[0]
        self.assertTrue(os.path.normcase(item["folder"]).startswith(os.path.normcase(target)))
        self.bridge.setSaveFolderUrl("")
        self.assertEqual(self.bridge.saveFolder, "")

    def test_duplicate_detection_and_actions(self):
        self.history.append({"status": "Completed", "video_id": "vid1", "url": "https://example.com/watch?v=vid1",
                             "date": "2026-11-03 10:00"})
        self._add("https://example.com/watch?v=vid1")
        b, jid = self.bridge, self._job()["jobId"]
        self.assertTrue(self._job()["duplicate"])
        self.assertIn("You already downloaded this on 3 Nov 2026.", self._job()["duplicateText"])
        self.assertFalse(b.confirm(jid, "skip"))
        self.assertEqual(self.manager.queue_items, {})
        self._add("https://example.com/watch?v=vid1")
        self.assertTrue(b.confirm(self._job()["jobId"], "anyway"))
        self.assertEqual(len(self.manager.queue_items), 1)
        self._add("https://example.com/watch?v=vid1")           # now also queued
        self.assertIn("already in the queue", self._job()["duplicateText"])
        self.assertFalse(self._job()["canOverwrite"])

    def test_existing_file_offers_overwrite(self):
        import os
        open(os.path.join(self.folder, "Nice clip.mp4"), "wb").close()
        self._add("https://example.com/watch?v=vid1")
        r = self._job()
        self.assertTrue(r["duplicate"] and r["canOverwrite"])
        self.assertIn("already exists", r["duplicateText"])
        self.assertTrue(self.bridge.confirm(r["jobId"], "overwrite"))
        item = list(self.manager.queue_items.values())[0]
        self.assertTrue(item["options"]["overwrites"])

    def test_add_all_skips_duplicates_and_adds_the_rest(self):
        self.history.append({"status": "Completed", "video_id": "zzz", "url": "https://example.com/watch?v=vid1",
                             "date": "2026-11-03 10:00"})
        self._add("https://example.com/watch?v=vid1\nhttps://example.com/watch?v=other")
        self.assertEqual(self.bridge.readyCount, 2)
        self.assertEqual(self.bridge.addAll(), 1)
        self.assertEqual(self.bridge.count, 1)               # the duplicate stays for a decision

    def test_playlist_selection_and_group(self):
        self.history.append({"status": "Completed", "video_id": "id1", "url": "x", "date": "2026-11-01 10:00"})
        self._add("https://example.com/playlist?list=1")
        b, r = self.bridge, self._job()
        self.assertTrue(r["isPlaylist"])
        self.assertEqual(r["playlistCount"], 3)
        self.assertEqual(r["selectedCount"], 2)              # the already-downloaded one starts unchecked
        b.selectAll(r["jobId"], True)
        self.assertEqual(self._job()["selectedCount"], 3)
        b.toggleEntry(r["jobId"], 2)
        self.assertEqual(self._job()["selectedCount"], 2)
        b.selectRange(r["jobId"], "range", 1, 2)
        self.assertEqual(self._job()["selectedCount"], 2)
        b.selectRange(r["jobId"], "invert", 0, 0)
        self.assertEqual(self._job()["selectedCount"], 1)
        b.selectRange(r["jobId"], "range", 1, 2)
        self.assertTrue(b.confirm(r["jobId"], "download"))
        items = list(self.manager.queue_items.values())
        self.assertEqual(len(items), 2)
        self.assertEqual({i["group_title"] for i in items}, {"My list"})
        self.assertEqual(len({i["group_id"] for i in items}), 1)
        self.assertTrue(all("My list" in i["folder"] for i in items))

    def test_playlist_requires_selection(self):
        self._add("https://example.com/playlist?list=1")
        jid = self._job()["jobId"]
        self.bridge.selectAll(jid, False)
        seen = []
        self.bridge.message.connect(seen.append)
        self.assertFalse(self.bridge.confirm(jid, "download"))
        self.assertEqual(seen, ["Select at least one item."])

    def test_search_text_becomes_a_search_job(self):
        self._add("lofi beats")
        self.assertEqual(self._job()["url"], "ytsearch10:lofi beats")
        self.assertTrue(self._job()["isSearch"])

    def test_not_connected_is_safe(self):
        from bridge.analyze_bridge import AnalyzeBridge
        b = AnalyzeBridge(None, None)
        seen = []
        b.message.connect(seen.append)
        self.assertEqual(b.addLinks("https://example.com/x"), 0)
        self.assertFalse(b.confirm("j1", "download"))
        self.assertEqual(len(seen), 1)

class DownloadParityTests(AnalyzeFlowTests):
    """Per-download options, thumbnail-embed prompt, link info, format explorer and URL tools."""

    def setUp(self):
        super().setUp()
        from application.settings_service import SettingsService
        self.store = {"folder": self.folder}
        self.settings = SettingsService(lambda: dict(self.store), lambda d: self.store.update(d) or True)
        self.bridge = type(self.bridge)(self.bridge._analyzer, self.svc, self.settings)
        self.asked = []

        class Dialogs:
            def ask(s, title, text, buttons, callback=None, **kw):
                self.asked.append((title, buttons, callback))
        self.bridge.dialogs = Dialogs()

    def _queued(self):
        return [self.manager.queue_items[i] for i in self.manager.queue_items] if isinstance(
            self.manager.queue_items, dict) else list(self.manager.queue_items)

    def _opts(self):
        item = self._queued()[-1]
        return item.get("options") if isinstance(item, dict) else getattr(item, "options")

    def test_override_reaches_the_download_but_not_saved_settings(self):
        self._add("https://example.com/watch?v=vid1")
        self.bridge.setOverride("max_retries", 9)
        self.bridge.setOverride("proxy", "http://127.0.0.1:9")
        self.assertEqual(self.bridge.overrideCount, 2)
        self.assertEqual(self.bridge.effective["max_retries"], 9)
        self.assertTrue(self.bridge.confirm(self._job()["jobId"], "download"))
        self.assertEqual(self._opts().get("proxy"), "http://127.0.0.1:9")
        self.assertEqual(self._queued()[-1]["retry_policy"]["max_retries"], 9)
        self.assertNotEqual(self.settings.values()["max_retries"], 9)       # not saved
        self.assertNotEqual(self.svc.options_source.settings.get("max_retries"), 9)  # panel restored

    def test_override_equal_to_saved_value_is_not_an_override(self):
        saved = self.settings.values()["max_retries"]
        self.bridge.setOverride("max_retries", saved)
        self.assertEqual(self.bridge.overrideCount, 0)

    def test_bad_and_global_only_overrides_are_refused(self):
        msgs = []
        self.bridge.message.connect(msgs.append)
        self.bridge.setOverride("max_retries", "abc")
        self.bridge.setOverride("theme_mode", "dark")
        self.assertEqual(self.bridge.overrideCount, 0)
        self.assertEqual(len(msgs), 2)

    def test_reset_override(self):
        self.bridge.setOverride("max_retries", 7)
        self.bridge.setOverride("proxy", "http://127.0.0.1:1")
        self.bridge.resetOverride("max_retries")
        self.assertEqual(list(self.bridge.overrides), ["proxy"])
        self.bridge.resetOverrides()
        self.assertEqual(self.bridge.overrideCount, 0)

    def test_override_panel_lists_only_per_download_settings(self):
        keys = {s["key"] for s in self.bridge.overrideSpecs}
        self.assertIn("embed_thumb_in_file", keys)
        self.assertIn("sub_lang", keys)
        self.assertNotIn("theme_mode", keys)
        self.assertNotIn("clipboard_monitor", keys)

    def test_thumbnail_embed_asks_then_applies_choice(self):
        self._add("https://example.com/watch?v=vid1")
        self.bridge.setOverride("embed_thumb_in_file", True)
        self.bridge.setContainer(self._job()["jobId"], "WebM")
        self.assertFalse(self.bridge.confirm(self._job()["jobId"], "download"))   # waiting for the answer
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self._queued(), [])
        self.asked[0][2]("Skip embedding", "")
        self.assertEqual(len(self._queued()), 1)
        self.assertFalse(any(p.get("key") == "EmbedThumbnail" for p in self._opts().get("postprocessors", [])))

    def test_thumbnail_embed_cancel_queues_nothing(self):
        self._add("https://example.com/watch?v=vid1")
        self.bridge.setOverride("embed_thumb_in_file", True)
        self.bridge.setContainer(self._job()["jobId"], "WebM")
        self.bridge.confirm(self._job()["jobId"], "download")
        self.asked[0][2]("Cancel", "")
        self.assertEqual(self._queued(), [])
        self.assertEqual(self.bridge.count, 1)       # the card stays

    def test_thumbnail_embed_remembered_choice_skips_the_question(self):
        self.settings.set_raw("thumbnail_webm_choice", "skip")
        self._add("https://example.com/watch?v=vid1")
        self.bridge.setOverride("embed_thumb_in_file", True)
        self.bridge.setContainer(self._job()["jobId"], "WebM")
        self.assertTrue(self.bridge.confirm(self._job()["jobId"], "download"))
        self.assertEqual(self.asked, [])

    def test_link_info_has_every_tab(self):
        self._add("https://example.com/watch?v=vid1")
        info = self.bridge.linkInfo(self._job()["jobId"])
        self.assertEqual(info["title"], "Nice clip")
        self.assertEqual(len(info["formats"]), 3)
        self.assertEqual(info["audio"][0]["codec"], "mp4a")
        self.assertEqual(info["subtitles"], ["en"])
        self.assertIn("Chan", info["meta"])

    def test_format_explorer_pick_becomes_the_selector(self):
        self._add("https://example.com/watch?v=vid1")
        jid = self._job()["jobId"]
        rows = self.bridge.formatRows(jid)
        v1 = next(r for r in rows if r["id"] == "v1")
        self.assertEqual(v1["selector"], "v1+bestaudio/best")
        self.bridge.setSelector(jid, v1["selector"])
        self.assertEqual(self._job()["selector"], "v1+bestaudio/best")
        self.assertTrue(self.bridge.confirm(jid, "download"))
        self.assertIn("v1", self._opts()["format"])

    def test_clean_links_dedupes_and_reports(self):
        msgs = []
        self.bridge.message.connect(msgs.append)
        out = self.bridge.cleanLinks("https://example.com/a\nhttps://example.com/a\nnot a link\nhttps://example.com/b")
        self.assertEqual(out.splitlines(), ["https://example.com/a", "https://example.com/b"])
        self.assertTrue(msgs and msgs[-1].startswith("Kept 2"))

    def test_links_file_is_read(self):
        import os
        path = os.path.join(self.folder, "links.txt")
        with open(path, "w") as fh:
            fh.write("https://example.com/a\n")
        self.assertIn("example.com/a", self.bridge.readLinksFile(path))
        self.assertEqual(self.bridge.readLinksFile(os.path.join(self.folder, "nope.txt")), "")

class AppActionsTests(unittest.TestCase):
    """File / Tools / Help menu actions (real core modules, temp files only)."""

    def setUp(self):
        import tempfile
        from application.app_actions import AppActions
        from application.queue_service import QueueService
        from application.settings_service import SettingsService
        from bridge.app_bridge import AppBridge
        from core.queue_manager import QueueManager
        self.dir = tempfile.mkdtemp()
        self.manager = QueueManager()
        self.manager._try_start_next = lambda: None
        self.queue = QueueService(self.manager, self.dir)
        self.store = {"folder": self.dir}
        self.settings = SettingsService(lambda: dict(self.store), lambda d: self.store.update(d) or True)
        self.actions = AppActions(self.queue, self.settings)
        self.asked = []
        outer = self

        class Dialogs:
            def ask(s, title, text, buttons=None, callback=None, **kw):
                outer.asked.append((title, text, buttons, callback))

            def info(s, title, text, kind="info"):
                outer.asked.append((title, text, ["OK"], None))

            def confirm(s, title, text, on_yes, yes="OK", destructive=False):
                outer.asked.append((title, text, ["Cancel", yes], on_yes))
        self.bridge = AppBridge(self.actions, Dialogs(), None, None, self.settings)
        self.msgs = []
        self.bridge.message.connect(self.msgs.append)

    def _file(self, name, text=""):
        import os
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_import_links_picks_urls_out_of_any_text(self):
        got = []
        self.bridge.linksReady.connect(got.append)
        self.bridge.importLinks(self._file("l.txt", "see https://example.com/a and\nhttps://example.com/b?x=1 ok"))
        self.assertEqual(len(got), 1)
        self.assertEqual(len(got[0].splitlines()), 2)
        self.assertTrue(self.msgs[-1].startswith("Imported 2"))

    def test_import_missing_file_reports(self):
        self.bridge.importLinks(self._file("x.txt") + ".nope")
        self.assertIn("Import failed", self.msgs[-1])

    def test_export_links_roundtrip(self):
        import os
        path = os.path.join(self.dir, "out.txt")
        self.bridge.exportLinks(path, "https://example.com/a\n")
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "https://example.com/a\n")

    def test_queue_report_formats(self):
        import os
        for fmt in ("json", "csv", "html"):
            path = os.path.join(self.dir, f"r.{fmt}")
            self.bridge.exportQueueReport(path, fmt)
            self.assertTrue(os.path.exists(path), fmt)
        self.bridge.exportQueueReport(os.path.join(self.dir, "r.bad"), "pdf")
        self.assertNotEqual(self.msgs[-1], "Queue report exported.")

    def test_job_file_roundtrip_and_folder_question(self):
        import os
        path = os.path.join(self.dir, "b.jobs.json")
        self.bridge.exportJobFile(path, "https://example.com/a\nhttps://example.com/b")
        self.assertTrue(os.path.exists(path))
        got = []
        self.bridge.linksReady.connect(got.append)
        other = os.path.join(self.dir, "elsewhere")
        ok, _m = self.actions.export_job_file(path, ["https://example.com/a"], {})
        self.assertTrue(ok)
        self.settings.set_raw("folder", other)
        self.bridge.importJobFile(path)
        self.assertIn("example.com/a", got[0])
        self.assertTrue(any(a[0].startswith("Import job file") for a in self.asked))

    def test_job_file_with_no_links_is_refused(self):
        import os
        self.bridge.exportJobFile(os.path.join(self.dir, "e.json"), "nothing here")
        self.assertEqual(self.asked[-1][0], "Export job file")

    def test_export_everything_strips_secrets_and_can_be_read_back(self):
        import os
        path = os.path.join(self.dir, "all.json")
        self.bridge.exportEverything(path)
        ok, message, payload, summary = self.actions.load_everything(path)
        self.assertTrue(ok, message)
        self.assertTrue(summary)
        self.bridge.importEverything(path)
        title, text, buttons, _cb = self.asked[-1]
        self.assertEqual(title, "Import everything")
        self.assertIn("Proceed?", text)
        self.assertEqual(buttons, ["Cancel", "Import"])

    def test_diagnostics_asks_first_then_asks_for_a_file(self):
        names = []
        self.bridge.saveDiagnosticsRequested.connect(names.append)
        self.bridge.exportDiagnostics()
        title, text, _b, cb = self.asked[-1]
        self.assertIn("Write the bundle now?", text)
        self.assertEqual(names, [])
        cb()
        self.assertTrue(names[0].startswith("mdu-diagnostics-") and names[0].endswith(".zip"))

    def test_write_diagnostics_makes_a_zip(self):
        import os, zipfile
        path = os.path.join(self.dir, "d.zip")
        self.bridge.writeDiagnostics(path)
        self.assertTrue(zipfile.is_zipfile(path))

    def test_clean_partials_finds_and_deletes_only_orphans(self):
        import os
        keep = self._file("video.mp4")
        orphan = self._file("gone.webm.part", "x")
        self.bridge.cleanPartials()
        title, text, _b, cb = self.asked[-1]
        self.assertEqual(title, "Delete orphaned partial files")
        self.assertIn("gone.webm.part", text)
        cb()
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(keep))

    def test_clean_partials_nothing_found(self):
        self.bridge.cleanPartials()
        self.assertIn("No orphaned partial files", self.asked[-1][1])

    def test_commands_and_shortcuts_cover_the_menus(self):
        ids = {c["id"] for c in self.bridge.commands}
        for want in ("import", "export", "jobExport", "jobImport", "everythingExport", "everythingImport", "report",
                     "diagnostics", "partials", "deps", "ytdlp", "appUpdate", "shortcuts", "about", "pauseAll", "quit"):
            self.assertIn(want, ids)
        keys = " ".join(s["keys"] for s in self.bridge.shortcuts)
        for want in ("Ctrl+K", "F1", "F5", "Ctrl+N", "Ctrl+D", "Ctrl+F", "Escape"):
            self.assertIn(want, keys)

    def test_palette_page_commands_and_help_dialogs(self):
        pages = []
        self.bridge.pageRequested.connect(pages.append)
        self.bridge.run("page:3")
        self.assertEqual(pages, [3])
        self.bridge.run("shortcuts")
        self.assertEqual(self.asked[-1][0], "Keyboard shortcuts")
        self.bridge.run("about")
        self.assertIn("yt-dlp", self.asked[-1][1])

    def test_dependency_check_runs_in_background_and_reports(self):
        from PySide6.QtCore import QEventLoop, QTimer
        self.bridge.checkDependencies()
        loop = QEventLoop()
        QTimer.singleShot(8000, loop.quit)
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if any(a[0] == "Dependencies" for a in self.asked) else None)
        timer.start(100)
        loop.exec()
        timer.stop()
        dep = [a for a in self.asked if a[0] == "Dependencies"]
        self.assertTrue(dep)
        self.assertIn("Download folder", dep[0][1])

class EngineWiringTests(unittest.TestCase):
    """The engine hooks the classic window sets at start-up, now wired for the QML app."""

    def setUp(self):
        import tempfile
        from application.queue_service import QueueService
        from application.settings_service import SettingsService
        from bridge.engine_bridge import EngineBridge
        from core.queue_manager import QueueManager
        self.dir = tempfile.mkdtemp()
        self.manager = QueueManager()
        self.manager._try_start_next = lambda: None
        self.service = QueueService(self.manager, self.dir)
        self.store = {"folder": self.dir}
        self.settings = SettingsService(lambda: dict(self.store), lambda d: self.store.update(d) or True)
        self.asked = []
        outer = self

        class Dialogs:
            def ask(s, title, text, buttons=None, callback=None, **kw):
                outer.asked.append((title, text, buttons, callback))

            def info(s, title, text, kind="info"):
                outer.asked.append((title, text, ["OK"], None))
        self.engine = EngineBridge(self.service, self.settings, Dialogs())
        self.engine.install()
        for t in (self.engine._clip, self.engine._watch, self.engine._save):
            t.stop()
        self.msgs = []
        self.engine.message.connect(self.msgs.append)

    def tearDown(self):
        self.engine._tick.stop()

    def test_providers_follow_the_saved_settings(self):
        m = self.manager
        self.assertIsNone(m.speed_limit_provider(""))
        self.settings.set_raw("speed_limit", "1 MB/s")
        self.assertEqual(m.speed_limit_provider("https://example.com/x"), 1024 * 1024)
        self.settings.set_raw("speed_limit", "Custom")
        self.settings.set_raw("custom_speed", "1.5M")
        self.assertEqual(m.speed_limit_provider(""), 1572864)
        self.settings.set_raw("per_site_speed_limits", {"example.com": 100})
        self.assertNotEqual(m.speed_limit_provider("https://example.com/x"), 1572864)
        self.settings.set_raw("stall_timeout_seconds", 45)
        self.assertEqual(m.stall_timeout_provider(), 45)
        self.settings.set_raw("post_download_command", "echo hi")
        self.assertEqual(m.post_download_command_provider(), "echo hi")
        self.settings.set_raw("post_download_rules", [{"name": "Tidy", "kind": "audio", "action": "convert_audio"}])
        rules = m.post_download_rules_provider()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["name"], "Tidy")
        self.assertEqual(m._current_request_delay("https://nowhere.test/"), (None, None))

    def test_refresh_applies_concurrency_and_per_domain_cap(self):
        self.settings.set_raw("max_concurrent_downloads", 5)
        self.settings.set_raw("max_concurrent_per_domain", 3)
        self.engine.refresh()
        self.assertEqual(self.manager.max_concurrent_per_domain, 3)

    def test_scheduled_start_is_applied_and_remembered(self):
        self.settings.set_raw("scheduled_start", "23:30")
        self.engine.refresh()
        self.assertTrue(self.manager.get_schedule_target_iso())
        self.assertEqual(self.settings.settings.get("scheduled_start_at"), self.manager.get_schedule_target_iso())
        self.settings.set_raw("scheduled_start", "")
        self.engine.refresh()
        self.assertEqual(self.manager.get_schedule_target_iso(), "")

    def test_paused_flag_is_exposed(self):
        self.assertFalse(self.engine.queuePaused)
        self.manager.pause_all()
        self.assertTrue(self.engine.queuePaused)
        self.engine.resumeAll()
        self.assertFalse(self.engine.queuePaused)

    def test_completion_countdown_can_be_cancelled(self):
        self.settings.set_raw("completion_action", "shutdown")
        self.settings.set_raw("completion_action_delay_seconds", 30)
        self.engine._on_queue_complete()
        self.assertIn("shutting down in 30s", self.engine.completionText)
        self.engine._completion_tick()
        self.assertIn("29s", self.engine.completionText)
        self.engine.cancelCompletion()
        self.assertEqual(self.engine.completionText, "")
        self.assertEqual(self.msgs[-1], "Automatic action cancelled.")

    def test_no_countdown_when_action_is_none(self):
        self.settings.set_raw("completion_action", "none")
        self.engine._on_queue_complete()
        self.assertEqual(self.engine.completionText, "")

    def test_new_work_cancels_the_countdown(self):
        self.settings.set_raw("completion_action", "sleep")
        self.engine._on_queue_complete()
        self.manager.queue_items["x"] = {"status": "Queued"}
        self.engine._completion_tick()
        self.assertEqual(self.engine.completionText, "")
        self.manager.queue_items.pop("x")

    def test_low_disk_notice_and_dismiss(self):
        self.engine._on_storage_warning("C:/dl", 123_000_000)
        self.assertIn("Low disk space", self.engine.lowDiskText)
        self.engine.dismissLowDisk()
        self.assertEqual(self.engine.lowDiskText, "")

    def test_storage_warning_notify_is_not_shown_twice(self):
        self.engine._on_notify("Storage Warning", "low", False)
        self.assertEqual(self.msgs, [])
        self.engine._on_notify("Done", "clip", True)
        self.assertEqual(self.msgs[-1], "Done: clip")

    def test_watch_folder_adds_links_once_per_file_change(self):
        import os
        got = []
        self.engine.linksReady.connect(got.append)
        watch = os.path.join(self.dir, "watch")
        os.makedirs(watch)
        with open(os.path.join(watch, "a.txt"), "w") as fh:
            fh.write("grab https://example.com/watch?v=1 and https://example.com/watch?v=2.")
        self.settings.set_raw("watch_folder_enabled", True)
        self.settings.set_raw("watch_folder_path", watch)
        self.engine._poll_watch_folder()
        self.assertEqual(len(got), 1)
        self.assertEqual(len(got[0].splitlines()), 2)
        self.engine._poll_watch_folder()
        self.assertEqual(len(got), 1)                      # same file, same mtime: not re-added

    def test_watch_folder_off_or_missing_does_nothing(self):
        got = []
        self.engine.linksReady.connect(got.append)
        self.engine._poll_watch_folder()
        self.settings.set_raw("watch_folder_enabled", True)
        self.settings.set_raw("watch_folder_path", self.dir + "/nope")
        self.engine._poll_watch_folder()
        self.assertEqual(got, [])
        self.assertIn("not a folder", self.msgs[-1])

    def test_clipboard_monitor_adds_new_links_only_when_enabled(self):
        from PySide6.QtWidgets import QApplication
        got = []
        self.engine.linksReady.connect(got.append)
        QApplication.clipboard().setText("https://example.com/watch?v=clip1")
        self.engine._poll_clipboard()
        self.assertEqual(got, [])                          # monitor is off
        self.settings.set_raw("clipboard_monitor", True)
        self.engine._poll_clipboard()
        self.assertEqual(got, ["https://example.com/watch?v=clip1"])
        self.engine._poll_clipboard()
        self.assertEqual(len(got), 1)                      # unchanged clipboard: nothing new

    def test_saved_queue_is_offered_back(self):
        from core.queue_manager import QueueManager
        state = {"items": {"a": {"url": "https://example.com/a", "status": "Queued"}}, "skipped_private": 0}
        real_load, real_clear = QueueManager.__dict__["load_saved_state"], QueueManager.__dict__["clear_saved_state"]
        QueueManager.load_saved_state = staticmethod(lambda: state)
        cleared = []
        QueueManager.clear_saved_state = staticmethod(lambda: cleared.append(1))
        try:
            self.engine.checkSavedState()
        finally:
            QueueManager.load_saved_state = real_load
            QueueManager.clear_saved_state = real_clear
        title, text, buttons, cb = self.asked[-1]
        self.assertEqual(title, "Resume previous session")
        self.assertIn("1 download", text)
        self.assertEqual(buttons, ["No", "Restore"])

class QueueUndoTests(AnalyzeFlowTests):
    """Removing queue items can be undone (same rules as the widget queue)."""

    def _queue_two(self):
        self._add("https://example.com/watch?v=vid1\nhttps://example.com/watch?v=vid2")
        for row in list(self.bridge.jobs.rows):
            self.bridge.confirm(row["jobId"], "download")
        return list(self.manager.queue_items)

    def test_remove_then_undo_restores_the_item(self):
        from bridge.queue_bridge import QueueBridge
        ids = self._queue_two()
        self.assertEqual(len(ids), 2)
        q = QueueBridge(self.svc)
        q.remove(ids[0])
        self.assertEqual(len(self.manager.queue_items), 1)
        self.assertIn("Removed 1 item", q.undoText)
        q.undo()
        self.assertEqual(len(self.manager.queue_items), 2)
        self.assertEqual(q.undoText, "")

    def test_clear_completed_offers_undo_and_running_items_are_kept(self):
        from bridge.queue_bridge import QueueBridge
        ids = self._queue_two()
        self.manager.queue_items[ids[0]]["status"] = "Done"
        self.manager.queue_items[ids[1]]["status"] = "Downloading"
        q = QueueBridge(self.svc)
        q.clearCompleted()
        self.assertEqual(len(self.manager.queue_items), 1)          # the running one stays
        self.assertIn("Removed 1 item", q.undoText)

    def test_undo_with_nothing_removed_is_harmless(self):
        from bridge.queue_bridge import QueueBridge
        q = QueueBridge(self.svc)
        msgs = []
        q.message.connect(msgs.append)
        q.undo()
        self.assertEqual(msgs, ["Nothing to restore."])


class TrayBridgeTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from application.queue_service import QueueService
        from application.settings_service import SettingsService
        from bridge.tray_bridge import TrayBridge
        from core.queue_manager import QueueManager
        self.manager = QueueManager()
        self.manager._try_start_next = lambda: None
        self.service = QueueService(self.manager, tempfile.mkdtemp())
        self.settings = SettingsService(lambda: {}, lambda d: True)
        self.tray = TrayBridge(self.service, self.settings)

    def test_without_a_tray_the_window_closes_for_real(self):
        self.assertFalse(self.tray.available)
        self.assertEqual(self.tray.closeDecision(), "quit")

    def test_running_downloads_ask_before_quitting(self):
        self.manager.active_count = 2
        self.assertEqual(self.tray.closeDecision(), "confirm")
        self.manager.active_count = 0

    def test_close_behaviour_choices(self):
        self.tray.tray = object()                    # pretend a tray exists
        self.settings.set_raw("close_behavior", "tray_always")
        self.assertEqual(self.tray.closeDecision(), "hide")
        self.settings.set_raw("close_behavior", "quit")
        self.assertEqual(self.tray.closeDecision(), "quit")
        self.settings.set_raw("close_behavior", "tray_if_active")
        self.assertEqual(self.tray.closeDecision(), "quit")          # nothing unfinished
        self.manager.queue_items["a"] = {"status": "Queued"}
        self.manager.pending_ids.append("a")
        self.assertEqual(self.tray.closeDecision(), "hide")
        self.manager.queue_items.clear()
        self.manager.pending_ids.clear()

    def test_explicit_quit_never_hides_and_can_be_cancelled(self):
        self.tray.tray = object()
        self.settings.set_raw("close_behavior", "tray_always")
        self.tray.requestQuit()
        self.assertEqual(self.tray.closeDecision(), "quit")
        self.tray.cancelQuit()
        self.assertEqual(self.tray.closeDecision(), "hide")


class ThumbnailStoreTests(unittest.TestCase):
    def test_register_fetch_cache_and_persist(self):
        import tempfile, time
        from application.thumbnails import ThumbnailStore
        d = tempfile.mkdtemp()
        ready = []
        store = ThumbnailStore(d, fetch=lambda url: (b"\xff\xd8img", "image/jpeg"), on_ready=ready.append)
        self.assertEqual(store.local("https://a.com/v", "vid1"), "")
        store.register("https://a.com/v", "vid1", "https://img/x.jpg")
        for _ in range(50):
            if ready:
                break
            time.sleep(0.05)
        path = store.local("https://a.com/v", "vid1")
        self.assertTrue(path.endswith(".jpg") and ready)
        again = ThumbnailStore(d, fetch=lambda u: (_ for _ in ()).throw(AssertionError("no refetch")))
        self.assertEqual(again.local("https://a.com/v", "vid1"), path)     # survives restart, found by id or url
        self.assertEqual(again.local("https://a.com/v", None), path)

    def test_failed_fetch_is_quietly_ignored(self):
        import tempfile, time
        from application.thumbnails import ThumbnailStore
        store = ThumbnailStore(tempfile.mkdtemp(), fetch=lambda u: (_ for _ in ()).throw(OSError("offline")))
        store.register("https://a.com/v", None, "https://img/x.jpg")
        time.sleep(0.3)
        self.assertEqual(store.local("https://a.com/v", None), "")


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
        self.assertTrue(any(s["key"] == "speed_limit" and any(c["value"] == "Unlimited" for c in s["choices"]) for s in b.specs))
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


class HistoryDepthTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from application.history_service import HistoryService
        from bridge.history_bridge import HistoryBridge
        self.dir = tempfile.mkdtemp()
        f = os.path.join(self.dir, "a.mp4")
        open(f, "wb").write(b"x")
        self.entries = [
            {"id": "1", "title": "Alpha", "url": "https://a.test/1", "website": "A", "status": "Completed",
             "file_path": f, "date": "2099-01-01 10:00", "format": "mp4"},
            {"id": "2", "title": "=cmd", "url": "https://b.test/2", "website": "B", "status": "Failed: boom",
             "date": "2000-01-01 10:00", "format": "mp3"},
            {"id": "3", "title": "Gone", "url": "https://a.test/3", "website": "A", "status": "Completed",
             "file_path": os.path.join(self.dir, "nope.mp4"), "date": "2099-01-02 10:00", "format": "mp4"},
        ]
        self.saved = []
        self.svc = HistoryService(lambda: [dict(e) for e in self.entries], lambda e: self.saved.append(len(e)) or True)
        self.bridge = HistoryBridge(self.svc)

    def test_filters_combine(self):
        self.assertEqual(sorted(e["id"] for e in self.svc.query("", "all", {"site": "A"})), ["1", "3"])
        self.assertEqual([e["id"] for e in self.svc.query("", "all", {"status": "Failed"})], ["2"])
        self.assertEqual(sorted(e["id"] for e in self.svc.query("", "all", {"days": "30"})), ["1", "3"])
        self.assertEqual(self.svc.sites(), ["A", "B"])
        self.bridge.setFilterValue("site", "B")
        self.assertEqual(self.bridge.shownCount, 1)
        self.assertTrue(self.bridge.filtersActive)
        self.bridge.clearFilters()
        self.assertEqual(self.bridge.shownCount, 3)

    def test_tags(self):
        self.svc.set_tags("1", "work; Fun, work")
        self.assertIn("work", self.svc.tags())
        self.assertEqual([e["id"] for e in self.svc.query("", "all", {"tag": "fun"})], ["1"])

    def test_clear_and_undo(self):
        removed = self.svc.clear()
        self.assertEqual(len(removed), 3)
        self.bridge._offer_undo(removed, "History cleared")
        self.assertTrue(self.bridge.canUndo)
        self.bridge.undo()
        self.assertEqual(self.bridge.totalCount, 3)
        self.assertFalse(self.bridge.canUndo)

    def test_export_import_roundtrip(self):
        for fmt in ("csv", "json", "html"):
            path = os.path.join(self.dir, "out." + fmt)
            self.assertEqual(self.svc.export(path, fmt), 3)
            self.assertTrue(os.path.getsize(path) > 0)
        csv_text = open(os.path.join(self.dir, "out.csv"), encoding="utf-8-sig").read()
        self.assertIn("'=cmd", csv_text)            # formula neutralised
        self.svc.clear()
        r = self.svc.import_file(os.path.join(self.dir, "out.json"))
        self.assertEqual(r["added"], 3)
        self.assertEqual(self.svc.import_file(os.path.join(self.dir, "out.json"))["added"], 0)
        self.assertTrue(all(e.get("id") for e in self.svc.entries))

    def test_missing_files_and_verification(self):
        r = self.svc.missing()
        self.assertEqual((r["checked"], [e["id"] for e in r["missing"]]), (2, ["3"]))
        counts = self.svc.apply_verification(["1"], [{"ok": True, "available": True, "sha256": "ab" * 32}])
        self.assertEqual(counts["passed"], 1)
        recs = self.svc.verification_records("1")
        self.assertEqual(recs[0]["status"], "passed")
        out = os.path.join(self.dir, "rep.json")
        self.svc.verification_report(out, {"1"})
        self.assertIn("passed", open(out).read())

    def test_clone_queues_with_saved_options(self):
        from application.queue_service import QueueService
        from core.queue_manager import QueueManager
        m = QueueManager()
        m._try_start_next = lambda: None
        self.bridge.queue_service = QueueService(m, self.dir)
        self.svc.entries[0]["download_options"] = {"format": "best"}
        self.bridge.entryAction("1", "clone")
        self.assertEqual(len(m.queue_items), 1)
        got = []
        self.bridge.linksRequested.connect(got.append)
        self.bridge.entryAction("2", "redownload_current")
        self.assertEqual(got, ["https://b.test/2"])


class InsightsTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from application.history_service import HistoryService
        from application.settings_service import SettingsService
        from bridge.dialog_bridge import DialogBridge
        from bridge.insights_bridge import InsightsBridge
        self.dir = tempfile.mkdtemp()
        self.store = {"folder": self.dir, "last_seen_version": ""}
        self.settings = SettingsService(lambda: dict(self.store), lambda s: self.store.update(s) or True)
        self.hist = HistoryService(lambda: [], lambda e: True)
        self.dialogs = DialogBridge()
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        stats = [{"time": now, "success": True, "size": 5_000_000, "duration": 10, "website": "A", "format": "mp4"},
                 {"time": now, "success": False, "size": 0, "duration": 0, "website": "B", "format": "mp3"}]
        rows = [{"name": "YouTube", "description": "video", "hostname": "youtube.com", "url_pattern": "x"},
                {"name": "Vimeo", "description": "", "hostname": "vimeo.com", "url_pattern": "y"}]
        self.b = InsightsBridge(self.hist, None, self.settings, self.dialogs, load_stats=lambda: stats, extractors=lambda: rows)

    def test_stats_report(self):
        self.b.refreshStats()
        k = {x["label"]: x["value"] for x in self.b.stats["kpis"]}
        self.assertEqual((k["Downloads"], k["Succeeded"], k["Failed"]), ("2", "1", "1"))
        self.b.setRange("all")
        self.assertEqual(self.b.range, "all")
        self.assertEqual({s["name"] for s in self.b.stats["sites"]}, {"A", "B"})

    def test_supported_sites_filter(self):
        from application.insights_service import filter_extractors
        rows = [{"name": "YouTube", "description": "", "hostname": "youtube.com", "url_pattern": ""},
                {"name": "Vimeo", "description": "", "hostname": "vimeo.com", "url_pattern": ""}]
        r = filter_extractors(rows, "vimeo")
        self.assertEqual((r["total"], r["matches"], r["rows"][0]["name"]), (2, 1, "Vimeo"))

    def test_cleanup_deletes_oldest_and_keeps_history(self):
        from application import insights_service as ins
        paths = []
        for i in range(3):
            p = os.path.join(self.dir, f"f{i}.mp4")
            with open(p, "wb") as fh:
                fh.write(b"x" * 10)
            os.utime(p, (1000 + i, 1000 + i))
            paths.append(p)
            self.hist.entries.append({"id": str(i), "status": "Completed", "file_path": p})
        open(os.path.join(self.dir, "z.mp4.part"), "w").close()
        self.b.refreshCleanup()
        self.assertEqual((self.b.cleanup["completed"], self.b.cleanup["partials"]), (3, 1))
        r = ins.delete_oldest(self.hist.entries, self.dir, 2)
        self.assertEqual(r["deleted"], 2)
        self.assertFalse(os.path.exists(paths[0]))
        self.assertTrue(os.path.exists(paths[2]))
        self.assertEqual(self.hist.entries[0]["file_path"], "")
        self.assertEqual(len(self.hist.entries), 3)

    def test_duplicate_rows_suggest_keeper(self):
        from application.insights_service import duplicate_rows
        a, b = os.path.join(self.dir, "a.bin"), os.path.join(self.dir, "a copy.bin")
        for p in (a, b):
            with open(p, "wb") as fh:
                fh.write(b"same")
        rows = duplicate_rows({"groups": [{"kind": "content", "sha256": "ab" * 32, "files": [a, b]}]})
        self.assertEqual(rows[0]["keeper"], a)

    def test_first_run_then_whats_new(self):
        from core.constants import __version__
        shown = []
        self.dialogs.ask = lambda title, text, buttons=None, callback=None, **kw: shown.append((title, buttons, callback)) or 1
        self.b.checkFirstRun()
        self.assertEqual(shown[0][0], "Welcome to Media Downloader Ultra")
        shown[0][2]("I agree", "")
        self.assertEqual(shown[1][0], "Download folder")
        shown[1][2]("Next", self.dir)
        self.assertEqual(shown[2][0], "Setup check")
        shown[2][2]("Get started", "")
        self.assertEqual(self.store["last_seen_version"], __version__)
        n = len(shown)
        self.b.checkFirstRun()
        self.assertEqual(len(shown), n)         # already stamped, nothing more

    def test_subscription_timer_editing_and_review(self):
        from bridge.tools_bridge import ToolsBridge, status_text
        saved = []
        tb = ToolsBridge(self.hist, None, None, load_subs=lambda: [], save_subs=lambda s: saved.append(len(s)) or True)
        self.assertTrue(tb.addSubscription("https://example.com/channel"))
        sid = tb.subscriptions[0]["id"]
        tb.updateSubscription(sid, "interval_hours", 12)
        tb.updateSubscription(sid, "mode", "queue")
        tb.updateSubscription(sid, "include", "news")
        d = tb.subscriptionDetail(sid)
        self.assertEqual((d["interval"], d["mode"], d["include"]), (12, "queue", "news"))
        tb._subs[0]["pending"] = [{"id": "1", "url": "https://example.com/v1", "title": "t"}]
        got = []
        tb.linksRequested.connect(got.append)
        tb.reviewPending(sid)
        self.assertEqual(got, ["https://example.com/v1"])
        self.assertEqual(tb._subs[0]["pending"], [])
        self.assertIn("Not checked yet", status_text(tb._subs[0]))
        calls = []
        tb.checkSubscription = lambda i: calls.append(i)
        tb._subs[0]["last_checked"] = 0.0
        tb.checkDue()
        self.assertEqual(calls, [sid])


if __name__ == "__main__":
    unittest.main()


class SettingsRegistryTests(unittest.TestCase):
    def test_every_registered_setting_is_valid_and_its_default_is_selectable(self):
        from application import settings_service as ss
        from core.persistence import validate_settings
        defaults = validate_settings({}, base={})
        seen = set()
        for spec in ss.SPECS:
            key = spec["key"]
            self.assertNotIn(key, seen, f"{key} listed twice")
            seen.add(key)
            self.assertIn(spec["group"], ss.GROUPS, key)
            self.assertIn(key, defaults, f"{key} is not a real setting")
            if spec["kind"] == "enum":
                values = [str(c) for c in ss._choices(spec)]
                self.assertTrue(values, f"{key} has no choices")
                self.assertIn(str(defaults[key]), values, f"{key}: default not among choices")
            if "show_if" in spec:
                self.assertIn(spec["show_if"]["key"], [s["key"] for s in ss.SPECS], key)

    def test_values_round_trip_and_validation_messages(self):
        from application.settings_service import SettingsService
        store = {}
        svc = SettingsService(lambda: dict(store), lambda s: store.update(s) or True)
        self.assertTrue(svc.set("auto_check_ytdlp_updates", False)["ok"])
        self.assertFalse(svc.values()["auto_check_ytdlp_updates"])
        self.assertTrue(svc.set("speed_limit", "Custom")["ok"])
        self.assertFalse(svc.set("speed_limit", "Warp speed")["ok"])
        r = svc.set("max_retries", 99)                      # out of range is adjusted, not rejected
        self.assertTrue(r["ok"] and r["value"] <= 10 and r["error"])
        self.assertFalse(svc.set("max_retries", "abc")["ok"])
        self.assertEqual(svc.set("ui_font_scale", "115")["value"], 115)
        self.assertTrue(svc.set("webhook_events", ["queue_complete", "bogus"])["ok"])
        self.assertEqual(svc.values()["webhook_events"], ["queue_complete"])

    def test_reset_all_restores_defaults_but_keeps_lists(self):
        from application.settings_service import SettingsService
        store = {"post_download_rules": [{"name": "keep me"}]}
        svc = SettingsService(lambda: dict(store), lambda s: store.update(s) or True)
        svc.set("max_retries", 7)
        svc.set("proxy", "http://x:1")
        self.assertGreaterEqual(svc.reset_all(), 2)
        self.assertEqual(svc.values()["proxy"], "")
        self.assertEqual(store["post_download_rules"][0]["name"], "keep me")

    def test_hidden_rows_follow_show_if_in_specs(self):
        from application import settings_service as ss
        spec = next(s for s in ss.SPECS if s["key"] == "custom_speed")
        self.assertEqual(spec["show_if"], {"key": "speed_limit", "value": "Custom"})


class EditorTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        self.mock = mock
        self.store = {}
        from application.settings_service import SettingsService
        self.svc = SettingsService(lambda: dict(self.store), lambda s: self.store.update(s) or True)

    def test_bandwidth_validation_messages_match_classic_dialog(self):
        from application.editors import BandwidthEditor
        ed = BandwidthEditor(self.svc.raw, self.svc.set_raw)
        bad = ed.save({"schedule": [{"start": "25:00", "end": "06:00", "limit_kbps": "5"}], "sites": []})
        self.assertFalse(bad["ok"])
        self.assertIn("Time-based row 1", bad["error"])
        self.assertIn("HH:MM", bad["error"])
        bad = ed.save({"schedule": [], "sites": [{"host": "a.com", "limit": "-1", "delay": ""}]})
        self.assertIn("Per-site row 1", bad["error"])
        ok = ed.save({"schedule": [{"start": "22:00", "end": "06:00", "limit_kbps": "500"}],
                      "sites": [{"host": "WWW.YouTube.com.", "limit": "0", "delay": "250"}, {"host": "", "limit": "", "delay": ""}]})
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(self.svc.raw("per_site_speed_limits"), {"youtube.com": 0})
        self.assertEqual(self.svc.raw("per_site_request_delay_ms"), {"youtube.com": 250})
        panes = ed.panes()
        self.assertEqual(panes[0]["records"][0]["limit_kbps"], "500")
        self.assertEqual(panes[1]["records"][0]["host"], "youtube.com")

    def test_url_rules_and_ignored_links_round_trip(self):
        from application.editors import IgnoredLinksEditor, UrlRulesEditor
        saved = {}
        with self.mock.patch("core.persistence.load_url_rules", return_value={"allowlist": ["a.com"], "blocklist": []}), \
                self.mock.patch("core.persistence.save_url_rules", side_effect=lambda r: saved.update(r) or True):
            ed = UrlRulesEditor()
            self.assertEqual(ed.panes()[0]["value"], "a.com")
            self.assertTrue(ed.save({"allowlist": "ok.com\nOK.com\n", "blocklist": "bad.example"})["ok"])
        self.assertEqual(saved["allowlist"], ["ok.com"])
        self.assertEqual(saved["blocklist"], ["bad.example"])
        links = []
        with self.mock.patch("core.persistence.load_ignored_urls", return_value=["http://a", "http://b"]), \
                self.mock.patch("core.persistence.save_ignored_urls", side_effect=lambda u: links.extend(u) or True):
            self.assertTrue(IgnoredLinksEditor().save({"urls": "http://a\n\nhttp://a"})["ok"])
        self.assertEqual(links, ["http://a"])

    def test_cookie_profiles_validation_and_shape(self):
        from application.editors import CookieProfilesEditor
        saved = []
        with self.mock.patch("core.persistence.load_cookie_profiles", return_value=[]), \
                self.mock.patch("core.persistence.save_cookie_profiles", side_effect=lambda p: saved.extend(p) or True):
            ed = CookieProfilesEditor()
            self.assertIn("name", ed.save({"profiles": [{"name": " ", "source": "Chrome"}]})["error"].lower())
            self.assertIn("cookies file", ed.save({"profiles": [{"name": "A", "source": "Cookies file...", "file_path": ""}]})["error"].lower())
            self.assertTrue(ed.save({"profiles": [{"id": "", "name": "Work", "source": "Firefox", "browser_profile": "p1"},
                                                  {"id": "", "name": "F", "source": "Cookies file...", "file_path": "/x/c.txt"}]})["ok"])
        self.assertEqual(saved[0]["browser"], "firefox")
        self.assertNotIn("file_path", saved[0])
        self.assertEqual(saved[1]["file_path"], "/x/c.txt")
        self.assertTrue(saved[0]["id"])

    def test_post_rules_and_subtitle_languages(self):
        from application.editors import PostRulesEditor, SubtitleLanguagesEditor
        rules = []
        ed = PostRulesEditor(lambda: rules, lambda v: rules.extend(v))
        self.assertTrue(ed.save({"rules": [{"name": "r", "action": "remux", "container": "mkv"}]})["ok"])
        self.assertEqual(rules[0]["container"], "mkv")
        self.assertTrue(rules[0]["enabled"])
        chosen = []
        sub = SubtitleLanguagesEditor(lambda: "en,xx-YY", lambda v: chosen.append(v))
        pane = sub.panes()[0]
        self.assertEqual(pane["selected"], ["en"])
        self.assertEqual(pane["extra"], "xx-YY")
        self.assertTrue(sub.save({"langs": {"selected": ["fr", "en"], "extra": "xx-YY, zz"}})["ok"])
        self.assertEqual(chosen[0].split(","), ["en", "fr", "xx-YY", "zz"])

    def test_dialog_bridge_round_trip(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from bridge.dialog_bridge import DialogBridge
        b = DialogBridge()
        shown = []
        b.requested.connect(shown.append)
        got = []
        b.confirm("Delete", "Sure?", lambda: got.append("yes"), yes="Delete", destructive=True)
        loop = QEventLoop(); QTimer.singleShot(100, loop.quit); loop.exec()
        self.assertEqual(shown[0]["buttons"], ["Cancel", "Delete"])
        b.answer(shown[0]["token"], "Cancel", "")
        self.assertEqual(got, [])
        b.confirm("Delete", "Sure?", lambda: got.append("yes"), yes="Delete")
        loop = QEventLoop(); QTimer.singleShot(100, loop.quit); loop.exec()
        b.answer(shown[1]["token"], "Delete", "")
        self.assertEqual(got, ["yes"])
        results = []
        b.result.connect(lambda *a: results.append(a))
        b.show("T", "x", ["No", "Yes"], "tag1")
        loop = QEventLoop(); QTimer.singleShot(100, loop.quit); loop.exec()
        b.answer(shown[2]["token"], "Yes", "")
        self.assertEqual(results, [("tag1", "Yes", "")])

    def test_theme_applies_appearance_settings(self):
        from bridge.theme_bridge import ThemeBridge
        t = ThemeBridge()
        t.apply_settings({"dark_mode": False, "accent_source": "color", "accent_color": "#0B6BCB",
                          "ui_font_scale": 130, "ui_density": "compact", "ui_layout_direction": "rtl"})
        self.assertFalse(t.dark)
        self.assertEqual(t.seedColor.upper(), "#0B6BCB")
        self.assertAlmostEqual(t.fontScale, 1.3)
        self.assertEqual(t.density, "compact")
        self.assertTrue(t.rtl)
        t.apply_settings({"theme_mode": "system", "dark_mode": False}, system_dark=True)
        self.assertTrue(t.dark)
        seen = []
        t.userThemeChanged.connect(seen.append)
        t.toggleTheme()
        self.assertEqual(seen, ["light"])


def _py(value):
    """QML `var` properties arrive as QJSValue; turn them into plain Python."""
    return value.toVariant() if hasattr(value, "toVariant") else value


class _SettingsAndEditorsChecks:
    """Run inside QmlShellTests: Qt keeps one QmlApp (and one set of registered singletons) per process."""

    def _wait(self, ms=300):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()

    def _shown(self):
        from PySide6.QtCore import QObject
        page = self.qml.window.findChild(QObject, "page4")
        self._keep = page                                # PySide frees QML objects when a bare wrapper is dropped
        return _py(page.property("visibleKeys"))

    def test_loaded_cleanly(self):
        self.assertTrue(self.loaded, "\n".join(self.qml.warnings))
        self.assertEqual(self.qml.warnings, [])

    def test_advanced_rows_hidden_until_level_is_advanced(self):
        self.qml.window.setProperty("pageIndex", 4)
        self.qml.settings.setValue("ui_level", "simple")
        self._wait(200)
        self.assertIn("max_concurrent_downloads", self._shown())
        self.assertNotIn("raw_ydl_options", self._shown())
        self.qml.settings.setValue("ui_level", "advanced")
        self._wait(200)
        self.assertIn("raw_ydl_options", self._shown())
        self.qml.settings.setValue("ui_level", "simple")

    def test_dependent_rows_follow_their_parent_setting(self):
        self.qml.window.setProperty("pageIndex", 4)
        self.qml.settings.setValue("speed_limit", "Unlimited")
        self._wait(150)
        self.assertNotIn("custom_speed", self._shown())
        self.qml.settings.setValue("speed_limit", "Custom")
        self._wait(150)
        self.assertIn("custom_speed", self._shown())

    def test_editing_a_row_saves_through_the_bridge(self):
        from PySide6.QtCore import QObject
        self.qml.window.setProperty("pageIndex", 4)
        self._wait(150)
        page = self.qml.window.findChild(QObject, "page4")
        before = self.svc.values()["avoid_overwrite"]
        self.qml.settings.setValue("avoid_overwrite", not before)
        self._wait(100)
        self.assertEqual(self.svc.values()["avoid_overwrite"], (not before))
        self.assertEqual(_py(page.property("vals"))["avoid_overwrite"], (not before))   # the page re-reads the saved value

    def test_search_filters_rows(self):
        from PySide6.QtCore import QObject
        self.qml.window.setProperty("pageIndex", 4)
        page = self.qml.window.findChild(QObject, "page4")
        page.setProperty("query", "proxy")
        self._wait(150)
        self.assertIn("proxy", self._shown())
        self.assertNotIn("max_concurrent_downloads", self._shown())
        page.setProperty("query", "")

    def test_appearance_setting_reaches_the_live_theme(self):
        self.qml.settings.setValue("ui_font_scale", 130)
        from bridge import qml_app
        qml_app._THEME_BRIDGE[0] = self.qml.theme
        qml_app._apply_appearance(self.svc.settings)
        self.assertAlmostEqual(self.qml.theme.fontScale, 1.3)
        self.qml.settings.setValue("ui_font_scale", 100)
        qml_app._apply_appearance(self.svc.settings)

    def test_editor_dialog_opens_validates_and_saves(self):
        from PySide6.QtCore import QObject
        self.assertTrue(self.qml.editors.open("bandwidth"))
        self._wait(500)
        dlg = self.qml.window.findChild(QObject, "editorDialog")
        self.assertTrue(dlg.property("opened"))
        self.assertEqual(_py(dlg.property("schema"))["title"], "Bandwidth schedule")
        # add a rule through the dialog's own function, break it, see the Python message, fix it, save
        from PySide6.QtCore import QMetaObject, Q_ARG
        QMetaObject.invokeMethod(dlg, "addRecord")
        self._wait(100)
        working = _py(dlg.property("working"))
        self.assertEqual(len(working["schedule"]), 1)
        working["schedule"][0]["start"] = "99:99"
        dlg.setProperty("working", working)
        QMetaObject.invokeMethod(dlg, "save")
        self._wait(100)
        self.assertIn("HH:MM", dlg.property("errorText"))
        self.assertTrue(dlg.property("opened"))
        working = _py(dlg.property("working"))
        working["schedule"][0]["start"] = "21:30"
        dlg.setProperty("working", working)
        QMetaObject.invokeMethod(dlg, "save")
        self._wait(400)
        self.assertFalse(dlg.property("visible"))
        self.assertEqual(self.svc.raw("bandwidth_schedules")[0]["start"], "21:30")

    def test_message_host_shows_python_dialogs_and_answers(self):
        from PySide6.QtCore import QObject
        got = []
        self.qml.dialogs.confirm("Clear everything", "Really?", lambda: got.append(1), yes="Clear", destructive=True)
        self._wait(500)
        host = self.qml.window.findChild(QObject, "messageHost")
        self.assertTrue(host.property("opened"))
        self.assertEqual(_py(host.property("spec"))["title"], "Clear everything")
        host.setProperty("answered", False)
        from PySide6.QtCore import QMetaObject, Q_ARG
        QMetaObject.invokeMethod(host, "answer", Q_ARG("QVariant", "Clear"))
        self._wait(300)
        self.assertEqual(got, [1])
        self.assertFalse(host.property("visible"))


for _name in dir(_SettingsAndEditorsChecks):
    if _name.startswith("test_") or _name == "_shown":
        setattr(QmlShellTests, _name if _name != "test_loaded_cleanly" else "test_settings_editors_loaded_cleanly",
                getattr(_SettingsAndEditorsChecks, _name))


class QueueParityTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from application.queue_service import QueueService
        from bridge.queue_bridge import QueueBridge
        from core.queue_manager import QueueManager
        self.manager = QueueManager()
        self.manager._try_start_next = lambda: None
        self.svc = QueueService(self.manager, tempfile.mkdtemp())
        self.bridge = QueueBridge(self.svc)
        for n in ("a", "b", "c"):
            self.svc.add_url(f"https://example.com/watch?v={n}")
        APP.processEvents()

    def _ids(self):
        return list(self.manager.queue_items)

    def test_move_and_priority(self):
        ids = self._ids()
        self.bridge.act(ids[2], "move_top")
        self.assertEqual(list(self.manager.pending_ids)[0], ids[2])
        APP.processEvents()
        self.assertEqual(self.bridge._model._rows[0]["itemId"], ids[2])      # the list follows the new order
        self.bridge.act(ids[0], "priority_High")
        self.assertEqual(self.manager.queue_items[ids[0]]["priority"], "High")

    def test_remove_failed_and_clear_completed(self):
        ids = self._ids()
        self.manager.queue_items[ids[0]]["status"] = "Failed"
        self.manager.queue_items[ids[1]]["status"] = "Done"
        seen = []
        self.bridge.message.connect(seen.append)
        self.bridge.removeFailed()
        self.assertEqual(len(self.manager.queue_items), 2)
        self.assertIn("Removed 1 item", self.bridge.undoText)       # removals can be undone
        self.bridge.clearCompleted()
        self.assertEqual(len(self.manager.queue_items), 1)
        self.assertIn("Removed 1 item", self.bridge.undoText)
        self.bridge.undo()
        self.assertEqual(len(self.manager.queue_items), 2)

    def test_search_filters_rows(self):
        self.bridge._reload_rows()
        self.assertEqual(self.bridge.model.rowCount(), 3)
        self.bridge.setSearch("v=b")
        self.assertEqual(self.bridge.model.rowCount(), 1)
        self.bridge.setSearch("")
        self.assertEqual(self.bridge.model.rowCount(), 3)

    def test_copy_url_and_restart(self):
        from PySide6.QtGui import QGuiApplication
        ids = self._ids()
        self.bridge.act(ids[0], "copy_url")
        self.assertIn("v=a", QGuiApplication.clipboard().text())
        self.manager.queue_items[ids[1]]["status"] = "Failed"
        self.bridge.act(ids[1], "restart")
        self.assertNotEqual(self.manager.queue_items[ids[1]]["status"], "Failed")
