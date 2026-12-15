"""FFmpeg discovery and the minimum-version check."""

import subprocess
import unittest
from unittest import mock

import _testkit  # noqa: F401
from core import utils


def fake_run(first_line):
    return mock.Mock(return_value=subprocess.CompletedProcess([], 0, stdout=first_line + "\nmore\n", stderr=""))


class FfmpegCheckTests(unittest.TestCase):
    def check(self, first_line, bundled=None, which="/usr/bin/ffmpeg"):
        with (
            mock.patch.object(utils, "find_bundled_ffmpeg", return_value=bundled),
            mock.patch.object(utils.shutil, "which", return_value=which),
            mock.patch.object(utils.subprocess, "run", fake_run(first_line)),
        ):
            return utils.check_ffmpeg()

    def test_old_versions_are_reported_as_too_old(self):
        ok, message = self.check("ffmpeg version 4.4.2 Copyright (c) 2000-2021")
        self.assertFalse(ok)
        self.assertIn("older than the minimum", message)

    def test_supported_versions_pass(self):
        for line in ("ffmpeg version 5.0 Copyright", "ffmpeg version 6.1.1 Copyright", "ffmpeg version n7.1 Copyright"):
            self.assertTrue(self.check(line)[0], line)

    def test_n_prefixed_old_tag_is_still_read_as_a_version(self):
        self.assertFalse(self.check("ffmpeg version n4.3 Copyright")[0])

    def test_git_builds_without_a_number_are_accepted(self):
        self.assertTrue(self.check("ffmpeg version N-117000-gabcdef Copyright")[0])

    def test_missing_ffmpeg_says_what_stops_working(self):
        ok, message = self.check("", which=None)
        self.assertFalse(ok)
        self.assertIn("Not found", message)

    def test_a_bundled_copy_is_preferred_and_named(self):
        ok, message = self.check("ffmpeg version 6.0 x", bundled="/app/ffmpeg")
        self.assertTrue(ok)
        self.assertIn("Bundled", message)

    def test_a_binary_that_cannot_run_is_not_called_too_old(self):
        with (
            mock.patch.object(utils, "find_bundled_ffmpeg", return_value=None),
            mock.patch.object(utils.shutil, "which", return_value="/usr/bin/ffmpeg"),
            mock.patch.object(utils.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 5)),
        ):
            self.assertTrue(utils.check_ffmpeg()[0])


if __name__ == "__main__":
    unittest.main()
