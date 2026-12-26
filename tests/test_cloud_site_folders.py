"""Cloud upload follow-ups (F3): a folder per site, and the upload's state on the queue entry."""

import unittest
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, validate_settings
from core.downloads.queue_manager import QueueManager
from core.system import rclone as R


class SiteFolderTests(unittest.TestCase):
    def test_lines_are_parsed_and_bad_ones_ignored(self):
        text = "# comment\nExample.com = Videos\nwww.site.org=Music/Pop\nnofolder=\n=x\nbad=../up\nno equals\n"
        self.assertEqual(R.parse_site_folders(text), {"example.com": "Videos", "site.org": "Music/Pop"})
        self.assertEqual(R.parse_site_folders("a.com=x\\y\\"), {"a.com": "x/y"})

    def test_the_folder_is_added_for_the_site_and_its_subdomains(self):
        folders = {"example.com": "Videos"}
        self.assertEqual(R.site_destination("gd:Downloads", "example.com", folders), "gd:Downloads/Videos")
        self.assertEqual(R.site_destination("gd:Downloads", "www.example.com", folders), "gd:Downloads/Videos")
        self.assertEqual(R.site_destination("gd:Downloads", "cdn.example.com", folders), "gd:Downloads/Videos")
        self.assertEqual(R.site_destination("gd:", "example.com", folders), "gd:Videos")

    def test_other_sites_and_lookalikes_keep_the_destination(self):
        folders = {"example.com": "Videos"}
        for host in ("", "other.org", "notexample.com", "example.com.evil.org"):
            self.assertEqual(R.site_destination("gd:D", host, folders), "gd:D", host)

    def test_the_most_specific_site_wins(self):
        folders = {"example.com": "All", "music.example.com": "Music"}
        self.assertEqual(R.site_destination("gd:D", "music.example.com", folders), "gd:D/Music")
        self.assertEqual(R.site_destination("gd:D", "video.example.com", folders), "gd:D/All")

    def test_the_setting_is_checked_and_never_exported(self):
        self.assertEqual(validate_settings({})["cloud_site_folders"], "")
        self.assertEqual(len(validate_settings({"cloud_site_folders": "x" * 9000})["cloud_site_folders"]), 4000)
        from core.base import _DOWNLOAD_SETTINGS_SECRET_KEYS as secret

        self.assertIn("cloud_site_folders", secret)


class UploadStateTests(unittest.TestCase):
    def setUp(self):
        self.after = []

        def immediately(fn, *args, on_done=None, on_error=None, **kwargs):
            on_done(fn(*args))

        patcher = mock.patch("core.downloads.completion.run_in_background", immediately)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = QueueManager(scheduler=SynchronousScheduler())
        self.m.set_cloud_upload_provider(lambda: (True, "gd:Base", "copy"))
        self.item = {"title": "T", "file_path": "/f.mp4", "status": "Done", "domain": "example.com", "private": False}
        self.m.queue_items["i1"] = self.item
        self.seen = []
        self.m.item_changed.connect(lambda i: self.seen.append(self.item.get("cloud_state")))

    def run_upload(self, result):
        with mock.patch.object(R, "upload_file", return_value=result) as up:
            self.m._completion._maybe_upload_to_cloud(self.item)
        return up

    def test_state_goes_uploading_then_uploaded_with_timeline_notes(self):
        self.run_upload((True, "gd:Base"))
        self.assertEqual(self.seen, ["uploading", "uploaded"])
        texts = [e["text"] for e in self.m.activity.events("i1")]
        self.assertEqual(len(texts), 2)
        self.assertIn("Uploading to gd:Base", texts[0])
        self.assertIn("finished", texts[1])

    def test_a_failure_shows_as_failed_and_keeps_the_reason_in_the_timeline(self):
        self.run_upload((False, "no space"))
        self.assertEqual(self.item["cloud_state"], "failed")
        self.assertIn("no space", self.m.activity.events("i1")[-1]["text"])

    def test_the_site_folder_is_used_for_the_upload(self):
        self.m.set_cloud_site_folders_provider(lambda: "example.com = Videos")
        up = self.run_upload((True, "x"))
        up.assert_called_once_with("/f.mp4", "gd:Base/Videos", "copy")

    def test_a_broken_folder_provider_still_uploads_to_the_base_destination(self):
        def broken():
            raise ValueError("boom")

        self.m.set_cloud_site_folders_provider(broken)
        up = self.run_upload((True, "x"))
        up.assert_called_once_with("/f.mp4", "gd:Base", "copy")

    def test_the_queue_shows_the_state(self):
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        from ui.queue_view.lists_queue_cards import _status_display

        item = {"status": "Done"}
        self.assertIn("Done", _status_display(item))
        for state, word in (("uploading", "Uploading"), ("uploaded", "Uploaded"), ("failed", "Upload failed")):
            item["cloud_state"] = state
            self.assertIn(word, _status_display(item))
        item["status"] = "Failed"  # the state is only shown on a finished download
        self.assertNotIn("Upload", _status_display(item))


if __name__ == "__main__":
    unittest.main()
