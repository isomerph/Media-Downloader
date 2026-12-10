"""U11: the common failures each get a plain reason, a suggestion and a one-click fix."""

import unittest

import _testkit  # noqa: F401
from core.history.error_actions import fix_actions_for
from core.history.error_classify import categorize_error

CASES = {
    "login": ("Sign in to confirm you're not a bot", "login"),
    "private": ("Private video. Sign in if you've been granted access", "login"),
    "age": ("Sign in to confirm your age", "login"),
    "no space": ("[Errno 28] No space left on device", "open_folder"),
    "network": ("Unable to download webpage: <urlopen error [Errno -2] Name or service not known>", "diagnostics"),
    "timeout": ("The read operation timed out", "diagnostics"),
    "rate limit": ("HTTP Error 429: Too Many Requests", "diagnostics"),
    "region": ("The uploader has not made this video available in your country", "open_url"),
    "unavailable": ("Video unavailable", "open_url"),
    "unsupported": ("Unsupported URL: https://example.com/x", "open_url"),
    "ffmpeg": ("ffmpeg not found. Please install ffmpeg", "diagnostics"),
}


class CommonFailureTests(unittest.TestCase):
    def test_each_failure_has_text_and_a_fix(self):
        for name, (message, fix) in CASES.items():
            with self.subTest(name):
                info = categorize_error(message)
                self.assertNotEqual(info["category"], "unknown")
                self.assertTrue(info["title"] and info["suggestion"])
                self.assertEqual(fix_actions_for(info["category"])[0][0], fix)

    def test_every_fix_id_is_handled_by_the_window(self):
        import inspect

        from ui.window.controllers.links import LinksController

        source = inspect.getsource(LinksController._on_fix_action) + inspect.getsource(LinksController._on_card_fix)
        ids = {
            a[0]
            for acts in __import__("core.history.error_actions", fromlist=["x"])._FIX_ACTIONS.values()
            for a in acts
        }
        for fix in ids:
            self.assertIn(f'"{fix}"', source, fix)


if __name__ == "__main__":
    unittest.main()
