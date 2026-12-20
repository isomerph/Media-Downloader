import unittest

import _testkit  # noqa: F401
from core.net import grabber as G


def _page(*hrefs):
    html = "".join(f'<a href="{h}">x</a>' for h in hrefs)
    return html


class CrawlTests(unittest.TestCase):
    def _fetcher(self, site, calls):
        def fetch(url):
            calls.append(url)
            if url not in site:
                raise G.GrabError("missing")
            return G.extract_links(_page(*site[url]), url)

        return fetch

    SITE = {
        "https://a.test/d/": ["/d/one.html", "/d/f1.zip", "https://other.test/x.html"],
        "https://a.test/d/one.html": ["/d/two.html", "/d/f2.zip", "/up.html"],
        "https://a.test/d/two.html": ["/d/f3.zip"],
        "https://a.test/up.html": ["/up.zip"],
    }

    def test_depth_one_reads_only_the_start_page(self):
        calls = []
        links, report = G.crawl_site("https://a.test/d/", depth=1, delay=0, fetch=self._fetcher(self.SITE, calls))
        self.assertEqual(calls, ["https://a.test/d/"])
        self.assertEqual(report.pages_read, 1)
        self.assertIn("https://a.test/d/f1.zip", [l.url for l in links])

    def test_depth_two_follows_same_site_pages_only(self):
        calls = []
        links, report = G.crawl_site(
            "https://a.test/d/", depth=2, delay=0, respect_robots=False, fetch=self._fetcher(self.SITE, calls)
        )
        self.assertNotIn("https://other.test/x.html", calls)
        self.assertIn("https://a.test/d/one.html", calls)
        self.assertNotIn("https://a.test/d/two.html", calls)  # that is depth three
        urls = [l.url for l in links]
        self.assertIn("https://a.test/d/f2.zip", urls)
        self.assertNotIn("https://a.test/d/f3.zip", urls)

    def test_stay_below_folder_and_page_limit(self):
        calls = []
        G.crawl_site(
            "https://a.test/d/",
            depth=3,
            delay=0,
            respect_robots=False,
            stay_under_path=True,
            fetch=self._fetcher(self.SITE, calls),
        )
        self.assertNotIn("https://a.test/up.html", calls)
        calls = []
        _, report = G.crawl_site(
            "https://a.test/d/",
            depth=3,
            max_pages=2,
            delay=0,
            respect_robots=False,
            fetch=self._fetcher(self.SITE, calls),
        )
        self.assertEqual(len(calls), 2)
        self.assertTrue(report.stopped_at_limit)

    def test_a_bad_start_page_raises_but_a_bad_inner_page_is_counted(self):
        with self.assertRaises(G.GrabError):
            G.crawl_site("https://nope.test/", delay=0, fetch=self._fetcher({}, []))
        site = {"https://a.test/": ["/gone.html", "/ok.zip"]}
        links, report = G.crawl_site(
            "https://a.test/", depth=2, delay=0, respect_robots=False, fetch=self._fetcher(site, [])
        )
        self.assertEqual(report.pages_failed, 1)
        self.assertIn("https://a.test/ok.zip", [l.url for l in links])

    def test_stop_request_ends_the_crawl(self):
        calls = []
        G.crawl_site(
            "https://a.test/d/",
            depth=3,
            delay=0,
            respect_robots=False,
            should_stop=lambda: True,
            fetch=self._fetcher(self.SITE, calls),
        )
        self.assertEqual(calls, [])

    def test_robots_rules_skip_pages(self):
        from unittest import mock
        from urllib.robotparser import RobotFileParser

        rules = RobotFileParser()
        rules.parse(["User-agent: *", "Disallow: /d/one.html"])
        calls = []
        with mock.patch.object(G, "_robots_for", return_value=rules):
            _, report = G.crawl_site("https://a.test/d/", depth=2, delay=0, fetch=self._fetcher(self.SITE, calls))
        self.assertNotIn("https://a.test/d/one.html", calls)
        self.assertEqual(report.blocked_by_robots, 1)


if __name__ == "__main__":
    unittest.main()
