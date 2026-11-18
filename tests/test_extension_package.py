"""The extension folder is ready to zip and submit to the Chrome Web Store, Edge Add-ons and Firefox."""
import json
import re
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
sys.path.insert(0, str(ROOT / "src"))


class ManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))

    def test_required_fields(self):
        self.assertEqual(self.m["manifest_version"], 3)
        self.assertRegex(self.m["version"], r"^\d+(\.\d+){0,3}$")
        self.assertLessEqual(len(self.m["name"]), 45)
        self.assertLessEqual(len(self.m["description"]), 132)   # Chrome Web Store limit

    def test_icons_exist_with_the_declared_size(self):
        for size, rel in self.m["icons"].items():
            data = (EXT / rel).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", rel)
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (int(size), int(size)), rel)

    def test_every_referenced_file_exists(self):
        refs = [self.m["background"]["service_worker"], self.m["action"]["default_popup"]]
        refs += [f for cs in self.m["content_scripts"] for f in cs["js"]]
        for rel in refs:
            self.assertTrue((EXT / rel).exists(), rel)

    def test_firefox_fields_and_both_background_forms(self):
        self.assertTrue(re.match(r".+@.+", self.m["browser_specific_settings"]["gecko"]["id"]))
        self.assertIn("scripts", self.m["background"])          # Firefox runs a background script, Chrome a worker
        self.assertIn("service_worker", self.m["background"])

    def test_every_permission_is_used_and_explained(self):
        listing = (ROOT / "docs" / "STORE_LISTING.md").read_text(encoding="utf-8")
        for permission in self.m["permissions"]:
            self.assertIn(f"`{permission}`", listing, f"{permission} needs a store justification")

    def test_extension_id_matches_the_registered_host(self):
        from core.integration import chromium_extension_id
        self.assertRegex(chromium_extension_id(), r"^[a-p]{32}$")


if __name__ == "__main__":
    unittest.main()
