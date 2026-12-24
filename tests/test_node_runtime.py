"""Node.js as the JavaScript runtime for yt-dlp when Deno is missing."""

import unittest
from unittest import mock

import _testkit  # noqa: F401
from core import utils


class NodeRuntimeTests(unittest.TestCase):
    def setUp(self):
        utils._NODE_VERSIONS.clear()
        self.addCleanup(utils._NODE_VERSIONS.clear)

    def version(self, major, line=None):
        utils._NODE_VERSIONS["/n/node"] = (major, line or f"v{major}.1.0")

    def test_deno_wins_when_both_exist(self):
        self.version(22)
        with (
            mock.patch.object(utils, "find_bundled_deno", return_value="/d/deno"),
            mock.patch.object(utils, "find_bundled_node", return_value="/n/node"),
        ):
            self.assertEqual(utils.resolve_optional_ydl_extras()["js_runtimes"], {"deno": {"path": "/d/deno"}})

    def test_new_node_is_used_when_deno_is_missing(self):
        self.version(20)
        with (
            mock.patch.object(utils, "find_bundled_deno", return_value=None),
            mock.patch.object(utils, "find_bundled_node", return_value="/n/node"),
        ):
            self.assertEqual(utils.resolve_optional_ydl_extras()["js_runtimes"], {"node": {"path": "/n/node"}})

    def test_old_node_is_not_used_and_the_check_says_why(self):
        self.version(18)
        with (
            mock.patch.object(utils, "find_bundled_deno", return_value=None),
            mock.patch.object(utils, "find_bundled_node", return_value="/n/node"),
        ):
            self.assertNotIn("js_runtimes", utils.resolve_optional_ydl_extras())
            ok, detail = utils.check_node()
        self.assertFalse(ok)
        self.assertIn("20 or newer", detail)

    def test_no_runtime_means_no_setting(self):
        with (
            mock.patch.object(utils, "find_bundled_deno", return_value=None),
            mock.patch.object(utils, "find_bundled_node", return_value=None),
        ):
            self.assertNotIn("js_runtimes", utils.resolve_optional_ydl_extras())
            self.assertFalse(utils.check_node()[0])

    def test_version_parsing(self):
        done = mock.Mock(returncode=0, stdout="v22.11.0\n", stderr="")
        with mock.patch.object(utils.subprocess, "run", return_value=done):
            self.assertEqual(utils.node_major_version("/x/node"), (22, "v22.11.0"))
        with mock.patch.object(utils.subprocess, "run", side_effect=OSError("no")):
            self.assertEqual(utils.node_major_version("/y/node")[0], 0)

    def test_the_dependency_check_lists_node_as_optional(self):
        with mock.patch.object(utils, "find_bundled_node", return_value=None):
            rows = {r["name"]: r for r in utils.run_dependency_checks("/tmp")}
        self.assertFalse(rows["Node.js"]["required"])


if __name__ == "__main__":
    unittest.main()
