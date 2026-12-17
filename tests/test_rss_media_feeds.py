"""P3 #39: one feed list can hold torrent feeds and video/audio feeds (pages for the download queue)."""

import unittest

import _testkit  # noqa: F401
from core.net import rss

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>yt:1</id><title>First</title><link rel="alternate" href="https://v.test/watch?v=1"/></entry>
<entry><id>yt:2</id><title>Second</title><link rel="self" href="https://v.test/api/2"/>
<link rel="alternate" href="https://v.test/watch?v=2"/></entry></feed>"""
RSS2 = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><guid>a</guid><title>Ep 1</title><link>https://pod.test/ep1</link></item></channel></rss>"""


class MediaFeedTests(unittest.TestCase):
    def test_media_kind_returns_page_links(self):
        items = rss.parse_feed(ATOM, "media")
        self.assertEqual([i["link"] for i in items], ["https://v.test/watch?v=1", "https://v.test/watch?v=2"])
        self.assertEqual(rss.parse_feed(RSS2, "media")[0]["link"], "https://pod.test/ep1")

    def test_torrent_kind_ignores_plain_pages(self):
        self.assertEqual(rss.parse_feed(ATOM), [])

    def test_kind_is_kept_and_defaults_to_torrent(self):
        self.assertEqual(rss.clean_feed({"url": "https://f.test/x", "kind": "media"})["kind"], "media")
        self.assertEqual(rss.clean_feed({"url": "https://f.test/x", "kind": "nonsense"})["kind"], "torrent")

    def test_check_feed_uses_the_feed_kind(self):
        feed = rss.clean_feed({"url": "https://f.test/x", "kind": "media", "add_existing": True})
        fresh = rss.check_feed(feed, lambda _u: ATOM)
        self.assertEqual(len(fresh), 2)


if __name__ == "__main__":
    unittest.main()
