"""The browser host can start the headless service when the app is closed (opt-in)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from core import integration  # noqa: E402

DOWN = RuntimeError("Media Downloader is not reachable. Open the app and enable Local API in Settings. (refused)")


class FakeApi:
    def __init__(self, up_after=0, error=None):
        self.calls = 0
        self.up_after = up_after
        self.error = error

    def request(self, method, path, body=None):
        self.calls += 1
        if self.error:
            raise self.error
        if self.calls <= self.up_after:
            raise DOWN
        return {"ok": True, "items": [{"id": "1", "status": "Queued"}]}


class EnsureRunningTests(unittest.TestCase):
    def test_running_app_needs_nothing(self):
        started = []
        self.assertTrue(integration.ensure_running(FakeApi(), starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_closed_app_stays_closed_without_the_opt_in(self):
        started = []
        self.assertFalse(integration.ensure_running(FakeApi(up_after=99), starter=lambda: started.append(1) or True,
                                                    enabled=False))
        self.assertEqual(started, [])

    def test_opt_in_starts_the_service_and_waits_for_it(self):
        started = []
        api = FakeApi(up_after=4)
        ok = integration.ensure_running(api, starter=lambda: started.append(1) or True, enabled=True, sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(started, [1])

    def test_gives_up_when_it_never_comes_up_or_cannot_start(self):
        self.assertFalse(integration.ensure_running(FakeApi(up_after=999), starter=lambda: True, enabled=True,
                                                    wait=2.0, sleep=lambda s: None))
        self.assertFalse(integration.ensure_running(FakeApi(up_after=999), starter=lambda: False, enabled=True))

    def test_an_api_error_is_not_mistaken_for_a_closed_app(self):
        started = []
        api = FakeApi(error=RuntimeError("API returned 401: bad token"))
        self.assertTrue(integration.ensure_running(api, starter=lambda: started.append(1) or True, enabled=True))
        self.assertEqual(started, [])

    def test_handle_add_explains_when_the_app_is_closed(self):
        with patch.object(integration, "start_on_demand_enabled", return_value=False):
            reply = integration.handle({"type": "add", "urls": ["https://example.com/a"]}, FakeApi(up_after=99))
        self.assertFalse(reply["ok"])
        self.assertIn("not running", reply["error"])

    def test_token_created_by_the_new_service_is_picked_up(self):
        class Api(FakeApi):
            token = ""

            def request(self, method, path, body=None):
                self.calls += 1
                if self.calls == 1:
                    raise DOWN
                if self.token != "fresh":
                    raise RuntimeError("API returned 401: Missing or wrong API token")
                return {"ok": True}

        api = Api()
        with patch.object(integration, "_read_token", return_value="fresh"):
            ok = integration.ensure_running(api, starter=lambda: True, enabled=True, sleep=lambda s: None)
        self.assertTrue(ok)
        self.assertEqual(api.token, "fresh")

    def test_start_commands(self):
        command = integration.start_command()
        self.assertEqual(command[-1], "serve")
        self.assertTrue(integration.start_service(command=[sys.executable, "-c", "pass"]))


if __name__ == "__main__":
    unittest.main()
