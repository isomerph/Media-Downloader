import os
import stat
import tempfile
import unittest

import _testkit  # noqa: F401
from core.net.cookie_files import read_netscape_cookiefile, write_netscape_cookiefile


def _cookie(**extra):
    base = {"domain": ".example.org", "path": "/", "secure": True, "expiry": 2000000000, "name": "sid", "value": "v1"}
    base.update(extra)
    return base


class CookieFileTests(unittest.TestCase):
    def _roundtrip(self, cookies):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.txt")
            write_netscape_cookiefile(cookies, path)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            return read_netscape_cookiefile(path), mode

    def test_http_only_and_session_cookies_survive(self):
        back, _ = self._roundtrip([_cookie(http_only=True), _cookie(name="s", value="x", expiry=0)])
        self.assertEqual(
            [(c["name"], c["http_only"], c["expiry"]) for c in back], [("sid", True, 2000000000), ("s", False, 0)]
        )

    def test_rows_with_tabs_or_newlines_are_dropped_not_injected(self):
        back, _ = self._roundtrip([_cookie(value="a\tb"), _cookie(name="n", value="x\nfake\tline"), _cookie(name="ok")])
        self.assertEqual([c["name"] for c in back], ["ok"])

    def test_file_is_owner_only(self):
        _, mode = self._roundtrip([_cookie()])
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(mode & 0o077, 0)

    def test_hostile_expiry_becomes_a_session_cookie(self):
        back, _ = self._roundtrip([_cookie(expiry=float("inf")), _cookie(name="b", expiry="junk")])
        self.assertEqual([c["expiry"] for c in back], [0, 0])


class ToolDiscoveryTests(unittest.TestCase):
    def test_each_tool_is_found_independently_with_path_fallback(self):
        from unittest.mock import patch

        from core.utils import _find_binary

        suffix = ".exe" if os.name == "nt" else ""
        with tempfile.TemporaryDirectory() as bundled, tempfile.TemporaryDirectory() as on_path:
            for folder, name in ((bundled, "mdtool_a"), (on_path, "mdtool_b")):
                path = os.path.join(folder, name + suffix)
                with open(path, "w") as handle:
                    handle.write("x")
                os.chmod(path, 0o755)
            env = {"MD_BIN_DIR": bundled, "PATH": on_path, "PATHEXT": ".EXE"}
            with patch.dict(os.environ, env):
                self.assertTrue(_find_binary("mdtool_a").startswith(bundled))
                self.assertTrue(_find_binary("mdtool_b").startswith(on_path))
                self.assertIsNone(_find_binary("mdtool_missing"))


if __name__ == "__main__":
    unittest.main()
