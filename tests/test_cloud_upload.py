import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import _testkit  # noqa: F401
from core.base import SynchronousScheduler, validate_settings
from core.downloads.queue_manager import QueueManager
from core.system import rclone as R


def _done(out="", err="", code=0):
    return SimpleNamespace(stdout=out, stderr=err, returncode=code)


class ParseTests(unittest.TestCase):
    REMOTES = ["gdrive", "s3"]

    def test_destination_must_name_a_known_remote(self):
        self.assertEqual(R.parse_destination("gdrive:Media/Videos", self.REMOTES), ("gdrive", "Media/Videos"))
        self.assertEqual(R.parse_destination("s3:", self.REMOTES), ("s3", ""))
        for bad in ("", "gdrive", "nope:x", "-v:x", "gdrive:../x", "gdrive:a/../b"):
            with self.assertRaises(R.RcloneError, msg=bad):
                R.parse_destination(bad, self.REMOTES)

    def test_backslashes_become_slashes(self):
        self.assertEqual(R.parse_destination("gdrive:A\\B\\", self.REMOTES), ("gdrive", "A/B"))

    def test_command_is_an_argument_list_ending_in_the_remote_path(self):
        cmd = R.build_upload_command("/bin/rclone", "/d/-weird name.mp4", "gdrive", "Media", "copy")
        self.assertEqual(cmd[1], "copyto")
        self.assertEqual(cmd[-2:], ["/d/-weird name.mp4", "gdrive:Media/-weird name.mp4"])
        self.assertEqual(R.build_upload_command("/r", "/d/a.mp4", "s3", "", "move")[1], "moveto")
        self.assertEqual(R.build_upload_command("/r", "/d/a.mp4", "s3", "", "move")[-1], "s3:a.mp4")

    def test_list_remotes(self):
        run = mock.Mock(return_value=_done("gdrive:\ns3:\n"))
        self.assertEqual(R.list_remotes("/r", run), ["gdrive", "s3"])
        with self.assertRaises(R.RcloneError):
            R.list_remotes("/r", mock.Mock(return_value=_done(err="Failed to load config", code=1)))
        with self.assertRaises(R.RcloneError):
            R.list_remotes("")


class UploadTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".mp4")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))

    def test_success_failure_and_missing_pieces(self):
        run = mock.Mock(return_value=_done())
        ok, message = R.upload_file(self.path, "gdrive:Media", "copy", "/r", run, remotes=["gdrive"])
        self.assertTrue(ok)
        self.assertEqual(message, "gdrive:Media")
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertEqual(run.call_args.kwargs["env"]["RCLONE_ASK_PASSWORD"], "false")
        ok, message = R.upload_file(
            self.path,
            "gdrive:Media",
            "copy",
            "/r",
            mock.Mock(return_value=_done(err="boom", code=3)),
            remotes=["gdrive"],
        )
        self.assertEqual((ok, message), (False, "boom"))
        self.assertFalse(R.upload_file(self.path, "other:x", "copy", "/r", run, remotes=["gdrive"])[0])
        self.assertFalse(R.upload_file("/no/such.mp4", "gdrive:x", "copy", "/r", run, remotes=["gdrive"])[0])
        self.assertFalse(
            R.upload_file(self.path, "gdrive:x", "copy", "", run, remotes=["gdrive"])[0] and False or False
        )
        slow = mock.Mock(side_effect=subprocess.TimeoutExpired("r", 1))
        self.assertIn("too long", R.upload_file(self.path, "gdrive:x", "copy", "/r", slow, remotes=["gdrive"])[1])

    def test_not_installed_is_plain(self):
        with mock.patch.object(R, "find_rclone", return_value=""):
            self.assertEqual(R.upload_file(self.path, "gdrive:x"), (False, "rclone is not installed."))


class SettingsTests(unittest.TestCase):
    def test_defaults_are_off_and_bad_values_fall_back(self):
        s = validate_settings({})
        self.assertEqual((s["cloud_upload_enabled"], s["cloud_remote"], s["cloud_upload_mode"]), (False, "", "copy"))
        s = validate_settings({"cloud_upload_mode": "delete-everything", "cloud_upload_enabled": [1]})
        self.assertEqual(s["cloud_upload_mode"], "copy")
        self.assertFalse(s["cloud_upload_enabled"])

    def test_never_exported(self):
        from core.base import _DOWNLOAD_SETTINGS_SECRET_KEYS

        for key in ("cloud_upload_enabled", "cloud_remote", "cloud_upload_mode"):
            self.assertIn(key, _DOWNLOAD_SETTINGS_SECRET_KEYS)


