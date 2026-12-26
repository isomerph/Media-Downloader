"""
Thread-safe engine metrics collection for the download engine.

Tracks per-host events and peak connections for diagnostic bundles.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Final

# Valid events that can be recorded
EVENTS: Final[tuple[str, ...]] = (
    "downloads",
    "bytes",
    "retries",
    "rate_limited",
    "cap_lowered",
    "cap_regrown",
    "restarts_changed",
    "tail_splits",
    "failures",
)

# Maximum distinct hosts to track individually; overflow goes to "(other)"
_MAX_HOSTS: Final[int] = 100

_IPV6_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdef:.")

# Characters that are not allowed in hostnames for metrics tracking
_INVALID_HOST_CHARS: Final[set[str]] = {"/", "?", "@", ":"}


class _HostMetrics:
    """Metrics for a single host."""

    __slots__ = ("events", "peak_connections")

    def __init__(self) -> None:
        self.events: dict[str, int] = defaultdict(int)
        self.peak_connections: int = 0


class EngineMetrics:
    """
    Thread-safe metrics collector for the download engine.

    Tracks events per host (up to 100 distinct hosts, then "(other)"),
    and peak concurrent connections per host.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hosts: dict[str, _HostMetrics] = {}
        self._other_host: _HostMetrics = _HostMetrics()
        self._host_order: list[str] = []  # Preserves insertion order for consistent output

    def _validate_host(self, host: str) -> str:
        """Validate and normalize a hostname."""
        if not host:
            return "(invalid)"
        if host.count(":") >= 2 and all(c in _IPV6_CHARS for c in host.lower()):
            return host.lower()  # an IPv6 address literal such as ::1 (no port: callers pass urlsplit().hostname)
        if any(c in host for c in _INVALID_HOST_CHARS):
            return "(invalid)"
        return host.lower()

    def _get_host_metrics(self, host: str) -> _HostMetrics:
        """Get or create metrics for a host, handling the 100-host limit."""
        host = self._validate_host(host)

        if host in self._hosts:
            return self._hosts[host]

        if len(self._hosts) < _MAX_HOSTS:
            metrics = _HostMetrics()
            self._hosts[host] = metrics
            self._host_order.append(host)
            return metrics

        # Overflow: use the shared "(other)" bucket
        return self._other_host

    def record(self, host: str, event: str, amount: int = 1) -> None:
        """
        Record an event for a host.

        Args:
            host: The hostname (will be validated and lowercased)
            event: One of EVENTS
            amount: Count to add (default 1)
        """
        if event not in EVENTS:
            raise ValueError(f"Invalid event: {event!r}. Must be one of {EVENTS}")

        with self._lock:
            metrics = self._get_host_metrics(host)
            metrics.events[event] += amount

    def note_connections(self, host: str, n: int) -> None:
        """
        Note the current number of active connections for a host,
        updating the peak if this is higher.

        Args:
            host: The hostname
            n: Current number of concurrent connections
        """
        with self._lock:
            metrics = self._get_host_metrics(host)
            if n > metrics.peak_connections:
                metrics.peak_connections = n

    def snapshot(self) -> dict[str, dict[str, int]]:
        """
        Return a thread-safe snapshot of all metrics.

        Returns:
            Dict mapping host -> {event: count, ..., "peak_connections": int}
        """
        with self._lock:
            result: dict[str, dict[str, int]] = {}
            for host in self._host_order:
                metrics = self._hosts[host]
                result[host] = dict(metrics.events)
                result[host]["peak_connections"] = metrics.peak_connections

            if self._other_host.events or self._other_host.peak_connections:
                result["(other)"] = dict(self._other_host.events)
                result["(other)"]["peak_connections"] = self._other_host.peak_connections

            return result

    def summary_text(self) -> str:
        """
        Generate a human-readable summary of all metrics.

        Returns:
            Multi-line string suitable for inclusion in a diagnostic bundle.
        """
        snap = self.snapshot()
        if not snap:
            return "No engine metrics recorded."

        lines = ["Engine Metrics Summary", "=" * 50, ""]

        # Collect all event types seen across all hosts
        all_events: set[str] = set()
        for host_data in snap.values():
            all_events.update(k for k in host_data if k != "peak_connections")

        # Sort events: downloads, bytes first, then alphabetical
        event_order = ["downloads", "bytes"] + sorted(e for e in all_events if e not in ("downloads", "bytes"))

        for host in sorted(snap.keys()):
            host_data = snap[host]
            lines.append(f"Host: {host}")
            for event in event_order:
                if event in host_data:
                    lines.append(f"  {event}: {host_data[event]}")
            if "peak_connections" in host_data:
                lines.append(f"  peak_connections: {host_data['peak_connections']}")
            lines.append("")

        return "\n".join(lines).rstrip()

    def reset(self) -> None:
        """Clear all recorded metrics."""
        with self._lock:
            self._hosts.clear()
            self._host_order.clear()
            self._other_host = _HostMetrics()


# Global instance for convenient access
engine_metrics = EngineMetrics()
