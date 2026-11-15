"""Browser extension files, native-messaging host and its registration (Qt-free)."""
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from core import browser_integration as bi
from core import native_host as nh
from core.api_server import ApiServer, ApiService
from core.mcp_server import ApiClient
from test_api_and_mcp import FakeBackend, TOKEN


def frame(obj):
    data = json.dumps(obj).encode()
    return struct.pack("<I", len(data)) + data


class ExtensionFilesTests(unittest.TestCase):
    def setUp(self):
        self.dir = ROOT / "extension"
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))

    def test_manifest_is_mv3_and_references_real_files(self):
        m = self.manifest
        self.assertEqual(m["manifest_version"], 3)
        self.assertIn("nativeMessaging", m["permissions"])
        refs = [m["background"]["service_worker"], m["action"]["default_popup"], *m["icons"].values(),
                *[j for c in m["content_scripts"] for j in c["js"]]]
        for ref in refs:
            self.assertTrue((self.dir / ref).is_file(), ref)

    def test_pinned_key_gives_a_stable_id(self):
        ext_id = bi.chromium_extension_id()
        self.assertRegex(ext_id, r"^[a-p]{32}$")
        self.assertEqual(ext_id, bi.extension_id(self.manifest["key"]))

    def test_extension_never_handles_the_api_token(self):
        for name in ("background.js", "content.js", "popup.js"):
            text = (self.dir / name).read_text(encoding="utf-8")
            self.assertNotIn("Authorization", text, name)
            self.assertNotIn("127.0.0.1", text, name)


class HostProtocolTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.server = ApiServer(ApiService(self.backend, TOKEN), port=0)
        port = self.server.start()
        self.addCleanup(self.server.stop)
        self.api = ApiClient(f"http://127.0.0.1:{port}", TOKEN)

    def test_framing_round_trip(self):
        out = io.BytesIO()
        nh.write_message(out, {"a": 1})
        self.assertEqual(nh.read_message(io.BytesIO(out.getvalue())), {"a": 1})
        self.assertIsNone(nh.read_message(io.BytesIO(b"")))
        self.assertIsNone(nh.read_message(io.BytesIO(b"\x05\x00\x00\x00ab")))     # truncated
        with self.assertRaises(ValueError):
            nh.read_message(io.BytesIO(struct.pack("<I", nh.MAX_MESSAGE + 1)))

    def test_serve_status_add_and_errors(self):
        stdin = io.BytesIO(frame({"type": "status"}) + frame({"type": "add", "urls": ["https://example.com/v"]})
                           + frame({"type": "add", "urls": ["javascript:alert(1)"]}) + frame({"type": "bogus"})
                           + frame({"type": "add", "urls": []}))
        stdout = io.BytesIO()
        nh.serve(stdin, stdout, self.api)
        replies, buf = [], io.BytesIO(stdout.getvalue())
        while True:
            r = nh.read_message(buf)
            if r is None:
                break
            replies.append(r)
        self.assertEqual(len(replies), 5)
        self.assertTrue(replies[0]["ok"])
        self.assertEqual(replies[0]["status"]["version"], "9.9")
        self.assertTrue(replies[1]["ok"])
        self.assertEqual(self.backend.added[0][0], ["https://example.com/v"])
        self.assertFalse(replies[2]["ok"])
        self.assertFalse(replies[3]["ok"])
        self.assertFalse(replies[4]["ok"])

    def test_app_closed_gives_a_clear_error(self):
        dead = ApiClient("http://127.0.0.1:1", TOKEN)
        reply = nh.handle({"type": "status"}, dead)
        self.assertFalse(reply["ok"])
        self.assertIn("not reachable", reply["error"])

    def test_wrong_token_is_reported(self):
        bad = ApiClient(self.api.base, "wrong")
        self.assertIn("401", nh.handle({"type": "queue"}, bad)["error"])


class MainEntryPointTests(unittest.TestCase):
    def test_native_host_flag_answers_without_starting_the_gui(self):
        import subprocess
        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        port = server.start()
        self.addCleanup(server.stop)
        env = dict(os.environ, MDU_API_TOKEN=TOKEN, MDU_API_PORT=str(port))
        done = subprocess.run([sys.executable, str(ROOT / "src" / "ui" / "main.py"), "--native-host"],
                              input=frame({"type": "status"}), capture_output=True, env=env, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr)
        reply = nh.read_message(io.BytesIO(done.stdout))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["status"]["version"], "9.9")


class InstallTests(unittest.TestCase):
    def test_manifests_and_launcher(self):
        d = Path(tempfile.mkdtemp())
        written = bi.install(d)
        self.assertEqual(set(written), {"Chrome", "Edge", "Brave", "Firefox"})
        chrome = json.loads(Path(written["Chrome"]).read_text())
        self.assertEqual(chrome["name"], "com.mdu.host")
        self.assertEqual(chrome["allowed_origins"], [f"chrome-extension://{bi.chromium_extension_id()}/"])
        self.assertTrue(Path(chrome["path"]).is_file())
        self.assertIn("--native-host", Path(chrome["path"]).read_text())
        fx = json.loads(Path(written["Firefox"]).read_text())
        self.assertEqual(fx["allowed_extensions"], [bi.FIREFOX_ID])
        self.assertNotIn("allowed_origins", fx)


if __name__ == "__main__":
    unittest.main()
