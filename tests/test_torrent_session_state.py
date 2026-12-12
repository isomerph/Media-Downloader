"""The torrent engine keeps its DHT routing table between runs and survives a missing or damaged state file."""

import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401  (puts src/ on sys.path)
from core.downloads import torrent as T

NO_NETWORK = {
    "dht": False,
    "lsd": False,
    "upnp": False,
    "natpmp": False,
    "listen_port": 0,
    "network_interface": "127.0.0.1",
}


@unittest.skipIf(T.lt is None, "libtorrent is not installed")
class SessionStateTests(unittest.TestCase):
    def engine(self, folder):
        return T.TorrentEngine(Path(folder), {**NO_NETWORK, "save_path": folder})

    def test_the_state_is_written_and_read_back_on_the_next_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self.engine(tmp)
            first.shutdown(timeout=2)
            state = Path(tmp) / "session.state"
            self.assertTrue(state.exists() and state.stat().st_size > 0)
            second = self.engine(tmp)
            self.assertIsNotNone(second._saved_session_params())
            second.shutdown(timeout=2)

    def test_a_damaged_state_file_is_ignored(self):
        for junk in (b"", b"not bencode", b"d1:ai1ee", b"\xff" * 64):
            with self.subTest(junk=junk[:8]), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "session.state").write_bytes(junk)
                engine = self.engine(tmp)  # must start
                self.assertTrue(engine.session is not None)
                engine.shutdown(timeout=2)


if __name__ == "__main__":
    unittest.main()
