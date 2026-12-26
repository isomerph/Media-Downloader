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
    "unsupported": ("Unsupported URL: https://example.com/x", "as_file"),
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


class MistypedLinkTests(unittest.TestCase):
    YT_DLP = (
        "ERROR: [generic] nvngx: Unable to download webpage: HTTPSConnection(host='nvngx.nvng', port=443): "
        "Failed to resolve 'nvngx.nvng' ([Errno 11001] getaddrinfo failed)"
    )

    def test_a_host_that_does_not_exist_is_not_called_a_network_error(self):
        info = categorize_error(self.YT_DLP)
        self.assertEqual(info["category"], "host_not_found")
        self.assertEqual(info["title"], "Site Not Found")
        self.assertIn("typing mistake", info["suggestion"])
        self.assertTrue(info["retryable"])  # with no connection the message is the same: keep trying

    def test_linux_and_mac_messages_are_found_too(self):
        for message in (
            "<urlopen error [Errno -2] Name or service not known>",
            "[Errno 8] nodename nor servname provided, or not known",
            "Temporary failure in name resolution",
        ):
            self.assertEqual(categorize_error(message)["category"], "host_not_found", message)

    def test_real_connection_failures_stay_network_errors(self):
        for message in ("Connection reset by peer", "Network is unreachable", "SSL certificate verify failed"):
            self.assertEqual(categorize_error(message)["category"], "network", message)

    def test_the_translated_text_exists(self):
        from core.history.error_display import translated_error_text

        title, suggestion = translated_error_text(categorize_error(self.YT_DLP))
        self.assertEqual(title, "Site Not Found")
        self.assertTrue(suggestion)
