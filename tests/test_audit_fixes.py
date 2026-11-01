import _qt_test_setup  # noqa: F401
import unittest
from core import playlist_selection as ps, format_choice as fc, timer
from core.scheduler import SynchronousScheduler


class AuditFixes(unittest.TestCase):
    def test_nan_and_inf_durations_rejected(self):
        for bad in ("nan", "inf", "-inf"):
            for field in ("duration_min", "duration_max"):
                with self.assertRaises(ValueError):
                    ps.validate_filters(ps.PlaylistFilters(**{field: bad}), 5)

    def test_normal_durations_still_accepted(self):
        ps.validate_filters(ps.PlaylistFilters(duration_min="0", duration_max="3600.5"), 5)

    def test_non_numeric_height_does_not_crash(self):
        fmts = [{"format_id": "1", "height": "N/A", "ext": "mp4", "vcodec": "avc1", "acodec": "none"},
                {"format_id": "2", "height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "none"}]
        self.assertEqual(fc.available_heights(fmts), [720])
        fc.container_choices(fmts, 720)   # must not raise

    def test_timers_accept_delete_later(self):
        for cls in (timer.PeriodicTimer, timer.OneShotTimer):
            t = cls(60, lambda: None, SynchronousScheduler())
            t.start()
            thread = t._thread
            t.deleteLater()
            thread.join(2)          # OneShotTimer.stop() does not join
            self.assertFalse(t.is_active())


if __name__ == "__main__":
    unittest.main()