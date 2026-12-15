"""The diagnostics bundle must never contain secrets: scan every file in it for planted canaries."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import _testkit  # noqa: F401
from core.system import diagnostics_bundle

CANARIES = (
    "CANARY-API-TOKEN-123456",
    "CANARY-PROXY-PASS",
    "CANARY-PROXY-USER",
    "secret-title-canary",
    "canary-private.example",
    "tok3n=canary-query",
)


class BundleSecretScan(unittest.TestCase):
    def test_no_canary_reaches_the_bundle(self):
        settings = {
            "api_token": CANARIES[0],
            "proxy_password": CANARIES[1],
            "proxy_username": CANARIES[2],
            "download_folder": "/home/canary-user/Videos",
        }
        queue = {
            "a": {
                "status": "Failed",
                "title": CANARIES[3],
                "url": f"https://{CANARIES[4]}/v?{CANARIES[5]}",
                "private": True,
            },
            "b": {
                "status": "Downloading",
                "title": CANARIES[3],
                "url": f"https://x.test/?{CANARIES[5]}",
                "percentage": 5,
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "app.log"
            log.write_text(
                f"GET https://{CANARIES[4]}/v?{CANARIES[5]} Authorization: Bearer {CANARIES[0]}\n"
                f"proxy http://{CANARIES[2]}:{CANARIES[1]}@proxy.test:8080 Cookie: sid=abcdef\n",
                encoding="utf-8",
            )
            target = str(Path(folder) / "bundle.zip")
            with patch.object(diagnostics_bundle, "_log_files", lambda: [log]):
                ok, _ = diagnostics_bundle.create_bundle(target, settings, queue)
            self.assertTrue(ok)
            with zipfile.ZipFile(target) as archive:
                blob = "\n".join(archive.read(name).decode("utf-8", "replace") for name in archive.namelist())
        for canary in CANARIES:
            self.assertNotIn(canary, blob, canary)
        self.assertNotIn("sid=abcdef", blob)

    def test_preview_lists_every_file_without_values(self):
        text = diagnostics_bundle.describe_bundle_contents({"api_token": CANARIES[0]}, {})
        self.assertNotIn(CANARIES[0], text)


if __name__ == "__main__":
    unittest.main()
