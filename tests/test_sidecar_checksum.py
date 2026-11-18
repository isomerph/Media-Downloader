import hashlib
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from core.utils import find_sidecar_checksum, parse_checksum_text  # noqa: E402

BODY = b"hello sidecar"
DIGEST = hashlib.sha256(BODY).hexdigest()
OTHER = "b" * 64


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        files = {"/f.bin": BODY, "/f.bin.sha256": f"{DIGEST}  f.bin\n".encode(),
                 "/g.bin.sha256sum": f"{OTHER} *other.bin\n{DIGEST} *g.bin\n".encode()}
        data = files.get(self.path.split("?")[0])
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ParseTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(parse_checksum_text(f"{DIGEST}  a.bin", "a.bin"), DIGEST)
        self.assertEqual(parse_checksum_text(f"SHA256 (a.bin) = {DIGEST}", "a.bin"), DIGEST)
        self.assertEqual(parse_checksum_text(DIGEST + "\n", "a.bin"), DIGEST)

    def test_never_wrong_file(self):
        self.assertEqual(parse_checksum_text(f"{DIGEST}  x.bin\n{OTHER}  y.bin", "a.bin"), "")
        self.assertEqual(parse_checksum_text(f"{DIGEST}  x.bin", "a.bin"), "")
        self.assertEqual(parse_checksum_text("garbage", "a.bin"), "")


class FindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_sha256_file(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/f.bin?x=1"), DIGEST)

    def test_sha256sum_picks_matching_line(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/g.bin"), DIGEST)

    def test_missing(self):
        self.assertEqual(find_sidecar_checksum(self.base + "/none.bin"), "")


if __name__ == "__main__":
    unittest.main()