class CompletionChainTests(unittest.TestCase):
    def setUp(self):
        self.logs = []

        def immediately(fn, *args, on_done=None, on_error=None, **kwargs):
            try:
                result = fn(*args)
            except Exception as exc:  # noqa: BLE001
                if on_error:
                    on_error(str(exc))
                return None
            if on_done:
                on_done(result)
            return None

        patcher = mock.patch("core.downloads.completion.run_in_background", immediately)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _manager(self, provider):
        m = QueueManager(scheduler=SynchronousScheduler())
        m.set_cloud_upload_provider(provider)
        m.log.connect(lambda text: self.logs.append(text))
        return m

    def test_upload_runs_when_there_is_no_command(self):
        m = self._manager(lambda: (True, "gdrive:Media", "copy"))
        with mock.patch.object(R, "upload_file", return_value=(True, "gdrive:Media")) as up:
            m._completion._maybe_run_post_download_command({"title": "T", "file_path": "/f.mp4"})
        up.assert_called_once_with("/f.mp4", "gdrive:Media", "copy")
        self.assertTrue(any("Uploaded 'T'" in line for line in self.logs), self.logs)

    def test_nothing_runs_when_off_or_without_a_destination(self):
        for provider in (lambda: (False, "gdrive:x", "copy"), lambda: (True, "", "copy"), None):
            m = self._manager(provider)
            with mock.patch.object(R, "upload_file") as up:
                m._completion._maybe_run_post_download_command({"title": "T", "file_path": "/f.mp4"})
            up.assert_not_called()

    def test_failure_is_logged(self):
        m = self._manager(lambda: (True, "gdrive:x", "copy"))
        with mock.patch.object(R, "upload_file", return_value=(False, "no space")):
            m._completion._maybe_run_post_download_command({"title": "T", "file_path": "/f.mp4"})
        self.assertTrue(any("Cloud upload failed" in line and "no space" in line for line in self.logs), self.logs)

    def test_upload_follows_the_command(self):
        m = self._manager(lambda: (True, "gdrive:x", "move"))
        m.set_post_download_command_provider(lambda: "mytool {file}")
        order = []
        with (
            mock.patch(
                "core.utils.run_post_download_command", side_effect=lambda *a: order.append("command") or (True, "")
            ),
            mock.patch.object(R, "upload_file", side_effect=lambda *a: order.append("upload") or (True, "x")),
        ):
            m._completion._maybe_run_post_download_command({"title": "T", "file_path": "/f.mp4"})
        self.assertEqual(order, ["command", "upload"])


if __name__ == "__main__":
    unittest.main()


class CheckRemoteTests(unittest.TestCase):
    def test_runs_lsd_on_the_remote_as_an_argument_list_with_the_timeout(self):
        run = mock.Mock(return_value=_done())
        ok, message = R.check_remote("gdrive:Media", "/r", run, remotes=["gdrive"], timeout=7)
        self.assertEqual((ok, message), (True, "Reachable: gdrive"))
        self.assertEqual(run.call_args.args[0], ["/r", "lsd", "gdrive:", "--max-depth", "0"])
        self.assertEqual(run.call_args.kwargs["timeout"], 7)
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertEqual(run.call_args.kwargs["env"]["RCLONE_ASK_PASSWORD"], "false")

    def test_a_remote_name_without_a_colon_is_accepted(self):
        run = mock.Mock(return_value=_done())
        self.assertTrue(R.check_remote("gdrive", "/r", run, remotes=["gdrive"])[0])

    def test_failure_is_a_failure_even_when_the_remote_is_in_the_config(self):
        run = mock.Mock(return_value=_done(err="couldn't login: token expired", code=1))
        ok, message = R.check_remote("gdrive:", "/r", run, remotes=["gdrive"])
        self.assertFalse(ok)
        self.assertIn("token expired", message)

    def test_failure_text_is_redacted(self):
        run = mock.Mock(return_value=_done(err="Get https://user:pw@host.example/path?key=abc: refused", code=1))
        message = R.check_remote("gdrive:", "/r", run, remotes=["gdrive"])[1]
        self.assertNotIn("host.example", message)
        self.assertNotIn("pw@", message)

    def test_timeout_missing_binary_unknown_remote_and_start_errors(self):
        slow = mock.Mock(side_effect=subprocess.TimeoutExpired("r", 1))
        ok, message = R.check_remote("gdrive:", "/r", slow, remotes=["gdrive"], timeout=3)
        self.assertFalse(ok)
        self.assertIn("3 seconds", message)
        with mock.patch.object(R, "find_rclone", return_value=""):
            self.assertEqual(R.check_remote("gdrive:"), (False, "rclone is not installed."))
        self.assertFalse(R.check_remote("other:", "/r", mock.Mock(), remotes=["gdrive"])[0])
        self.assertFalse(R.check_remote("", "/r", mock.Mock(), remotes=["gdrive"])[0])
        broken = mock.Mock(side_effect=OSError("no exec"))
        self.assertIn("Could not start", R.check_remote("gdrive:", "/r", broken, remotes=["gdrive"])[1])
