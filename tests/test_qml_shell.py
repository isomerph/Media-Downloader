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
