"""Tests for engine_metrics module."""

import threading
import time
import unittest

import _testkit  # noqa: F401
from core.downloads.engine_metrics import EVENTS, EngineMetrics, engine_metrics


class TestEngineMetrics(unittest.TestCase):
    """Test the EngineMetrics class."""

    def setUp(self):
        """Reset metrics before each test."""
        engine_metrics.reset()

    def test_record_basic(self):
        """Basic record increments event counter."""
        engine_metrics.record("example.com", "downloads")
        snap = engine_metrics.snapshot()
        assert snap["example.com"]["downloads"] == 1

    def test_record_amount(self):
        """Record with amount > 1."""
        engine_metrics.record("example.com", "bytes", 1024)
        snap = engine_metrics.snapshot()
        assert snap["example.com"]["bytes"] == 1024

    def test_record_multiple_events(self):
        """Multiple events for same host."""
        engine_metrics.record("example.com", "downloads")
        engine_metrics.record("example.com", "retries", 3)
        engine_metrics.record("example.com", "rate_limited")
        snap = engine_metrics.snapshot()
        assert snap["example.com"]["downloads"] == 1
        assert snap["example.com"]["retries"] == 3
        assert snap["example.com"]["rate_limited"] == 1

    def test_multiple_hosts(self):
        """Separate counters per host."""
        engine_metrics.record("host1.com", "downloads")
        engine_metrics.record("host2.com", "downloads", 5)
        snap = engine_metrics.snapshot()
        assert snap["host1.com"]["downloads"] == 1
        assert snap["host2.com"]["downloads"] == 5

    def test_host_limit_overflow(self):
        """After 100 hosts, further hosts go to '(other)'."""
        for i in range(101):
            engine_metrics.record(f"host{i}.com", "downloads")
        snap = engine_metrics.snapshot()
        assert len(snap) == 101  # 100 hosts + "(other)"
        assert "(other)" in snap
        assert snap["(other)"]["downloads"] == 1

    def test_host_validation_rejects_invalid_chars(self):
        """Hosts with /, ?, @, : become '(invalid)'."""
        for bad in ["host/path", "host?query", "user@host", "host:port"]:
            engine_metrics.record(bad, "downloads")
        snap = engine_metrics.snapshot()
        assert "(invalid)" in snap
        assert snap["(invalid)"]["downloads"] == 4

    def test_host_case_insensitive(self):
        """Hostnames are lowercased."""
        engine_metrics.record("Example.COM", "downloads")
        engine_metrics.record("example.com", "retries")
        snap = engine_metrics.snapshot()
        assert "example.com" in snap
        assert snap["example.com"]["downloads"] == 1
        assert snap["example.com"]["retries"] == 1

    def test_note_connections_updates_peak(self):
        """note_connections tracks peak connections."""
        engine_metrics.note_connections("example.com", 5)
        engine_metrics.note_connections("example.com", 8)
        engine_metrics.note_connections("example.com", 3)
        snap = engine_metrics.snapshot()
        assert snap["example.com"]["peak_connections"] == 8

    def test_note_connections_separate_per_host(self):
        """Peak connections tracked separately per host."""
        engine_metrics.note_connections("host1.com", 10)
        engine_metrics.note_connections("host2.com", 5)
        snap = engine_metrics.snapshot()
        assert snap["host1.com"]["peak_connections"] == 10
        assert snap["host2.com"]["peak_connections"] == 5

    def test_snapshot_is_thread_safe_copy(self):
        """Snapshot returns a copy, not the internal dict."""
        engine_metrics.record("example.com", "downloads")
        snap = engine_metrics.snapshot()
        snap["example.com"]["downloads"] = 999
        snap2 = engine_metrics.snapshot()
        assert snap2["example.com"]["downloads"] == 1

    def test_summary_text_format(self):
        """summary_text produces readable output."""
        engine_metrics.record("example.com", "downloads", 2)
        engine_metrics.record("example.com", "bytes", 2048)
        engine_metrics.record("example.com", "retries", 1)
        engine_metrics.note_connections("example.com", 4)
        text = engine_metrics.summary_text()
        assert "Engine Metrics Summary" in text
        assert "Host: example.com" in text
        assert "downloads: 2" in text
        assert "bytes: 2048" in text
        assert "retries: 1" in text
        assert "peak_connections: 4" in text

    def test_summary_text_empty(self):
        """summary_text handles empty metrics."""
        text = engine_metrics.summary_text()
        assert "No engine metrics recorded" in text

    def test_reset_clears_all(self):
        """Reset clears all hosts and metrics."""
        engine_metrics.record("example.com", "downloads")
        engine_metrics.note_connections("example.com", 5)
        engine_metrics.reset()
        snap = engine_metrics.snapshot()
        assert snap == {}

    def test_invalid_event_raises(self):
        """Recording invalid event raises ValueError."""
        with self.assertRaisesRegex(ValueError, "Invalid event"):
            engine_metrics.record("example.com", "not_an_event")

    def test_concurrent_access(self):
        """Thread-safe concurrent recording."""

        def worker(host: str, event: str, count: int):
            for _ in range(count):
                engine_metrics.record(host, event)

        threads = [threading.Thread(target=worker, args=(f"host{i}.com", "downloads", 100)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        snap = engine_metrics.snapshot()
        total = sum(h["downloads"] for h in snap.values())
        assert total == 1000

    def test_concurrent_peak_connections(self):
        """Thread-safe peak connection tracking."""

        def worker(host: str):
            for i in range(1, 21):
                engine_metrics.note_connections(host, i)
                time.sleep(0.001)

        threads = [threading.Thread(target=worker, args=(f"host{i}.com",)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        snap = engine_metrics.snapshot()
        for i in range(5):
            assert snap[f"host{i}.com"]["peak_connections"] == 20

    def test_all_events_constant(self):
        """EVENTS tuple contains all expected events."""
        expected = {
            "downloads",
            "bytes",
            "retries",
            "rate_limited",
            "cap_lowered",
            "cap_regrown",
            "restarts_changed",
            "tail_splits",
            "failures",
        }
        assert set(EVENTS) == expected

    def test_host_limit_overflow_preserves_first_100(self):
        """First 100 hosts kept individually, rest to '(other)'."""
        for i in range(150):
            engine_metrics.record(f"host{i}.com", "downloads")
        snap = engine_metrics.snapshot()
        # First 100 hosts should be present
        for i in range(100):
            assert f"host{i}.com" in snap
            assert snap[f"host{i}.com"]["downloads"] == 1
        # Remaining 50 go to (other)
        assert snap["(other)"]["downloads"] == 50

    def test_empty_host_becomes_invalid(self):
        """Empty host string becomes '(invalid)'."""
        engine_metrics.record("", "downloads")
        snap = engine_metrics.snapshot()
        assert "(invalid)" in snap

    def test_summary_orders_events_consistently(self):
        """Summary text orders events: downloads, bytes, then alphabetical."""
        engine_metrics.record("example.com", "retries", 1)
        engine_metrics.record("example.com", "downloads", 1)
        engine_metrics.record("example.com", "bytes", 100)
        engine_metrics.record("example.com", "failures", 1)
        engine_metrics.record("example.com", "cap_lowered", 1)
        text = engine_metrics.summary_text()
        # Find the host section - event lines (not peak_connections)
        lines = text.split("\n")
        event_lines = [l.strip() for l in lines if l.startswith("  ") and not l.strip().startswith("peak_connections:")]
        # downloads and bytes should come first
        assert event_lines[0] == "downloads: 1"
        assert event_lines[1] == "bytes: 100"
        # Then alphabetical
        remaining = event_lines[2:]
        assert remaining == sorted(remaining)

    def test_summary_sorts_hosts_alphabetically(self):
        """Summary text sorts hosts alphabetically."""
        engine_metrics.record("zebra.com", "downloads")
        engine_metrics.record("alpha.com", "downloads")
        engine_metrics.record("beta.com", "downloads")
        text = engine_metrics.summary_text()
        host_lines = [l for l in text.split("\n") if l.startswith("Host: ")]
        assert host_lines[0] == "Host: alpha.com"
        assert host_lines[1] == "Host: beta.com"
        assert host_lines[2] == "Host: zebra.com"


class TestEngineMetricsIntegration(unittest.TestCase):
    """Integration-style tests matching expected usage in direct_download.py."""

    def setUp(self):
        engine_metrics.reset()

    def test_download_lifecycle(self):
        """Simulate a full download lifecycle."""
        host = "cdn.example.com"
        # Start: note connections as they spawn
        engine_metrics.note_connections(host, 1)
        engine_metrics.note_connections(host, 4)
        engine_metrics.note_connections(host, 8)
        # Rate limited
        engine_metrics.record(host, "rate_limited")
        engine_metrics.record(host, "cap_lowered")
        # Retries
        engine_metrics.record(host, "retries", 3)
        # Cap regrows after quiet spell
        engine_metrics.record(host, "cap_regrown")
        # Tail split
        engine_metrics.record(host, "tail_splits")
        # Restart (file changed)
        engine_metrics.record(host, "restarts_changed")
        # Success
        engine_metrics.record(host, "downloads")
        engine_metrics.record(host, "bytes", 10485760)

        snap = engine_metrics.snapshot()
        assert snap[host]["downloads"] == 1
        assert snap[host]["bytes"] == 10485760
        assert snap[host]["rate_limited"] == 1
        assert snap[host]["cap_lowered"] == 1
        assert snap[host]["retries"] == 3
        assert snap[host]["cap_regrown"] == 1
        assert snap[host]["tail_splits"] == 1
        assert snap[host]["restarts_changed"] == 1
        assert snap[host]["peak_connections"] == 8

    def test_failed_download(self):
        """Simulate a failed download."""
        host = "bad.example.com"
        engine_metrics.record(host, "retries", 5)
        engine_metrics.record(host, "failures")

        snap = engine_metrics.snapshot()
        assert snap[host]["retries"] == 5
        assert snap[host]["failures"] == 1
        assert "downloads" not in snap[host]

    def test_multiple_downloads_same_host(self):
        """Multiple downloads to same host aggregate."""
        host = "multi.example.com"
        engine_metrics.record(host, "downloads")
        engine_metrics.record(host, "bytes", 1000)
        engine_metrics.record(host, "downloads")
        engine_metrics.record(host, "bytes", 2000)

        snap = engine_metrics.snapshot()
        assert snap[host]["downloads"] == 2
        assert snap[host]["bytes"] == 3000


class IPv6HostTests(unittest.TestCase):
    def test_ipv6_literals_are_kept_but_ports_and_credentials_are_not(self):
        m = EngineMetrics()
        m.record("::1", "downloads")
        m.record("fe80::1ff:fe23:4567:890a", "downloads")
        m.record("host:8080", "downloads")
        m.record("user:pw@host", "downloads")
        snap = m.snapshot()
        assert "::1" in snap
        assert "fe80::1ff:fe23:4567:890a" in snap
        assert snap["(invalid)"]["downloads"] == 2
        assert "pw" not in m.summary_text()


if __name__ == "__main__":
    unittest.main()
