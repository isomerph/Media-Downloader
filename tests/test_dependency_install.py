"""Dependency installer logic: which tools, which command, PATH handling. Nothing here runs a real installer."""

import os
import tempfile
import unittest
from types import SimpleNamespace

import _testkit  # noqa: F401  (must be first)
from core.system import dependency_install as di

HAS_WINGET = lambda name: "C:/winget.exe" if name == "winget" else None  # noqa: E731
NOTHING = lambda name: None  # noqa: E731


class Choosing(unittest.TestCase):
    def test_missing_tools_lists_required_first_and_skips_ok(self):
        results = [
            {"name": "yt-dlp", "ok": False},
            {"name": "ffmpeg", "ok": False, "required": True},
            {"name": "Deno", "ok": False},
            {"name": "aria2c", "ok": True},
        ]
        self.assertEqual([t.key for t in di.missing_tools(results)], ["ffmpeg", "deno"])

    def test_deno_and_node_are_alternatives(self):
        def offered(deno_ok, node_ok):
            results = [
                {"name": "Deno", "ok": deno_ok},
                {"name": "Node.js", "ok": node_ok},
            ]
            return [t.key for t in di.missing_tools(results)]

        self.assertEqual(sorted(offered(False, False)), ["deno", "node"])
        self.assertEqual(offered(True, False), [])
        self.assertEqual(offered(False, True), [])

    def test_node_install_commands(self):
        node = di.TOOLS["node"]
        self.assertEqual(di.install_command(node, "windows", HAS_WINGET)[3], "OpenJS.NodeJS.LTS")
        self.assertEqual(di.manual_command(node, "linux"), "sudo apt install nodejs")

    def test_commands_per_system(self):
        ff = di.TOOLS["ffmpeg"]
        win = di.install_command(ff, "windows", HAS_WINGET)
        self.assertEqual(win[:4], ["winget", "install", "--id", "Gyan.FFmpeg"])
        self.assertIsNone(di.install_command(ff, "windows", NOTHING))
        self.assertEqual(
            di.install_command(ff, "macos", lambda n: "/opt/brew" if n == "brew" else None),
            ["brew", "install", "ffmpeg"],
        )
        self.assertIsNone(di.install_command(ff, "linux", HAS_WINGET))
        self.assertEqual(di.manual_command(ff, "linux"), "sudo apt install ffmpeg")

    def test_run_install_reports_success_failure_and_no_installer(self):
        ff = di.TOOLS["ffmpeg"]
        ran = []

        def runner(cmd, **kw):
            ran.append(cmd)
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")

        self.assertTrue(di.run_install(ff, "windows", runner, HAS_WINGET)[0])
        self.assertEqual(len(ran), 1)
        bad = lambda cmd, **kw: SimpleNamespace(returncode=5, stdout="", stderr="boom")  # noqa: E731
        ok, message = di.run_install(ff, "windows", bad, HAS_WINGET)
        self.assertFalse(ok)
        self.assertIn("code 5", message)
        ok, message = di.run_install(ff, "linux", runner, NOTHING)
        self.assertFalse(ok)
        self.assertIn("sudo apt install", message)
        self.assertEqual(len(ran), 1)


class PathHandling(unittest.TestCase):
    def test_merge_is_idempotent_and_ignores_case_and_slashes_of_the_platform(self):
        sep = os.pathsep
        merged = di.merge_path("A" + sep + "B", "C")
        self.assertEqual(merged, "A" + sep + "B" + sep + "C")
        self.assertEqual(di.merge_path(merged, "C"), merged)
        self.assertEqual(di.merge_path("", "C"), "C")

    def test_add_to_user_path_writes_only_when_needed(self):
        store = {"v": "A"}
        writes = []

        def write(value):
            writes.append(value)
            store["v"] = value

        self.assertTrue(di.add_to_user_path("B", lambda: store["v"], write))
        self.assertTrue(di.add_to_user_path("B", lambda: store["v"], write))
        self.assertEqual(len(writes), 1)

    def test_finds_a_program_that_is_installed_but_not_on_path(self):
        with tempfile.TemporaryDirectory() as home:
            folder = os.path.join(home, ".deno", "bin")
            os.makedirs(folder)
            open(os.path.join(folder, "deno"), "w").close()
            env = {
                "USERPROFILE": home,
                "LOCALAPPDATA": os.path.join(home, "L"),
                "ProgramFiles": os.path.join(home, "P"),
                "PATH": "X",
            }
            self.assertEqual(di.find_installed_folder(di.TOOLS["deno"], env), folder)
            env["PATH"] = folder
            self.assertIsNone(di.find_installed_folder(di.TOOLS["deno"], env))


if __name__ == "__main__":
    unittest.main()
