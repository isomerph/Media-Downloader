"""
Part 7 tests: status chip, card progress, count-up numbers, and their wiring
into the queue card and statistics tiles. Offscreen; no network.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MD_REDUCED_MOTION"] = "1"
import _qt_test_setup  # noqa: F401  (sets up import paths)

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import motion
import theme
import ui_kit
from status_widgets import (
    CardProgress, CountUpLabel, StatusChip, format_number, parse_number, tone_colors, tone_for_status,
)

app = None


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_stylesheet("light"))
    ui_kit.set_theme("light")
    motion.reset_cache()


def _motion(on):
    os.environ["MD_REDUCED_MOTION"] = "0" if on else "1"
    motion.reset_cache()


class Tones(unittest.TestCase):
    def test_mapping(self):
        for status, tone in (("Downloading", "active"), ("Verifying", "active"), ("Done", "success"),
                             ("Completed", "success"), ("Failed", "error"), ("Paused", "warning"),
                             ("Canceled", "warning"), ("Queued", "neutral"), ("", "neutral"), (None, "neutral")):
            self.assertEqual(tone_for_status(status), tone, status)

    def test_colours_exist_in_both_themes(self):
        for theme_name in ("light", "dark"):
            ui_kit.set_theme(theme_name)
            for tone in ("active", "success", "error", "warning", "neutral", "bogus"):
                bg, fg = tone_colors(tone)
                self.assertTrue(bg.isValid() and fg.isValid())
        ui_kit.set_theme("light")


class Chip(unittest.TestCase):
    def test_label_api_and_tone(self):
        chip = StatusChip("Done")
        self.addCleanup(chip.deleteLater)
        self.assertEqual(chip.text(), "Done")
        chip.setText("Failed")
        chip.set_tone("error")
        self.assertEqual((chip.text(), chip.tone()), ("Failed", "error"))
        self.assertGreater(chip.sizeHint().width(), 40)

    def test_renders_non_blank_in_both_themes(self):
        for name in ("light", "dark"):
            ui_kit.set_theme(name)
            chip = StatusChip("Downloading", "active")
            chip.resize(chip.sizeHint())
            image = chip.grab().toImage()
            self.assertGreater(image.width(), 0)
            colours = {image.pixelColor(x, image.height() // 2).rgba() for x in range(0, image.width(), 3)}
            self.assertGreater(len(colours), 1, name)
        ui_kit.set_theme("light")

    def test_empty_text_paints_nothing(self):
        chip = StatusChip("")
        chip.resize(60, 20)
        self.assertFalse(chip.grab().isNull())


class Progress(unittest.TestCase):
    def test_qprogressbar_api(self):
        bar = CardProgress()
        self.addCleanup(bar.deleteLater)
        bar.setRange(0, 100)
        bar.setTextVisible(False)
        bar.setValue(42)
        self.assertEqual(bar.value(), 42)
        self.assertEqual((bar.minimum(), bar.maximum()), (0, 100))
        bar.setValue(150)
        self.assertEqual(bar.value(), 100)
        self.assertEqual(bar.height(), 14)

    def test_flat_unless_waving(self):
        bar = CardProgress()
        self.addCleanup(bar.deleteLater)
        bar.set_waving(False)
        bar.setValue(30)
        self.assertEqual(bar._amp.target, 0.0)
        bar.set_waving(True)
        self.assertEqual(bar._amp.target, 1.0)


class Numbers(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_number("1,204"), ("", 1204.0, 0, ""))
        self.assertEqual(parse_number("3.4 GB"), ("", 3.4, 1, " GB"))
        self.assertEqual(parse_number("87%"), ("", 87.0, 0, "%"))
        self.assertEqual(parse_number("~12 MB/s"), ("~", 12.0, 0, " MB/s"))
        for bad in ("-", "", "n/a", None):
            self.assertIsNone(parse_number(bad))

    def test_format(self):
        self.assertEqual(format_number(1204.0, 0, True), "1,204")
        self.assertEqual(format_number(3.4, 1, False), "3.4")

    def test_reduced_motion_is_instant_and_exact(self):
        label = CountUpLabel("-")
        label.animate_to("1,204")
        self.assertEqual(label.text(), "1,204")
        label.animate_to("87%")
        self.assertEqual(label.text(), "87%")

    def test_counts_up_when_visible_and_lands_exactly(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("0")
        label.show()
        label.animate_to("1,000")
        QTest.qWait(60)
        mid = parse_number(label.text())
        self.assertIsNotNone(mid)
        self.assertLess(mid[1], 1000)
        QTest.qWait(700)
        self.assertEqual(label.text(), "1,000")
        label.close()

    def test_retarget_and_unit_change_do_not_glitch(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("5 MB")
        label.show()
        label.animate_to("2.0 GB")                # unit changed: no interpolation
        self.assertEqual(label.text(), "2.0 GB")
        label.animate_to("3.0 GB")
        label.animate_to("4.0 GB")                # retarget mid-flight
        label.finish_now()
        self.assertEqual(label.text(), "4.0 GB")
        label.animate_to("-")
        self.assertEqual(label.text(), "-")
        label.close()

    def test_hidden_label_skips_animation(self):
        _motion(True)
        self.addCleanup(_motion, False)
        label = CountUpLabel("1")
        label.animate_to("500")
        self.assertEqual(label.text(), "500")


class Wiring(unittest.TestCase):
    def test_queue_card_uses_new_widgets(self):
        from queue_widget import QueueItemCard
        card = QueueItemCard("x")
        self.addCleanup(card.deleteLater)
        card.update_from_item({"status": "Downloading", "title": "T", "percentage": 42})
        self.assertIsInstance(card.status_chip, StatusChip)
        self.assertEqual(card.status_chip.tone(), "active")
        self.assertEqual(card.progress_bar.value(), 42)
        self.assertEqual(card.progress_bar._amp.target, 1.0)
        card.update_from_item({"status": "Paused", "title": "T", "percentage": 42})
        self.assertEqual(card.progress_bar._amp.target, 0.0)
        card.update_from_item({"status": "Done", "title": "T"})
        self.assertEqual(card.status_chip.tone(), "success")
        self.assertEqual(card.progress_bar.value(), 100)
        card.update_from_item({"status": "Failed", "title": "T", "error": "boom"})
        self.assertEqual(card.status_chip.tone(), "error")
        self.assertIn("Failed", card.status_chip.text())

    def test_kpi_card_counts(self):
        from stats_dashboard import KpiCard
        kpi = KpiCard("Downloads")
        self.addCleanup(kpi.deleteLater)
        kpi.set_value("1,204")
        self.assertEqual(kpi.value_label.text(), "1,204")
        kpi.set_value("-")
        self.assertEqual(kpi.value_label.text(), "-")


if __name__ == "__main__":
    unittest.main()