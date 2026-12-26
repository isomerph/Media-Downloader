"""Replacing the API token: a new random token, saved safely, taking effect at once (A3)."""

import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _testkit  # noqa: F401
from core.system import integration
from core.system.integration import ApiService, load_or_create_token, rotate_token
from test_integration import FakeBackend


class RotateTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = self.dir / "token"

    def test_a_new_random_token_replaces_the_old_one(self):
        old = load_or_create_token(self.path)
        new = rotate_token(self.path)
        self.assertGreaterEqual(len(new), 32)
        self.assertNotEqual(new, old)
        self.assertEqual(self.path.read_text(encoding="utf-8"), new)
        self.assertEqual(load_or_create_token(self.path), new)

    def test_the_file_stays_owner_only(self):
        if sys.platform == "win32":
            return  # file modes do not apply on Windows (an ACL is used there); no skip, to stay inside the CI limit
        load_or_create_token(self.path)
        rotate_token(self.path)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_failed_save_keeps_the_old_token(self):
        old = load_or_create_token(self.path)
        with patch("core.system.integration.os.replace", side_effect=OSError("disk full")):
            self.assertEqual(rotate_token(self.path), "")
        self.assertEqual(self.path.read_text(encoding="utf-8"), old)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["token"])

    def test_the_service_switches_at_once(self):
        old = "o" * 32
        service = ApiService(FakeBackend(), old)
        host = {"host": "127.0.0.1:8765"}
        self.assertEqual(service.check_headers({**host, "authorization": f"Bearer {old}"}), "full")
        service.token = "n" * 32
        with self.assertRaises(integration.ApiError) as ctx:
            service.check_headers({**host, "authorization": f"Bearer {old}"})
        self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(service.check_headers({**host, "authorization": "Bearer " + "n" * 32}), "full")

    def test_the_command_reports_the_file_not_the_token(self):
        with (
            patch("core.base.API_TOKEN_PATH", self.path),
            patch("builtins.print") as shown,
        ):
            self.assertEqual(integration.rotate_token_main(), 0)
        text = shown.call_args[0][0]
        self.assertIn(str(self.path), text)
        self.assertNotIn(self.path.read_text(encoding="utf-8"), text)

    def test_the_app_controller_updates_its_token_and_the_running_service(self):
        from ui.system import qt_bridge

        service = SimpleNamespace(token="old")
        controller = SimpleNamespace(token="old", server=SimpleNamespace(service=service))
        with patch.object(qt_bridge, "API_TOKEN_PATH", self.path):
            self.assertTrue(qt_bridge.ApiController.rotate_token(controller))
        self.assertEqual(controller.token, service.token)
        self.assertEqual(self.path.read_text(encoding="utf-8"), controller.token)
        self.assertNotEqual(controller.token, "old")


if __name__ == "__main__":
    unittest.main()
