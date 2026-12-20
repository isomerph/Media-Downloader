import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

import _testkit  # noqa: F401
from core.net import grabber as G
from core.net import rendered_page as R


class FindBrowserTests(unittest.TestCase):
    def test_windows_prefers_edge_in_program_files(self):
        env = {"ProgramFiles": "C:/PF", "ProgramFiles(x86)": "C:/PF86", "LocalAppData": "C:/L"}
        seen = []

        def exists(path):
            seen.append(path)
            return path.replace("\\", "/").endswith("Edge/Application/msedge.exe") and "PF86" in path

        found = R.find_browser(env, "win32", exists=exists)
        self.assertTrue(found.replace("\\", "/").endswith("PF86/Microsoft/Edge/Application/msedge.exe"), found)

    def test_none_found_gives_empty(self):
        self.assertEqual(R.find_browser({}, "win32", exists=lambda p: False), "")
        self.assertEqual(R.find_browser({}, "linux", which=lambda n: None), "")
        self.assertEqual(
            R.find_browser({}, "linux", which=lambda n: "/usr/bin/chromium" if n == "chromium" else None),
            "/usr/bin/chromium",
        )


class CommandTests(unittest.TestCase):
    def test_command_is_a_list_with_isolated_profile_and_url_last(self):
        cmd = R.build_command("/b", "https://a.test/x?y=1", "/tmp/p", proxy="http://p:1")
        self.assertIn("--dump-dom", cmd)
        self.assertIn("--user-data-dir=/tmp/p", cmd)
        self.assertIn("--incognito", cmd)
        self.assertIn("--proxy-server=http://p:1", cmd)
        self.assertEqual(cmd[-2:], ["--", "https://a.test/x?y=1"])


class RenderTests(unittest.TestCase):
    def test_rendered_html_is_returned_and_links_found(self):
        html = b'<html><body><a href="/file.zip">f</a></body></html>'
        run = mock.Mock(return_value=SimpleNamespace(stdout=html))
        with mock.patch("core.utils._is_public_http_url", return_value=(True, "")):
            text = R.render_html("https://a.test/", browser="/b", run=run)
        self.assertIn("file.zip", text)
        self.assertEqual(run.call_args.args[0][0], "/b")
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertEqual([l.url for l in G.extract_links(text, "https://a.test/")], ["https://a.test/file.zip"])

    def test_private_address_is_refused_without_a_proxy(self):
        run = mock.Mock()
        with self.assertRaises(R.RenderError):
            R.render_html("http://127.0.0.1:8080/", browser="/b", run=run)
        run.assert_not_called()

    def test_no_browser_timeout_and_empty_output_are_plain_errors(self):
        with mock.patch("core.utils._is_public_http_url", return_value=(True, "")):
            with mock.patch.object(R, "find_browser", return_value=""):
                with self.assertRaisesRegex(R.RenderError, "No Edge"):
                    R.render_html("https://a.test/")

            def slow(*a, **k):
                raise subprocess.TimeoutExpired("b", 1)

            with self.assertRaisesRegex(R.RenderError, "too long"):
                R.render_html("https://a.test/", browser="/b", run=slow)
            with self.assertRaisesRegex(R.RenderError, "empty"):
                R.render_html("https://a.test/", browser="/b", run=lambda *a, **k: SimpleNamespace(stdout=b""))

    def test_non_http_address_is_refused(self):
        with self.assertRaises(R.RenderError):
            R.render_html("file:///etc/passwd", browser="/b", run=mock.Mock())

    def test_grab_page_render_goes_through_the_browser(self):
        with mock.patch.object(R, "render_html", return_value='<a href="/a.zip">a</a>') as render:
            links = G.grab_page("https://a.test/", render=True)
        render.assert_called_once()
        self.assertEqual([l.url for l in links], ["https://a.test/a.zip"])
        with mock.patch.object(R, "render_html", side_effect=R.RenderError("No Edge")):
            with self.assertRaises(G.GrabError):
                G.grab_page("https://a.test/", render=True)


if __name__ == "__main__":
    unittest.main()
