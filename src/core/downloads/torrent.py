"""BitTorrent engine on libtorrent (Qt-free).

``TorrentEngine`` wraps one libtorrent session and offers what a full torrent client offers: magnet links and
.torrent files, per-file priorities, trackers, peers, limits, seeding rules, queueing, an IP filter, proxy and
interface binding, torrent creation, and fast-resume so a restart carries on where it stopped.

libtorrent is optional (``pip install libtorrent``); ``available()`` says whether it can be imported, and nothing
here touches it until an engine is created, so the rest of the app starts without it.

The engine has no thread of its own. The owner calls ``tick()`` about once a second (it handles libtorrent's
alerts, seeding limits, the alternative-speed schedule and periodic fast-resume saves). All methods are safe to
call from several threads.
"""

from __future__ import annotations

import functools
import ipaddress
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from core.system import suppressed

try:  # optional dependency
    import libtorrent as lt
except Exception:  # noqa: BLE001 - ImportError, or a broken binary wheel
    lt = None  # type: ignore

KIB = 1024
MAX_TORRENT_FILE = 10 * 1024 * 1024  # a .torrent larger than this is not a torrent
RESUME_SAVE_SECONDS = 60
PRIORITIES = {"skip": 0, "low": 1, "normal": 4, "high": 6, "max": 7}
PRIORITY_NAMES = {v: k for k, v in PRIORITIES.items()}
USE_GLOBAL = -2  # per-torrent limit value meaning "use the global rule"
UNLIMITED = -1


def available() -> bool:
    """True when libtorrent can be used."""
    return lt is not None


def version() -> str:
    return getattr(lt, "__version__", "") if lt is not None else ""


# ---------------------------------------------------------------------------
# Settings: one table drives defaults, validation and the settings dialog
# ---------------------------------------------------------------------------
# (key, default, kind, low, high_or_choices). kind: int, float, bool, str, choice.
# Rates are KiB/s (0 = unlimited); times are minutes; sizes are MiB.

SETTINGS_TABLE: list[tuple[str, Any, str, Any, Any]] = [
    # Downloads
    ("save_path", "", "str", None, None),
    ("incomplete_path", "", "str", None, None),  # empty = download straight into save_path
    ("add_paused", False, "bool", None, None),
    ("preallocate", False, "bool", None, None),  # allocate full files up front instead of sparse files
    ("append_part_suffix", False, "bool", None, None),  # not applied by libtorrent 2.x; kept for dialog parity
    ("sequential_by_default", False, "bool", None, None),
    # Connection
    ("listen_port", 6881, "int", 0, 65535),  # 0 = random
    ("network_interface", "", "str", None, None),  # adapter name or address; empty = all
    ("use_ipv6", True, "bool", None, None),
    ("upnp", True, "bool", None, None),
    ("natpmp", True, "bool", None, None),
    ("max_connections", 500, "int", 0, 100000),  # 0 = unlimited
    ("max_connections_per_torrent", 100, "int", 0, 100000),
    ("max_uploads", 20, "int", 0, 10000),  # upload slots; 0 = unlimited
    ("max_uploads_per_torrent", 4, "int", 0, 10000),
    ("outgoing_port_start", 0, "int", 0, 65535),
    ("outgoing_port_end", 0, "int", 0, 65535),
    ("proxy_type", "none", "choice", None, ("none", "socks4", "socks5", "socks5_pw", "http", "http_pw")),
    ("proxy_host", "", "str", None, None),
    ("proxy_port", 8080, "int", 1, 65535),
    ("proxy_username", "", "str", None, None),
    ("proxy_password", "", "str", None, None),
    ("proxy_peers", True, "bool", None, None),  # send peer connections through the proxy
    ("proxy_trackers", True, "bool", None, None),
    ("proxy_hostnames", True, "bool", None, None),
    (
        "proxy_only_for_torrents",
        True,
        "bool",
        None,
        None,
    ),  # kept for dialog parity; the engine's proxy is always torrent-only
    ("announce_ip", "", "str", None, None),
    # Speed
    ("download_limit", 0, "int", 0, 10_000_000),
    ("upload_limit", 0, "int", 0, 10_000_000),
    ("alt_download_limit", 50, "int", 0, 10_000_000),
    ("alt_upload_limit", 10, "int", 0, 10_000_000),
    ("alt_speed_enabled", False, "bool", None, None),  # manual switch
    ("alt_speed_schedule", False, "bool", None, None),  # use the weekly window below
    ("alt_speed_days", "daily", "str", None, None),
    ("alt_speed_start", "", "str", None, None),
    ("alt_speed_end", "", "str", None, None),
    ("limit_utp", True, "bool", None, None),  # apply the rate limits to uTP as well
    ("limit_overhead", True, "bool", None, None),
    ("limit_lan_peers", False, "bool", None, None),  # off = local peers are not limited
    # BitTorrent
    ("dht", True, "bool", None, None),
    ("pex", True, "bool", None, None),
    ("lsd", True, "bool", None, None),
    ("encryption", "prefer", "choice", None, ("prefer", "require", "disable")),
    ("anonymous_mode", False, "bool", None, None),
    ("enable_tcp", True, "bool", None, None),
    ("enable_utp", True, "bool", None, None),
    ("utp_tcp_mixed", "prefer_tcp", "choice", None, ("prefer_tcp", "proportional")),
    ("max_active_downloads", 3, "int", 0, 10000),  # 0 = unlimited
    ("max_active_seeds", 5, "int", 0, 10000),
    ("max_active_total", 10, "int", 0, 10000),
    ("max_active_checking", 1, "int", 1, 100),
    ("skip_slow_torrents", False, "bool", None, None),  # slow torrents do not count towards the active limits
    ("slow_download_rate", 2, "int", 0, 10_000_000),
    ("slow_upload_rate", 2, "int", 0, 10_000_000),
    ("min_free_space_mb", 500, "int", 0, 10_000_000),  # pause downloads when the drive has less free (0 = off)
    ("stop_when_complete", False, "bool", None, None),  # stop seeding as soon as a download finishes
    ("ratio_limit_enabled", False, "bool", None, None),
    ("ratio_limit", 2.0, "float", 0.0, 10000.0),
    ("seed_time_limit_enabled", False, "bool", None, None),
    ("seed_time_limit", 1440, "int", 0, 5_256_000),  # minutes
    ("limit_action", "pause", "choice", None, ("pause", "remove")),
    ("announce_to_all_trackers", False, "bool", None, None),
    ("announce_to_all_tiers", True, "bool", None, None),
    ("extra_trackers_enabled", False, "bool", None, None),
    ("extra_trackers", "", "str", None, None),  # one tracker per line, added to every new torrent
    ("skip_patterns", "", "str", None, None),  # file name patterns (*.exe, *russian*) that are not downloaded
    (
        "tracker_labels",
        "",
        "str",
        None,
        None,
    ),  # one "tracker address part = label" per line: sets the label of new torrents
    ("label_folders", "", "str", None, None),  # one "label = folder" per line: a label sets the save folder
    ("super_seeding_by_default", False, "bool", None, None),
    # Advanced
    ("disk_threads", 10, "int", 1, 256),
    ("hashing_threads", 2, "int", 1, 64),
    ("file_pool_size", 100, "int", 4, 10000),  # open files kept at once
    ("disk_queue_mb", 1, "int", 1, 4096),  # data waiting to be written, per torrent session
    ("recheck_memory_mb", 1, "int", 1, 4096),
    ("send_buffer_kib", 500, "int", 1, 100000),
    ("peer_turnover_percent", 4, "int", 0, 100),
    ("request_timeout", 50, "int", 5, 600),
    ("peer_timeout", 120, "int", 5, 3600),
    ("tracker_timeout", 30, "int", 5, 600),
    ("max_peer_list", 4000, "int", 100, 1_000_000),
    ("allow_multiple_per_ip", False, "bool", None, None),
    ("strict_super_seeding", False, "bool", None, None),
    ("validate_https_trackers", True, "bool", None, None),
    ("ssrf_mitigation", True, "bool", None, None),
    ("peer_dscp", 4, "int", 0, 63),
    ("user_agent", "", "str", None, None),
    ("ip_filter_path", "", "str", None, None),
    ("banned_ips", "", "str", None, None),  # one address or range per line
    ("resume_save_seconds", RESUME_SAVE_SECONDS, "int", 10, 3600),
]
DEFAULTS: dict[str, Any] = {key: default for key, default, _k, _lo, _hi in SETTINGS_TABLE}
_TABLE = {row[0]: row for row in SETTINGS_TABLE}


def normalize_settings(raw: dict | None) -> dict:
    """Every known setting, coerced and clamped; unknown keys are dropped; bad values fall back to the default."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key, default, kind, low, high in SETTINGS_TABLE:
        value = raw.get(key, default)
        try:
            if kind == "bool":
                value = (
                    value
                    if isinstance(value, bool)
                    else (
                        str(value).lower() in ("1", "true", "yes", "on") if isinstance(value, (str, int)) else default
                    )
                )
            elif kind == "int":
                if isinstance(value, bool):
                    raise ValueError
                value = max(low, min(high, int(float(value))))
            elif kind == "float":
                value = max(low, min(high, float(value)))
            elif kind == "choice":
                value = value if value in high else default
            else:
                value = str(value if value is not None else default).strip()
        except (TypeError, ValueError, OverflowError):
            value = default
        out[key] = value
    out["alt_speed_days"] = out["alt_speed_days"] or "daily"
    for key in ("alt_speed_start", "alt_speed_end"):
        if out[key] and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", out[key]):
            out[key] = ""
    if out["outgoing_port_end"] < out["outgoing_port_start"]:
        out["outgoing_port_end"] = out["outgoing_port_start"]
    return out


def share_ratio(st) -> float:
    """Uploaded / downloaded; when nothing was downloaded (a created torrent, files already on disk) uploaded / size."""
    base = int(st.all_time_download) or int(st.total_wanted_done) or int(st.total_wanted)
    return float(st.all_time_upload) / base if base else 0.0


def all_wanted_done(st) -> bool:
    """True when every file the person wants is complete, whatever state libtorrent reports."""
    return bool(st.is_finished) or (int(st.total_wanted) > 0 and int(st.total_wanted_done) >= int(st.total_wanted))


@functools.lru_cache(maxsize=256)
def _glob(pattern: str):
    """Only ``*`` and ``?`` are wild; ``[Group]*`` is a literal bracket, as in torrent names."""
    return re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern), re.DOTALL)


def skip_matches(patterns: str, path: str) -> bool:
    """True when the file name (or its whole path) matches one of the patterns, one per line, case-insensitive."""
    path = str(path).replace("\\", "/").lower()
    name = path.rsplit("/", 1)[-1]
    for line in str(patterns or "").splitlines():
        pattern = line.strip().lower()
        if pattern and (_glob(pattern).fullmatch(name) or _glob(pattern).fullmatch(path)):
            return True
    return False


def tracker_label(mapping: str, trackers: Iterable[str]) -> str:
    """The label for a torrent from its tracker addresses ("part of the address = label" lines), or an empty string."""
    urls = [str(t).lower() for t in trackers if t]
    for line in str(mapping or "").splitlines():
        part, equals, label = line.partition("=")
        part, label = part.strip().lower(), label.strip()
        if equals and part and label and any(part in url for url in urls):
            return label[:60]
    return ""


def label_folder(mapping: str, label: str) -> str:
    """The folder a label is tied to ("label = folder" lines), or an empty string."""
    wanted = str(label or "").strip().lower()
    if not wanted:
        return ""
    for line in str(mapping or "").splitlines():
        name, equals, folder = line.partition("=")
        if equals and name.strip().lower() == wanted and folder.strip():
            return folder.strip().strip('"')
    return ""


# A magnet link with no tracker finds its peers only through the DHT, which starts from these routers. Some libtorrent
# builds know just one of them, and if that one is unreachable the torrent stays on "Getting info" for good.
DHT_BOOTSTRAP_NODES = (
    "dht.libtorrent.org:25401,router.bittorrent.com:6881,router.utorrent.com:6881,"
    "dht.transmissionbt.com:6881,dht.aelitis.com:6881"
)


def _connection_kind(peer) -> str:
    """Transport of one peer. Newer libtorrent builds dropped ``peer_info.bittorrent_utp``, so every attribute is optional."""
    kind = getattr(peer, "connection_type", None)
    for name, label in (("bittorrent_utp", "uTP"), ("web_seed", "Web seed"), ("http_seed", "Web seed")):
        marker = getattr(peer, name, None)
        if marker is not None and kind == marker:
            return label
    return "BitTorrent"


def _listen_interfaces(settings: dict) -> str:
    port = settings["listen_port"]
    iface = settings["network_interface"]
    if iface:
        return f"[{iface}]:{port}" if iface.count(":") > 1 and not iface.startswith("[") else f"{iface}:{port}"
    return f"0.0.0.0:{port}" + (f",[::]:{port}" if settings["use_ipv6"] else "")


def to_libtorrent(settings: dict) -> dict[str, Any]:
    """Map our settings onto libtorrent's settings pack. Keys the installed libtorrent lacks are skipped later."""
    s = normalize_settings(settings)
    dl, ul = s["download_limit"] * KIB, s["upload_limit"] * KIB
    if s["alt_speed_enabled"]:
        dl, ul = s["alt_download_limit"] * KIB, s["alt_upload_limit"] * KIB
    enc = {"prefer": (1, 3), "require": (0, 3), "disable": (2, 3)}[s["encryption"]]  # policy, level (rc4 + plain)
    proxy_codes = {"none": 0, "socks4": 1, "socks5": 2, "socks5_pw": 3, "http": 4, "http_pw": 5}
    pack: dict[str, Any] = {
        "download_rate_limit": dl,
        "upload_rate_limit": ul,
        "listen_interfaces": _listen_interfaces(s),
        "outgoing_interfaces": s["network_interface"],
        "enable_upnp": s["upnp"],
        "enable_natpmp": s["natpmp"],
        "enable_dht": s["dht"],
        "enable_lsd": s["lsd"],
        "dht_bootstrap_nodes": DHT_BOOTSTRAP_NODES,
        "out_enc_policy": enc[0],
        "in_enc_policy": enc[0],
        "allowed_enc_level": enc[1],
        "anonymous_mode": s["anonymous_mode"],
        "enable_incoming_tcp": s["enable_tcp"],
        "enable_outgoing_tcp": s["enable_tcp"],
        "enable_incoming_utp": s["enable_utp"],
        "enable_outgoing_utp": s["enable_utp"],
        "mixed_mode_algorithm": 0 if s["utp_tcp_mixed"] == "prefer_tcp" else 1,
        "connections_limit": s["max_connections"] or 10_000_000,
        "unchoke_slots_limit": s["max_uploads"] or -1,
        "active_downloads": s["max_active_downloads"] or -1,
        "active_seeds": s["max_active_seeds"] or -1,
        "active_limit": s["max_active_total"] or -1,
        "active_checking": s["max_active_checking"],
        "dont_count_slow_torrents": s["skip_slow_torrents"],
        "inactive_down_rate": s["slow_download_rate"] * KIB,
        "inactive_up_rate": s["slow_upload_rate"] * KIB,
        "announce_to_all_trackers": s["announce_to_all_trackers"],
        "announce_to_all_tiers": s["announce_to_all_tiers"],
        "aio_threads": s["disk_threads"],
        "hashing_threads": s["hashing_threads"],
        "file_pool_size": s["file_pool_size"],
        "max_queued_disk_bytes": s["disk_queue_mb"] * KIB * KIB,
        "checking_mem_usage": max(1, s["recheck_memory_mb"] * 64),  # in 16 KiB blocks
        "send_buffer_watermark": s["send_buffer_kib"] * KIB,
        "peer_turnover": s["peer_turnover_percent"],
        "request_timeout": s["request_timeout"],
        "peer_timeout": s["peer_timeout"],
        "tracker_completion_timeout": s["tracker_timeout"],
        "max_peerlist_size": s["max_peer_list"],
        "allow_multiple_connections_per_ip": s["allow_multiple_per_ip"],
        "validate_https_trackers": s["validate_https_trackers"],
        "ssrf_mitigation": s["ssrf_mitigation"],
        "peer_dscp": s["peer_dscp"],
        "rate_limit_utp": s["limit_utp"],
        "rate_limit_ip_overhead": s["limit_overhead"],
        "ignore_limits_on_local_network": not s["limit_lan_peers"],
        "announce_ip": s["announce_ip"],
        "proxy_type": proxy_codes[s["proxy_type"]],
        "proxy_hostname": s["proxy_host"],
        "proxy_port": s["proxy_port"],
        "proxy_username": s["proxy_username"],
        "proxy_password": s["proxy_password"],
        "proxy_peer_connections": s["proxy_peers"],
        "proxy_tracker_connections": s["proxy_trackers"],
        "proxy_hostnames": s["proxy_hostnames"],
    }
    if s["outgoing_port_start"]:
        pack["outgoing_port"] = s["outgoing_port_start"]
        pack["num_outgoing_ports"] = max(1, s["outgoing_port_end"] - s["outgoing_port_start"] + 1)
    if s["user_agent"]:
        pack["user_agent"] = s["user_agent"]
    return pack


def effective_alt_speed(settings: dict, now: datetime | None = None) -> bool:
    """Whether the alternative speed limits apply right now (manual switch, or the weekly window)."""
    s = normalize_settings(settings)
    if s["alt_speed_enabled"]:
        return True
    if s["alt_speed_schedule"]:
        from core.downloads.queue_manager import queue_window_open

        return queue_window_open(
            {"days": s["alt_speed_days"], "start": s["alt_speed_start"], "end": s["alt_speed_end"]}, now
        )
    return False


# ---------------------------------------------------------------------------
# IP filter
# ---------------------------------------------------------------------------


def parse_ip_filter(text: str) -> list[tuple[str, str]]:
    """Address ranges from a block list. Understands ``start-end`` lines, the eMule ``.dat`` form
    (``001.002.003.000 - 001.002.003.255 , 000 , name``), the PeerGuardian ``name:start-end`` form, and a lone
    address or CIDR block. Anything else is ignored."""
    ranges: list[tuple[str, str]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";", "//")):
            continue
        line = line.split(",")[0] if " - " in line and "," in line else line
        if "." in line or ":" in line:  # a bare number is not an address
            try:  # a lone address or block, including "::1"
                net = ipaddress.ip_network(line, strict=False)
                ranges.append((str(net[0]), str(net[-1])))
                continue
            except ValueError:
                pass
        if ":" in line and not re.search(r"[0-9a-fA-F]:[0-9a-fA-F]*:", line):  # "name:start-end", not IPv6
            line = line.rsplit(":", 1)[1]
        parts = [p.strip() for p in re.split(r"\s*-\s*", line, maxsplit=1)]
        try:
            if len(parts) == 2:
                start, end = ipaddress.ip_address(_strip_zeros(parts[0])), ipaddress.ip_address(_strip_zeros(parts[1]))
            elif "/" in parts[0]:
                net = ipaddress.ip_network(parts[0], strict=False)
                start, end = net[0], net[-1]
            else:
                start = end = ipaddress.ip_address(_strip_zeros(parts[0]))
        except ValueError:
            continue
        if start.version == end.version and int(start) <= int(end):
            ranges.append((str(start), str(end)))
    return ranges


def _strip_zeros(address: str) -> str:
    """``001.002.003.004`` -> ``1.2.3.4`` (IPv4 only; leading zeros are not valid for ``ip_address``)."""
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", address):
        return ".".join(str(int(octet)) for octet in address.split("."))
    return address


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _secs(value: Any) -> int:
    """libtorrent reports durations as ints in some versions and timedeltas in others."""
    if hasattr(value, "total_seconds"):
        return int(value.total_seconds())
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _attr(obj: Any, name: str) -> str:
    """An alert field that is a method in some libtorrent builds and a plain string in others."""
    value = getattr(obj, name, "")
    return str(value() if callable(value) else value)


def _decode(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, (bytes, bytearray)) else str(value or "")


def info_hash_of(handle) -> str:
    """The torrent's id: its v1 info-hash in hex (v2-only torrents use the v2 hash)."""
    hashes = handle.info_hashes()
    return str(hashes.v1 if hashes.has_v1() else hashes.v2)


def is_magnet(text: str) -> bool:
    return (text or "").strip().lower().startswith("magnet:?")


def magnet_info_hash(text: str) -> str:
    match = re.search(r"xt=urn:btih:([0-9a-fA-F]{40}|[A-Za-z2-7]{32})", text or "")
    if not match:
        return ""
    value = match.group(1)
    if len(value) == 32:
        import base64

        return base64.b32decode(value.upper()).hex()
    return value.lower()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def torrent_bytes(info, trackers: Iterable[str] = ()) -> bytes:
    """A .torrent file for a ``torrent_info`` (used for magnet links once their metadata has arrived)."""
    entry: dict[Any, Any] = {b"info": lt.bdecode(info.info_section())}
    urls = [u.encode() for u in trackers if u]
    if urls:
        entry[b"announce"] = urls[0]
        entry[b"announce-list"] = [[u] for u in urls]
    if info.comment():
        entry[b"comment"] = str(info.comment()).encode()
    return lt.bencode(entry)


class TorrentError(Exception):
    """A request the engine cannot carry out; the message is meant for the user."""


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class TorrentEngine:
    def __init__(self, data_dir: Path, settings: dict | None = None, *, start_paused: bool = False):
        if lt is None:
            raise TorrentError("BitTorrent support needs the 'libtorrent' package (pip install libtorrent).")
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = normalize_settings(settings)
        self._lock = threading.RLock()
        self._meta: dict[str, dict] = {}
        self._started_at = int(time.time())
        self._events: list[dict] = []
        self._handles: dict[str, Any] = {}
        self._last_resume = time.monotonic()
        self._last_disk_check = 0.0
        self.scan_rules_provider: Callable[[], dict[str, Any]] | None = (
            None  # () -> {"mode", "delete"}; set by the app to scan finished torrents
        )
        self.last_add_was_duplicate = False
        self.on_settings_changed: Callable[[dict[str, Any]], Any] | None = (
            None  # (settings) -> None; the hub saves them
        )
        self._alt_active = False
        self._closed = False
        self._scan_abort = threading.Event()  # set at shutdown: running virus scans stop
        self._raw_torrent: bytes | None = None
        pack = self._pack()
        pack["alert_mask"] = int(
            lt.alert.category_t.error_notification
            | lt.alert.category_t.status_notification
            | lt.alert.category_t.storage_notification
            | lt.alert.category_t.tracker_notification
            | lt.alert.category_t.dht_notification
        )
        try:
            self.session: Any
            params = self._saved_session_params()
            if params is not None:
                params.settings = self._usable(pack)
                self.session = lt.session(params)
            else:
                self.session = lt.session(self._usable(pack))  # type: ignore[call-overload]
        except (RuntimeError, ValueError, TypeError) as exc:
            raise TorrentError(f"The BitTorrent engine could not start: {exc}") from exc
        self._apply_filter()
        self._load_meta()
        self._restore()
        if start_paused:
            self.session.pause()

    # -- session state (the DHT routing table) --------------------------------

    @property
    def _state_path(self) -> Path:
        return self.dir / "session.state"

    def _saved_session_params(self):
        """The DHT routing table kept from the last run, so peers are found at once instead of after a fresh
        bootstrap. None when there is none, it is damaged, or this libtorrent build cannot read it."""
        try:
            data = self._state_path.read_bytes()
            if not data or len(data) > 4 * 1024 * 1024:
                return None
            return lt.read_session_params(lt.bdecode(data), lt.save_state_flags_t.save_dht_state)
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
            return None

    def save_session_state(self) -> None:
        try:
            buf = lt.write_session_params_buf(self.session.session_state(lt.save_state_flags_t.save_dht_state))
            atomic_write(self._state_path, buf)
        except Exception:  # noqa: BLE001 - losing the routing table only costs a slower start
            suppressed.note()

    # -- settings ----------------------------------------------------------

    def _usable(self, pack: dict) -> dict:
        """Drop keys this libtorrent build does not know, so a newer settings table never breaks an older wheel."""
        known = self.session.get_settings() if hasattr(self, "session") else lt.default_settings()
        out = {}
        for key, value in pack.items():
            if key not in known:
                continue
            kind = type(known[key])  # type: ignore[literal-required]
            try:
                out[key] = value if kind is type(value) else kind(value)  # int vs float vs bool, per the build
            except (TypeError, ValueError):
                continue
        return out

    def _pack(self) -> dict:
        settings = dict(self.settings)
        self._alt_active = effective_alt_speed(settings)
        settings["alt_speed_enabled"] = self._alt_active
        return to_libtorrent(settings)

    def apply_settings(self, settings: dict) -> dict:
        """Replace the settings and apply them to the running session; returns the normalized settings."""
        with self._lock:
            self.settings = normalize_settings(settings)
            self.session.apply_settings(self._usable(self._pack()))
            self._apply_filter()
            for handle in self._handles.values():
                self._apply_defaults(handle)
            return dict(self.settings)

    def _apply_filter(self) -> None:
        flt = lt.ip_filter()
        text = ""
        path = self.settings.get("ip_filter_path")
        if path:
            try:
                text += Path(path).read_text(encoding="utf-8", errors="replace") + "\n"
            except OSError:
                self._event("warning", "", f"Could not read the IP filter file: {path}")
        text += self.settings.get("banned_ips", "")
        for start, end in parse_ip_filter(text):
            try:
                flt.add_rule(start, end, 1)  # 1 = blocked
            except (ValueError, RuntimeError):
                continue
        self.session.set_ip_filter(flt)

    def _apply_defaults(self, handle) -> None:
        s = self.settings
        handle.set_max_connections(s["max_connections_per_torrent"] or -1)
        handle.set_max_uploads(s["max_uploads_per_torrent"] or -1)

    # -- adding ------------------------------------------------------------

    def _absolute(self, text: str) -> Path:
        """A folder as an absolute path; a relative one is placed under the save folder, not the working directory."""
        path = Path(str(text)).expanduser()
        if not path.is_absolute():
            base = Path(self.settings["save_path"] or "").expanduser() if self.settings["save_path"] else None
            if base is None or not base.is_absolute():
                base = Path.home() / "Downloads"
            path = base / path
        return path

    def add(
        self,
        source: Any,
        save_path: str = "",
        *,
        paused: bool | None = None,
        sequential: bool | None = None,
        label: str = "",
        file_priorities: list[int] | None = None,
        trackers: Iterable[str] = (),
        force_start: bool = False,
        choose_files: bool = False,
    ) -> str:
        """Add a magnet link, a .torrent file path, .torrent bytes, or an http(s) link to a .torrent.

        Returns the torrent's id. Adding one that is already in the session returns its id without changes.
        """
        fetched = None
        if isinstance(source, str) and re.match(r"https?://", source.strip(), re.I):
            fetched = self._fetch_torrent(source.strip())  # slow: done before the engine lock is taken
        with self._lock:
            self.last_add_was_duplicate = False
            params, existing_id = self._params_from(source, fetched)
            if existing_id and existing_id in self._handles:
                self.last_add_was_duplicate = True
                return existing_id
            rule = None
            if isinstance(source, str) and source.lower().startswith(("http://", "https://")):
                from core.downloads import siterules  # a .torrent link follows the rule for its site

                try:
                    rule = siterules.rule_for(source)
                except Exception:  # noqa: BLE001
                    rule = None
            if rule and rule.get("folder") and not save_path:
                save_path = rule["folder"]
            if not label and self.settings["tracker_labels"]:
                found = list(params.trackers)
                if params.ti is not None:
                    import warnings

                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        found += [t.url for t in params.ti.trackers()]
                label = tracker_label(self.settings["tracker_labels"], found)
            if label and not save_path:
                save_path = label_folder(self.settings["label_folders"], label)
            chosen = save_path or self.settings["save_path"]
            save = self._absolute(chosen) if chosen else Path.home() / "Downloads"
            try:
                save.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TorrentError(f"Cannot use the save folder {save}: {exc}") from exc
            params.save_path = str(save)
            if params.ti is not None:  # a .torrent file: the size is known before anything is stored
                from core.downloads import guards

                needed = int(params.ti.total_size())
                if file_priorities:  # only the files that will be downloaded need room
                    selected = self._expand_priorities(params.ti, file_priorities)
                    sizes = params.ti.layout()
                    needed = sum(int(sizes.file_size(i)) for i, priority in enumerate(selected) if priority > 0)
                problem = guards.space_problem(save, needed, guards.reserve_bytes(self.settings["min_free_space_mb"]))
                if problem:
                    raise TorrentError(problem)
            incomplete = ""
            if self.settings["incomplete_path"]:
                # Files are written here while the torrent downloads and moved to ``save`` when it finishes.
                folder = self._absolute(self.settings["incomplete_path"])
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise TorrentError(f"Cannot use the folder for incomplete torrents {folder}: {exc}") from exc
                if folder != save:
                    incomplete = str(folder)
                    params.save_path = incomplete
            params.storage_mode = (
                lt.storage_mode_t.storage_mode_allocate
                if self.settings["preallocate"]
                else lt.storage_mode_t.storage_mode_sparse
            )
            flags = params.flags | lt.torrent_flags.auto_managed
            flags &= ~lt.torrent_flags.duplicate_is_error
            if paused if paused is not None else self.settings["add_paused"]:
                flags |= lt.torrent_flags.paused
                flags &= ~lt.torrent_flags.auto_managed  # paused by choice, so the queue must not start it
            else:
                flags &= ~lt.torrent_flags.paused
            if sequential if sequential is not None else self.settings["sequential_by_default"]:
                flags |= lt.torrent_flags.sequential_download
            if self.settings["super_seeding_by_default"]:
                flags |= lt.torrent_flags.super_seeding
            if force_start:
                flags &= ~lt.torrent_flags.auto_managed
                flags &= ~lt.torrent_flags.paused
            wait_for_choice = bool(choose_files) and params.ti is None  # a magnet: pause once its file list is known
            if wait_for_choice:
                flags &= ~lt.torrent_flags.paused
            params.flags = flags
            wanted = [t.strip() for t in trackers if t and t.strip()]
            if self.settings["extra_trackers_enabled"]:
                wanted += [t.strip() for t in self.settings["extra_trackers"].splitlines() if t.strip()]
            for url in wanted:
                if url not in params.trackers:
                    params.trackers.append(url)
            if file_priorities and params.ti is not None:
                params.file_priorities = self._expand_priorities(params.ti, file_priorities)
            try:
                handle = self.session.add_torrent(params)
                ident = info_hash_of(handle)
            except (RuntimeError, ValueError, TypeError) as exc:
                raise TorrentError(f"The engine would not add this torrent: {exc}") from exc
            if ident in self._handles:  # already there under an id we could not predict
                self.last_add_was_duplicate = True
                return ident
            if rule:
                if rule.get("limit_kbps"):
                    handle.set_download_limit(int(rule["limit_kbps"]) * KIB)
                if rule.get("scan"):
                    self._meta.setdefault(ident, {})["scan"] = rule["scan"]
            self._handles[ident] = handle
            self._apply_defaults(handle)
            self._meta.setdefault(ident, {}).update(
                {
                    "label": label,
                    "added_on": int(time.time()),
                    "force_start": bool(force_start),
                    "ratio_limit": USE_GLOBAL,
                    "seed_time_limit": USE_GLOBAL,
                    "source": source if isinstance(source, str) and is_magnet(source) else "",
                    "save_path": str(save),
                    "incomplete": incomplete,
                }
            )
            if wait_for_choice:
                self._meta[ident]["await_files"] = True
                self._meta[ident]["start_paused"] = bool(paused if paused is not None else self.settings["add_paused"])
            if params.ti is not None:
                self._store_torrent_file(ident, params.ti, self._raw_torrent)
                if not file_priorities:
                    self._apply_skip_patterns(handle)
            self._save_meta()
            return ident

    def _apply_skip_patterns(self, handle) -> None:
        """Leave out files that match the person's skip patterns (never all of them)."""
        patterns = self.settings["skip_patterns"]
        info = handle.torrent_file()
        if not patterns or info is None:
            return
        storage = info.layout()
        current = list(handle.get_file_priorities()) or [4] * storage.num_files()
        changed = list(current)
        for index in range(storage.num_files()):
            if not self._is_pad(storage, index) and skip_matches(patterns, storage.file_path(index)):
                changed[index] = 0
        if changed != current and any(level for index, level in enumerate(changed) if not self._is_pad(storage, index)):
            handle.prioritize_files(changed)

    @staticmethod
    def _is_pad(storage, index: int) -> bool:
        return bool(storage.file_flags(index) & lt.file_storage.flag_pad_file)

    def _expand_priorities(self, info, visible: list[int]) -> list[int]:
        """Priorities for the files a person sees (padding files are hidden) -> the full list libtorrent wants."""
        storage = info.layout()
        out, pos = [], 0
        for index in range(storage.num_files()):
            if self._is_pad(storage, index):
                out.append(0)
            else:
                out.append(max(0, min(7, int(visible[pos]))) if pos < len(visible) else 4)
                pos += 1
        return out

    def _params_from(self, source: Any, fetched: bytes | None = None):
        self._raw_torrent = None
        if isinstance(source, (bytes, bytearray)):
            return self._params_from_bytes(bytes(source))
        text = str(source or "").strip()
        if not text:
            raise TorrentError("Nothing to add.")
        if is_magnet(text):
            try:
                params = lt.parse_magnet_uri(text)
            except (RuntimeError, ValueError) as exc:
                raise TorrentError(f"That magnet link is not valid: {exc}") from exc
            return params, magnet_info_hash(text)
        if re.match(r"https?://", text, re.I):
            return self._params_from_bytes(fetched if fetched is not None else self._fetch_torrent(text))
        path = Path(text)
        if not path.is_file():
            raise TorrentError(f"Not a magnet link, a web address or a file that exists: {text}")
        if path.stat().st_size > MAX_TORRENT_FILE:
            raise TorrentError("That file is too large to be a .torrent file.")
        return self._params_from_bytes(path.read_bytes())

    def _params_from_bytes(self, data: bytes):
        try:
            info = lt.torrent_info(lt.bdecode(data))  # type: ignore[arg-type]
        except (RuntimeError, ValueError, TypeError) as exc:
            raise TorrentError(f"That is not a valid .torrent file: {exc}") from exc
        params = lt.add_torrent_params()
        params.ti = info
        self._raw_torrent = data
        hashes = info.info_hashes()
        return params, str(hashes.v1 if hashes.has_v1() else hashes.v2)

    def _fetch_torrent(self, url: str) -> bytes:
        try:
            from core.net.netpolicy import NetworkPolicy, default_proxy

            opener = NetworkPolicy.from_options({"proxy": default_proxy()}).opener()
        except Exception:  # noqa: BLE001 - fall back to the plain opener
            opener = urllib.request.build_opener()
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with opener.open(request, timeout=30) as response:
                data = response.read(MAX_TORRENT_FILE + 1)
        except Exception as exc:  # noqa: BLE001
            raise TorrentError(f"Could not download the .torrent file: {exc}") from exc
        if len(data) > MAX_TORRENT_FILE:
            raise TorrentError("That file is too large to be a .torrent file.")
        return data

    def _store_torrent_file(self, ident: str, info, raw: bytes | None = None) -> None:
        try:
            handle = self._handles.get(ident)
            urls = [t["url"] for t in handle.trackers()] if handle is not None and handle.is_valid() else []
            atomic_write(self.dir / f"{ident}.torrent", raw or torrent_bytes(info, urls))
        except (RuntimeError, OSError, KeyError):
            pass

    # -- looking ------------------------------------------------------------

    def ids(self) -> list[str]:
        with self._lock:
            return list(self._handles)

    def _handle(self, ident: str):
        handle = self._handles.get(ident)
        if handle is None or not handle.is_valid():
            raise TorrentError("That torrent is not in the list.")
        return handle

    def torrents(self) -> list[dict]:
        with self._lock:
            return [self._summary(i, h) for i, h in self._handles.items() if h.is_valid()]

    def _state_text(self, st) -> str:
        flags = st.flags
        if st.errc.value() != 0:
            return "Error"
        paused = bool(flags & lt.torrent_flags.paused)
        managed = bool(flags & lt.torrent_flags.auto_managed)
        if paused and managed:
            return "Queued"
        if paused:
            return "Paused"
        names = {
            lt.torrent_status.checking_files: "Checking",
            lt.torrent_status.checking_resume_data: "Checking",
            lt.torrent_status.downloading_metadata: "Getting info",
            lt.torrent_status.allocating: "Allocating",
            lt.torrent_status.seeding: "Seeding",
            lt.torrent_status.finished: "Completed",
        }
        if st.state in names:
            return names[st.state]
        if all_wanted_done(st):
            return "Seeding" if st.is_seeding else "Completed"
        if st.download_rate == 0 and st.num_peers == 0:
            return "Stalled"
        return "Downloading"

    def _summary(self, ident: str, handle) -> dict:
        st = handle.status()
        meta = self._meta.get(ident, {})
        done = st.total_wanted_done
        wanted = st.total_wanted
        ratio = share_ratio(st)
        state = self._state_text(st)
        if state == "Paused" and meta.get("seed_stopped") and all_wanted_done(st):
            state = "Completed"  # seeding was stopped on purpose: it is finished, not paused
        return {
            "id": ident,
            "name": st.name or meta.get("name_hint", "") or ident,
            "state": state,
            "progress": round(float(st.progress) * 100, 2)
            if all_wanted_done(st)
            else min(99.99, round(float(st.progress) * 100, 2)),
            "size": int(wanted),
            "done": int(done),
            "total_size": int(st.total_wanted),
            "down_rate": int(st.download_payload_rate),
            "up_rate": int(st.upload_payload_rate),
            "downloaded": int(st.all_time_download),
            "uploaded": int(st.all_time_upload),
            "session_downloaded": int(st.total_payload_download),
            "session_uploaded": int(st.total_payload_upload),
            "ratio": round(ratio, 3),
            "peers": int(st.num_peers - st.num_seeds),
            "seeds": int(st.num_seeds),
            "peers_total": int(st.list_peers),
            "seeds_total": int(st.list_seeds),
            "availability": round(float(st.distributed_copies), 2) if st.distributed_copies >= 0 else 0.0,
            "eta": self._eta(st),
            "queue_position": int(st.queue_position),
            "save_path": st.save_path,
            "label": meta.get("label", ""),
            "added_on": int(meta.get("added_on", 0)),
            "completed_on": int(st.completed_time or 0),
            "active_seconds": _secs(st.active_duration),
            "seeding_seconds": _secs(st.seeding_duration),
            "has_metadata": bool(st.has_metadata),
            "is_seeding": bool(st.is_seeding),
            "is_finished": all_wanted_done(st),
            "paused": bool(st.flags & lt.torrent_flags.paused),
            "force_start": bool(meta.get("force_start")),
            "awaiting_files": bool(meta.get("await_files")) and bool(st.has_metadata),
            "scan_status": meta.get("scan_status", ""),
            "scan_detail": meta.get("scan_detail", ""),
            "waiting_for_disk": bool(meta.get("disk_paused")),
            "sequential": bool(st.flags & lt.torrent_flags.sequential_download),
            "super_seeding": bool(st.flags & lt.torrent_flags.super_seeding),
            "private": self._is_private(handle, st),
            "error": _decode(st.errc.message()) if st.errc.value() else "",
            "ratio_limit": meta.get("ratio_limit", USE_GLOBAL),
            "seed_time_limit": meta.get("seed_time_limit", USE_GLOBAL),
            "download_limit": handle.download_limit(),
            "upload_limit": handle.upload_limit(),
        }

    @staticmethod
    def _is_private(handle, st) -> bool:
        info = handle.torrent_file() if st.has_metadata else None
        return bool(info.priv()) if info else False

    @staticmethod
    def _eta(st) -> int:
        remaining = st.total_wanted - st.total_wanted_done
        rate = st.download_payload_rate
        return int(remaining / rate) if remaining > 0 and rate > 0 else -1

    def detail(self, ident: str, *, peers: bool = True, pieces_buckets: int = 200) -> dict:
        """Everything about one torrent: files, trackers, peers, piece map and torrent information."""
        with self._lock:
            handle = self._handle(ident)
            out = self._summary(ident, handle)
            st = handle.status()
            info = handle.torrent_file() if st.has_metadata else None
            files: list[dict] = []
            if info is not None:
                progress = handle.file_progress()
                priorities = list(handle.get_file_priorities())
                pending = self.__dict__.get("_pending_prio", {}).get(ident)
                if pending:
                    if priorities == pending[0] or time.time() - pending[1] > 5 or len(pending[0]) != len(priorities):
                        self.__dict__["_pending_prio"].pop(ident, None)
                    else:
                        priorities = pending[0]
                storage = info.layout()
                for index in range(storage.num_files()):
                    if self._is_pad(storage, index):
                        continue  # alignment padding in v2 / hybrid torrents is not a real file
                    size = storage.file_size(index)
                    files.append(
                        {
                            "index": index,
                            "path": storage.file_path(index),
                            "size": int(size),
                            "done": int(progress[index]) if index < len(progress) else 0,
                            "priority": int(priorities[index]) if index < len(priorities) else 4,
                            "priority_name": PRIORITY_NAMES.get(
                                int(priorities[index]) if index < len(priorities) else 4, "normal"
                            ),
                        }
                    )
                out["info"] = {
                    "comment": _decode(info.comment()),
                    "creator": _decode(info.creator()),
                    "created": int(info.creation_date() or 0) if info.creation_date() else 0,
                    "piece_length": int(info.piece_length()),
                    "pieces": int(info.num_pieces()),
                    "info_hash": ident,
                    "total_size": int(info.total_size()),
                    "files": len(files),
                    "magnet": lt.make_magnet_uri(handle),
                    "web_seeds": [str(u) for u in handle.url_seeds()],
                }
            else:
                out["info"] = {"info_hash": ident, "magnet": lt.make_magnet_uri(handle), "files": 0}
            out["files"] = files
            out["trackers"] = self._trackers(handle)
            out["peer_list"] = self._peers(handle) if peers else []
            out["pieces"] = self._piece_map(st, pieces_buckets)
            out["max_connections"] = handle.max_connections() if hasattr(handle, "max_connections") else -1
            return out

    def _trackers(self, handle) -> list[dict]:
        rows = []
        for entry in handle.trackers():
            ends = entry.get("endpoints", []) if isinstance(entry, dict) else []
            message, fails, working, updating = "", 0, False, False
            seeds = peers = downloaded = -1
            for end in ends:
                for info in end.get("info_hashes", [end]) if isinstance(end, dict) else []:
                    info = info if isinstance(info, dict) else {}
                    message = info.get("message") or message
                    fails = max(fails, int(info.get("fails", 0) or 0))
                    working = working or bool(
                        info.get("is_working", False) if "is_working" in info else info.get("verified", False)
                    )
                    updating = updating or bool(info.get("updating", False))
                    seeds = max(seeds, int(info.get("scrape_complete", -1)))
                    peers = max(peers, int(info.get("scrape_incomplete", -1)))
                    downloaded = max(downloaded, int(info.get("scrape_downloaded", -1)))
            if updating:
                status = "Updating"
            elif working:
                status = "Working"
            elif fails:
                status = "Not working"
            else:
                status = "Not contacted yet"
            rows.append(
                {
                    "url": entry.get("url", "") if isinstance(entry, dict) else str(entry),
                    "tier": int(entry.get("tier", 0)) if isinstance(entry, dict) else 0,
                    "status": status,
                    "message": _decode(message),
                    "fails": fails,
                    "seeds": seeds,
                    "peers": peers,
                    "downloaded": downloaded,
                }
            )
        return rows

    def _peers(self, handle) -> list[dict]:  # noqa: C901
        rows: list[dict[str, Any]] = []
        for peer in handle.get_peer_info():
            ip = peer.ip
            flags = []
            if peer.flags & peer.interesting:
                flags.append("interested")
            if peer.flags & peer.choked:
                flags.append("choked")
            if peer.flags & peer.remote_interested:
                flags.append("peer interested")
            if peer.flags & peer.remote_choked:
                flags.append("peer choked")
            if peer.flags & peer.rc4_encrypted or peer.flags & peer.plaintext_encrypted:
                flags.append("encrypted")
            if peer.flags & peer.on_parole:
                flags.append("parole")
            rows.append(
                {
                    "address": f"{ip[0]}:{ip[1]}",
                    "client": _decode(peer.client),
                    "progress": round(float(peer.progress) * 100, 1),
                    "down_rate": int(peer.payload_down_speed),
                    "up_rate": int(peer.payload_up_speed),
                    "downloaded": int(peer.total_download),
                    "uploaded": int(peer.total_upload),
                    "flags": ", ".join(flags),
                    "connection": _connection_kind(peer),
                    "country": _decode(getattr(peer, "country", b"")),
                }
            )
        rows.sort(key=lambda r: -(r["down_rate"] + r["up_rate"]))
        return rows

    @staticmethod
    def _piece_map(st, buckets: int) -> dict:
        pieces = list(st.pieces) if st.has_metadata else []
        total = len(pieces)
        if not total:
            return {"total": 0, "have": 0, "map": []}
        buckets = max(1, min(buckets, total))
        size = total / buckets
        out = []
        for b in range(buckets):
            chunk = pieces[int(b * size) : max(int(b * size) + 1, int((b + 1) * size))]
            out.append(round(sum(1 for p in chunk if p) / len(chunk), 2))
        return {"total": total, "have": int(sum(1 for p in pieces if p)), "map": out}

    def activity(self) -> dict:
        """How many torrents are working: ``active`` (downloading, checking, getting info), ``queued``,
        ``paused`` (not finished) and ``seeding``."""
        counts = {"active": 0, "queued": 0, "paused": 0, "seeding": 0}
        for t in self.torrents():
            if t["state"] in ("Downloading", "Stalled", "Checking", "Getting info", "Allocating"):
                counts["active"] += 1
            elif t["state"] == "Queued":
                counts["queued"] += 1
            elif t["state"] == "Paused" and not t["is_finished"]:
                counts["paused"] += 1
            elif t["state"] == "Seeding":
                counts["seeding"] += 1
        return counts

    def global_status(self) -> dict:
        with self._lock:
            import warnings

            with warnings.catch_warnings():  # session.status() is deprecated but is the only plain totals call
                warnings.simplefilter("ignore", DeprecationWarning)
                st = self.session.status()
            torrents = self.torrents()
            return {
                "down_rate": int(st.payload_download_rate),
                "up_rate": int(st.payload_upload_rate),
                "total_downloaded": int(st.total_payload_download),
                "total_uploaded": int(st.total_payload_upload),
                "dht_nodes": int(st.dht_nodes),
                "peers": int(st.num_peers),
                "listen_port": int(self.session.listen_port()),
                "alt_speed_active": self._alt_active,
                "torrents": len(torrents),
                "downloading": sum(1 for t in torrents if t["state"] == "Downloading"),
                "seeding": sum(1 for t in torrents if t["state"] == "Seeding"),
                "paused": self.session.is_paused(),
                "libtorrent": version(),
            }

    # -- controlling ------------------------------------------------------------

    def pause(self, ident: str) -> None:
        with self._lock:
            handle = self._handle(ident)
            handle.unset_flags(lt.torrent_flags.auto_managed)
            handle.pause()
            self._meta.setdefault(ident, {})["force_start"] = False
            self._meta[ident].pop("seed_stopped", None)
            self._meta[ident].pop("disk_paused", None)  # paused by choice now: free space must not resume it
            self._save_meta()

    def stop_seeding(self, ident: str) -> None:
        """Stop a finished torrent (it stays in the list, paused). A torrent still downloading is not touched."""
        with self._lock:
            handle = self._handle(ident)
            if not all_wanted_done(handle.status()):
                raise TorrentError("This torrent is still downloading. Use Pause instead.")
        self.pause(ident)
        self._mark_seed_stopped(ident)
        self._event("limit_pause", ident, "Stopped seeding")

    def _mark_seed_stopped(self, ident: str) -> None:
        with self._lock:
            self._meta.setdefault(ident, {})["seed_stopped"] = True
            self._save_meta()

    def resume(self, ident: str) -> None:
        """Start it, but let the queue limits decide when."""
        with self._lock:
            handle = self._handle(ident)
            handle.set_flags(lt.torrent_flags.auto_managed)
            handle.resume()
            self._meta.setdefault(ident, {})["force_start"] = False
            self._meta[ident].pop("seed_stopped", None)
            self._save_meta()

    def force_start(self, ident: str) -> None:
        """Start it now, ignoring the queue limits."""
        with self._lock:
            handle = self._handle(ident)
            handle.unset_flags(lt.torrent_flags.auto_managed)
            handle.resume()
            self._meta.setdefault(ident, {})["force_start"] = True
            self._meta[ident].pop("seed_stopped", None)
            self._save_meta()

    def remove(self, ident: str, delete_files: bool = False) -> None:
        with self._lock:
            handle = self._handle(ident)
            self.session.remove_torrent(handle, lt.session.delete_files if delete_files else 0)
            self._handles.pop(ident, None)
            self._meta.pop(ident, None)
            self.__dict__.get("_pending_prio", {}).pop(ident, None)
            for suffix in (".fastresume", ".torrent"):
                try:
                    (self.dir / f"{ident}{suffix}").unlink()
                except OSError:
                    pass
            self._save_meta()

    def recheck(self, ident: str) -> None:
        with self._lock:
            self._handle(ident).force_recheck()

    def reannounce(self, ident: str) -> None:
        with self._lock:
            self._handle(ident).force_reannounce()

    def set_sequential(self, ident: str, on: bool) -> None:
        with self._lock:
            handle = self._handle(ident)
            (handle.set_flags if on else handle.unset_flags)(lt.torrent_flags.sequential_download)

    def set_super_seeding(self, ident: str, on: bool) -> None:
        with self._lock:
            handle = self._handle(ident)
            (handle.set_flags if on else handle.unset_flags)(lt.torrent_flags.super_seeding)

    def set_limits(
        self,
        ident: str,
        *,
        download_kib: int | None = None,
        upload_kib: int | None = None,
        max_connections: int | None = None,
        max_uploads: int | None = None,
    ) -> None:
        """Per-torrent limits; 0 or less means unlimited."""
        with self._lock:
            handle = self._handle(ident)
            if download_kib is not None:
                handle.set_download_limit(max(0, int(download_kib)) * KIB)
            if upload_kib is not None:
                handle.set_upload_limit(max(0, int(upload_kib)) * KIB)
            if max_connections is not None:
                handle.set_max_connections(int(max_connections) if max_connections > 0 else -1)
            if max_uploads is not None:
                handle.set_max_uploads(int(max_uploads) if max_uploads > 0 else -1)

    def set_seeding_rules(self, ident: str, *, ratio: float | None = None, minutes: int | None = None) -> None:
        """Per-torrent seeding limits. -2 follows the global rule, -1 means no limit."""
        with self._lock:
            self._handle(ident)
            meta = self._meta.setdefault(ident, {})
            if ratio is not None:
                meta["ratio_limit"] = USE_GLOBAL if ratio == USE_GLOBAL else (UNLIMITED if ratio < 0 else float(ratio))
            if minutes is not None:
                meta["seed_time_limit"] = (
                    USE_GLOBAL if minutes == USE_GLOBAL else (UNLIMITED if minutes < 0 else int(minutes))
                )
            self._save_meta()

    def set_label(self, ident: str, label: str) -> None:
        with self._lock:
            self._handle(ident)
            self._meta.setdefault(ident, {})["label"] = str(label or "").strip()[:60]
            self._save_meta()

    def finish_file_choice(self, ident: str, priorities: dict[int, Any] | None = None) -> None:
        """After a magnet's file list was shown: apply the person's choice, then start the download
        (unless they asked for it to be added paused)."""
        with self._lock:
            handle = self._handle(ident)
            if priorities:
                result = list(handle.get_file_priorities())
                for index, value in priorities.items():
                    if 0 <= int(index) < len(result):
                        result[int(index)] = self._level(value)
                if result and not any(result):
                    raise TorrentError("Choose at least one file.")
        if priorities:
            self.set_file_priorities(ident, priorities)
        with self._lock:
            meta = self._meta.setdefault(ident, {})
            keep_paused = bool(meta.pop("start_paused", False))
            meta.pop("await_files", None)
            forced = bool(meta.get("force_start"))
            self._save_meta()
        if keep_paused:
            self.pause(ident)
        elif forced:
            self.force_start(ident)
        else:
            self.resume(ident)

    @staticmethod
    def _level(value: Any) -> int:
        try:
            return PRIORITIES.get(value, 0) if isinstance(value, str) else int(value)
        except (TypeError, ValueError, OverflowError):
            raise TorrentError(f"Unknown priority: {value}") from None

    def set_file_priorities(self, ident: str, priorities: dict[int, Any]) -> None:
        """``{file index: 'skip'|'low'|'normal'|'high'|'max' or 0-7}``."""
        with self._lock:
            handle = self._handle(ident)
            current = list(handle.get_file_priorities())
            if not current:
                raise TorrentError("The file list is not known yet (still getting the torrent's information).")
            for index, value in priorities.items():
                try:
                    index = int(index)
                    level = PRIORITIES.get(value) if isinstance(value, str) else int(value)
                except (TypeError, ValueError, OverflowError):
                    raise TorrentError(f"Unknown file number or priority: {index}: {value}") from None
                if not 0 <= index < len(current):
                    raise TorrentError(f"There is no file number {index}.")
                if level is None or not 0 <= level <= 7:
                    raise TorrentError(f"Unknown priority: {value}")
                current[index] = level
            handle.prioritize_files(current)
            # libtorrent applies this asynchronously; remember it so detail() does not show stale values
            self.__dict__.setdefault("_pending_prio", {})[ident] = (list(current), time.time())

    def set_trackers(self, ident: str, urls: Iterable[str]) -> None:
        """Replace the tracker list. Each line may be ``url`` (new tier per line)."""
        with self._lock:
            handle = self._handle(ident)
            entries = []
            for tier, url in enumerate(u.strip() for u in urls if u and u.strip()):
                if not re.match(r"(https?|udp|wss?)://", url, re.I):
                    raise TorrentError(f"Not a tracker address: {url}")
                entries.append({"url": url, "tier": tier})
            handle.replace_trackers(entries)

    def add_trackers(self, ident: str, urls: Iterable[str]) -> None:
        with self._lock:
            handle = self._handle(ident)
            known = {t["url"] for t in handle.trackers()}
            tier = len(known)
            for url in (u.strip() for u in urls if u and u.strip()):
                if not re.match(r"(https?|udp|wss?)://", url, re.I):
                    raise TorrentError(f"Not a tracker address: {url}")
                if url not in known:
                    handle.add_tracker({"url": url, "tier": tier})
                    tier += 1

    def remove_trackers(self, ident: str, urls: Iterable[str]) -> None:
        with self._lock:
            handle = self._handle(ident)
            drop = set(urls)
            handle.replace_trackers(
                [{"url": t["url"], "tier": t["tier"]} for t in handle.trackers() if t["url"] not in drop]
            )

    def add_peer(self, ident: str, host: str, port: int) -> None:
        with self._lock:
            handle = self._handle(ident)
            try:
                ipaddress.ip_address(host)
            except ValueError:
                raise TorrentError(f"Not an IP address: {host}") from None
            try:
                number = int(port)
            except (TypeError, ValueError, OverflowError):
                raise TorrentError("The port must be a number between 1 and 65535.") from None
            if not 0 < number < 65536:
                raise TorrentError("The port must be between 1 and 65535.")
            handle.connect_peer((host, number))

    def ban_peer(self, host: str) -> None:
        """Block one address for the rest of this run and keep it in the saved ban list."""
        with self._lock:
            try:
                address = str(ipaddress.ip_address(host))
            except ValueError:
                raise TorrentError(f"Not an IP address: {host}") from None
            lines = [line for line in self.settings["banned_ips"].splitlines() if line.strip()]
            if address not in lines:
                lines.append(address)
            self.settings["banned_ips"] = "\n".join(lines)
            self._apply_filter()
            if self.on_settings_changed is not None:
                try:
                    self.on_settings_changed(dict(self.settings))  # keep the ban after a restart
                except Exception:  # noqa: BLE001
                    suppressed.note()

    def add_web_seed(self, ident: str, url: str) -> None:
        with self._lock:
            if not re.match(r"https?://", url or "", re.I):
                raise TorrentError("A web seed must be an http(s) address.")
            self._handle(ident).add_url_seed(url)

    def move_storage(self, ident: str, path: str) -> None:
        with self._lock:
            if not str(path or "").strip():
                raise TorrentError("Give the folder to move the files to.")
            target = self._absolute(str(path).strip())
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TorrentError(f"Cannot use the folder {target}: {exc}") from exc
            self._handle(ident).move_storage(str(target))

    def queue_move(self, ident: str, where: str) -> None:
        """``up``, ``down``, ``top`` or ``bottom`` in the download queue."""
        with self._lock:
            handle = self._handle(ident)
            actions = {
                "up": handle.queue_position_up,
                "down": handle.queue_position_down,
                "top": handle.queue_position_top,
                "bottom": handle.queue_position_bottom,
            }
            if where not in actions:
                raise TorrentError(f"Unknown queue move: {where}")
            actions[where]()

    def pause_all(self) -> None:
        with self._lock:
            self.session.pause()

    def resume_all(self) -> None:
        with self._lock:
            self.session.resume()

    def magnet_uri(self, ident: str) -> str:
        with self._lock:
            return lt.make_magnet_uri(self._handle(ident))

    def export_torrent(self, ident: str, path: str) -> str:
        """Write the .torrent file (only possible once the torrent's information is known)."""
        with self._lock:
            handle = self._handle(ident)
            info = handle.torrent_file()
            if info is None:
                raise TorrentError("The torrent's information has not arrived yet.")
            stored = self.dir / f"{ident}.torrent"
            raw = stored.read_bytes() if stored.exists() else torrent_bytes(info, [t["url"] for t in handle.trackers()])
            atomic_write(Path(path), raw)
            return str(path)

    # -- the periodic work ------------------------------------------------------------

    def events(self) -> list[dict]:
        """Things that happened since the last call: finished, error, metadata, moved, warning."""
        with self._lock:
            out, self._events = self._events, []
            return out

    def _event(self, kind: str, ident: str, message: str) -> None:
        self._events.append({"type": kind, "id": ident, "message": message, "time": time.time()})
        del self._events[:-500]

    def _network_note(self, kind: str, message: str) -> None:
        """Why peers cannot be found (the port could not be opened, the DHT routers cannot be reached): shown once
        per kind, so a torrent stuck on "Getting info" comes with a reason instead of silence."""
        notes = self.__dict__.setdefault("_net_notes", set())
        if kind in notes:
            return
        notes.add(kind)
        what = (
            "Cannot listen for connections"
            if kind == "listen_failed_alert"
            else "The DHT (peer discovery) cannot reach its routers; magnet links without trackers will wait"
        )
        self._event("network", "", f"{what}: {str(message)[:200]}")

    def tick(self, now: datetime | None = None) -> None:
        """Call about once a second."""
        with self._lock:
            if self._closed:
                return
            self._process_alerts()
            self._enforce_seeding_limits()
            self._guard_disk()
            self._follow_alt_speed(now)
            if time.monotonic() - self._last_resume >= self.settings["resume_save_seconds"]:
                self.save_resume_all()
                self.save_session_state()

    def _follow_alt_speed(self, now: datetime | None) -> None:
        want = effective_alt_speed(self.settings, now)
        if want != self._alt_active:
            self._alt_active = want
            s = self.settings
            self.session.apply_settings(
                {
                    "download_rate_limit": (s["alt_download_limit"] if want else s["download_limit"]) * KIB,
                    "upload_rate_limit": (s["alt_upload_limit"] if want else s["upload_limit"]) * KIB,
                }
            )
            self._event("alt_speed", "", "Alternative speed limits " + ("on" if want else "off"))

    def _process_alerts(self) -> None:
        for alert in self.session.pop_alerts():
            try:
                self._handle_alert(alert)
            except Exception as exc:  # noqa: BLE001 - one bad alert must not drop the rest of the batch
                self._event("warning", "", f"Could not handle a torrent event ({type(alert).__name__}): {exc}")

    def _handle_alert(self, alert) -> None:
        kind = type(alert).__name__
        try:
            handle: Any = getattr(alert, "handle", None)
            ident = info_hash_of(handle) if handle is not None and handle.is_valid() else ""
        except Exception:  # noqa: BLE001
            ident = ""
        if kind == "save_resume_data_alert" and ident:
            try:
                atomic_write(self.dir / f"{ident}.fastresume", lt.write_resume_data_buf(alert.params))
            except OSError:
                pass
        elif kind == "torrent_finished_alert":
            # libtorrent also posts this when a torrent that finished in an earlier session is loaded again and found
            # complete. That is not news: no notification, History entry or scan on every launch.
            if ident and self._finished_before(ident, handle):
                return
            self._event("finished", ident, _attr(alert, "torrent_name"))
            if ident and ident in self._handles:
                meta = self._meta.setdefault(ident, {})
                meta["completed_on"] = int(time.time())
                final = meta.get("incomplete") and meta.get("save_path")
                if final:
                    try:
                        handle.move_storage(str(final))  # out of the folder for unfinished torrents
                    except RuntimeError:
                        pass
                    meta["incomplete"] = ""
                self._save_meta()
                handle.save_resume_data(lt.torrent_handle.save_info_dict)
                self._start_scan(ident, handle)
        elif kind == "metadata_received_alert" and ident:
            self._store_torrent_file(ident, handle.torrent_file())
            if self.settings["extra_trackers_enabled"]:
                self.add_trackers(
                    ident,
                    [
                        u
                        for u in self.settings["extra_trackers"].splitlines()
                        if re.match(r"\s*(https?|udp|wss?)://", u, re.I)
                    ],
                )
            self._event("metadata", ident, handle.status().name)
            if not self._meta.get(ident, {}).get("await_files"):
                self._apply_skip_patterns(handle)
            if self._meta.get(ident, {}).get("await_files"):
                handle.unset_flags(lt.torrent_flags.auto_managed)
                handle.pause()  # no data is fetched until the person has chosen files
            handle.save_resume_data(lt.torrent_handle.save_info_dict)
        elif kind in ("torrent_error_alert", "file_error_alert"):
            self._event("error", ident, alert.message())
        elif kind == "storage_moved_alert":
            self._event("moved", ident, _attr(alert, "storage_path"))
        elif kind == "storage_moved_failed_alert":
            self._event("error", ident, alert.message())
        elif kind == "tracker_error_alert":
            self._event("tracker_error", ident, alert.message())
        elif kind == "listen_failed_alert":
            self._network_note(kind, alert.message())
            if not getattr(self, "_port_fallback", False):  # the port is taken (another torrent client) or reserved
                self._port_fallback = True
                try:
                    self.session.apply_settings(
                        {"listen_interfaces": _listen_interfaces({**self.settings, "listen_port": 0})}
                    )
                except Exception:  # noqa: BLE001 - the port fallback is best effort
                    suppressed.note()
        elif kind == "dht_error_alert":
            self._network_note(kind, alert.message())

    # -- disk space ------------------------------------------------------------------------

    def _guard_disk(self) -> None:
        """Pause downloads that no longer fit (or when the drive is nearly full); resume them when space returns."""
        if time.monotonic() - self._last_disk_check < 10.0:
            return
        self._last_disk_check = time.monotonic()
        from core.downloads import guards

        reserve = guards.reserve_bytes(self.settings["min_free_space_mb"])
        for ident, handle in list(self._handles.items()):
            if not handle.is_valid():
                continue
            st = handle.status()
            meta = self._meta.setdefault(ident, {})
            if not reserve:
                if meta.pop("disk_paused", None):
                    self._resume_after_space(handle)
                continue
            if all_wanted_done(st) or not st.has_metadata:
                continue
            remaining = max(0, int(st.total_wanted - st.total_wanted_done))
            problem = guards.space_problem(st.save_path, remaining, reserve)
            paused = bool(st.flags & lt.torrent_flags.paused)
            if problem and not paused:
                handle.unset_flags(lt.torrent_flags.auto_managed)
                handle.pause()
                meta["disk_paused"] = True
                self._event("low_disk", ident, problem)
            elif not problem and meta.get("disk_paused"):
                meta.pop("disk_paused", None)
                self._resume_after_space(handle)
                self._event("disk_resumed", ident, "Free space is back; resumed")

    @staticmethod
    def _resume_after_space(handle) -> None:
        handle.set_flags(lt.torrent_flags.auto_managed)
        handle.resume()

    # -- virus scan ------------------------------------------------------------------------

    def _file_paths(self, handle) -> list[str]:
        info = handle.torrent_file()
        if info is None:
            return []
        root = handle.status().save_path
        files = info.layout()
        try:
            wanted = list(handle.get_file_priorities())
        except Exception:  # noqa: BLE001
            wanted = []
        # A file the user chose not to download is never on disk; scanning it would report "removed by your antivirus".
        return [
            str(Path(root) / files.file_path(i)) for i in range(files.num_files()) if i >= len(wanted) or wanted[i] > 0
        ]

    def _start_scan(self, ident: str, handle) -> None:
        provider = self.scan_rules_provider
        if provider is None:
            return
        try:
            rules = dict(provider() or {})
            paths = self._file_paths(handle)
        except Exception:  # noqa: BLE001
            return
        meta = self._meta.setdefault(ident, {})
        override = meta.get("scan")
        if override == "never":
            return
        if override == "always" and rules.get("mode", "Off") == "Off":
            rules["mode"] = "All files"
        from core.processing.scanner import should_scan

        targets = [p for p in paths if should_scan(rules, p)]
        if not targets:
            return
        meta["scan_status"], meta["scan_detail"] = "running", ""
        threading.Thread(
            target=self._scan_files,
            args=(ident, targets, bool(rules.get("delete"))),
            name="mdu-torrent-scan",
            daemon=True,
        ).start()

    def _scan_files(self, ident: str, targets: list[str], delete: bool) -> None:
        from core.processing.scanner import find_scanner, scan_file

        scanner = find_scanner()
        if scanner is None:
            result = {"status": "unavailable", "detail": "No virus scanner was found."}
        else:
            result = {"status": "clean", "detail": f"{len(targets)} file(s) scanned by {scanner.label}"}
            for path in targets:
                if self._scan_abort.is_set():
                    return  # shutdown() already saved the status as interrupted
                one = scan_file(path, abort_event=self._scan_abort, scanner=scanner)
                if self._scan_abort.is_set():
                    return
                if one["status"] == "infected":
                    result = {"status": "infected", "detail": f"{Path(path).name}: {one.get('detail', '')}"}
                    if delete:
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                    break
                if one["status"] in ("error", "removed") and result["status"] == "clean":
                    result = {"status": one["status"], "detail": one.get("detail", "")}
        with self._lock:
            meta = self._meta.setdefault(ident, {})
            meta["scan_status"], meta["scan_detail"] = result["status"], result["detail"]
            self._save_meta()
            handle = self._handles.get(ident)
            if result["status"] == "infected":
                if handle is not None and handle.is_valid():
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.pause()
                self._event("virus", ident, result["detail"])

    def rescan_interrupted(self) -> None:
        """Start again the virus scans a previous session left unfinished (call once the scan rules are set)."""
        with self._lock:
            todo = [
                (i, h)
                for i, h in self._handles.items()
                if self._meta.get(i, {}).get("scan_status") == "interrupted" and h.is_valid()
            ]
        for ident, handle in todo:
            try:
                if handle.status().is_finished or handle.status().progress >= 1.0:
                    self._start_scan(ident, handle)
            except Exception:  # noqa: BLE001 - one broken handle must not stop the others
                continue

    def _finished_before(self, ident: str, handle: Any) -> bool:
        """True when this torrent was already complete before the current session started."""
        if self._meta.get(ident, {}).get("completed_on"):
            return True
        try:
            done = int(handle.status(0).completed_time or 0)
        except Exception:  # noqa: BLE001
            return False
        return 0 < done < self._started_at - 5

    def _enforce_seeding_limits(self) -> None:
        s = self.settings
        for ident, handle in list(self._handles.items()):
            if not handle.is_valid():
                continue
            st = handle.status()
            if not all_wanted_done(st) or st.flags & lt.torrent_flags.paused:
                continue
            meta = self._meta.get(ident, {})
            ratio_limit = meta.get("ratio_limit", USE_GLOBAL)
            if ratio_limit == USE_GLOBAL:
                ratio_limit = s["ratio_limit"] if s["ratio_limit_enabled"] else UNLIMITED
                if s["stop_when_complete"] and st.all_time_download > 0:  # not for a torrent that was only ever seeded
                    ratio_limit = 0.0
            time_limit = meta.get("seed_time_limit", USE_GLOBAL)
            if time_limit == USE_GLOBAL:
                time_limit = s["seed_time_limit"] if s["seed_time_limit_enabled"] else UNLIMITED
            ratio = share_ratio(st)
            reason = ""
            if ratio_limit >= 0 and ratio >= ratio_limit:
                reason = (
                    "Finished downloading" if ratio_limit == 0 else f"Reached the share ratio limit ({ratio_limit:g})"
                )
            elif time_limit >= 0 and _secs(st.seeding_duration) >= time_limit * 60:
                reason = f"Reached the seeding time limit ({time_limit} min)"
            if reason:
                if s["limit_action"] == "remove":
                    self._event("limit_remove", ident, reason)
                    self.remove(ident, False)
                else:
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.pause()
                    self._meta.setdefault(ident, {})["seed_stopped"] = True
                    self._event("limit_pause", ident, reason)

    # -- saving and restoring ------------------------------------------------------------

    def save_resume_all(self) -> None:
        with self._lock:
            self._last_resume = time.monotonic()
            for handle in self._handles.values():
                if handle.is_valid() and handle.need_save_resume_data():
                    handle.save_resume_data(lt.torrent_handle.save_info_dict)
            self._save_meta()

    def _meta_path(self) -> Path:
        return self.dir / "ui.pages.torrents.json"

    def _load_meta(self) -> None:
        try:
            data = json.loads(self._meta_path().read_text(encoding="utf-8"))
            self._meta = {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            self._meta = {}
        for meta in self._meta.values():
            if meta.get("scan_status") == "running":  # the program ended (or crashed) mid-scan
                meta["scan_status"], meta["scan_detail"] = (
                    "interrupted",
                    "The scan was interrupted when the program closed.",
                )

    def _save_meta(self) -> None:
        try:
            atomic_write(self._meta_path(), json.dumps(self._meta, indent=1).encode("utf-8"))
        except OSError:
            pass

    def _restore(self) -> None:
        for path in sorted(self.dir.glob("*.fastresume")):
            try:
                params = lt.read_resume_data(path.read_bytes())
                ident = path.stem
                if params.ti is None and (self.dir / f"{ident}.torrent").exists():
                    params.ti = lt.torrent_info(lt.bdecode((self.dir / f"{ident}.torrent").read_bytes()))  # type: ignore[arg-type]
                handle = self.session.add_torrent(params)
                self._handles[info_hash_of(handle)] = handle
                self._apply_defaults(handle)
                if self._meta.get(ident, {}).get("force_start"):
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.resume()
            except (RuntimeError, ValueError, OSError):
                self._event("warning", path.stem, f"Could not restore {path.stem}; its resume file is damaged.")
                try:
                    os.replace(path, path.with_suffix(".bad"))  # reported once, not at every start
                except OSError:
                    pass
        self._restore_pending_magnets()

    def _restore_pending_magnets(self) -> None:
        """A magnet whose information never arrived has no resume file (nothing to save yet); without this it would
        vanish at the next start. It is added again from the link kept in the torrent list."""
        for ident, meta in list(self._meta.items()):
            source = meta.get("source")
            if ident in self._handles or not isinstance(source, str) or not is_magnet(source):
                continue
            if (self.dir / f"{ident}.fastresume").exists():
                continue
            try:
                params = lt.parse_magnet_uri(source)
                params.save_path = str(
                    meta.get("incomplete") or meta.get("save_path") or self._absolute(self.settings["save_path"] or "")
                )
                params.flags = (params.flags | lt.torrent_flags.auto_managed) & ~lt.torrent_flags.duplicate_is_error
                handle = self.session.add_torrent(params)
                self._handles[info_hash_of(handle)] = handle
                self._apply_defaults(handle)
            except (RuntimeError, ValueError, TypeError, OSError):
                continue

    def shutdown(self, timeout: float = 15.0) -> None:
        """Save every torrent's progress and stop. Safe to call twice."""
        with self._lock:
            if self._closed:
                return
            self._scan_abort.set()
            for meta in self._meta.values():
                if meta.get("scan_status") == "running":
                    meta["scan_status"], meta["scan_detail"] = (
                        "interrupted",
                        "The scan was interrupted when the program closed.",
                    )
            pending = 0
            for handle in self._handles.values():
                if handle.is_valid() and handle.status().has_metadata:
                    handle.save_resume_data(lt.torrent_handle.save_info_dict | lt.torrent_handle.flush_disk_cache)
                    pending += 1
            self._save_meta()
            self.save_session_state()
        deadline = time.monotonic() + timeout
        while pending > 0 and time.monotonic() < deadline:
            self.session.wait_for_alert(500)
            with self._lock:
                for alert in self.session.pop_alerts():
                    name = type(alert).__name__
                    if name == "save_resume_data_alert":
                        try:
                            atomic_write(
                                self.dir / f"{info_hash_of(alert.handle)}.fastresume",
                                lt.write_resume_data_buf(alert.params),
                            )
                        except Exception:  # noqa: BLE001 - an invalid handle must not stop the shutdown
                            suppressed.note()
                        pending -= 1
                    elif name == "save_resume_data_failed_alert":
                        pending -= 1
        with self._lock:
            self._closed = True
            self.session.pause()
            self._handles.clear()


# ---------------------------------------------------------------------------
# Making a .torrent
# ---------------------------------------------------------------------------


def _sorted_file_entries(src: Path) -> list:
    """The files to share, in name order. (``lt.list_files`` walks the folder in whatever order the file system
    returns, so the same folder gave a different file order on different machines.)"""
    if src.is_file():
        return [lt.create_file_entry(src.name, src.stat().st_size)]
    files = sorted((p for p in src.rglob("*") if p.is_file()), key=lambda p: p.relative_to(src).as_posix())
    return [
        lt.create_file_entry(f"{src.name}/{item.relative_to(src).as_posix()}", item.stat().st_size) for item in files
    ]


def create_torrent(
    path: str,
    out_file: str,
    *,
    trackers: Iterable[str] = (),
    piece_size_kib: int = 0,
    private: bool = False,
    comment: str = "",
    web_seeds: Iterable[str] = (),
    version: str = "v1",
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Build a .torrent for a file or folder. ``piece_size_kib`` 0 lets libtorrent choose. Returns a summary."""
    if lt is None:
        raise TorrentError("BitTorrent support needs the 'libtorrent' package (pip install libtorrent).")
    src = Path(path)
    if not src.exists():
        raise TorrentError(f"{path} does not exist.")
    entries = _sorted_file_entries(src)
    if not entries:
        raise TorrentError("There is nothing to share in that folder.")
    if piece_size_kib and (piece_size_kib & (piece_size_kib - 1) or piece_size_kib < 16):
        raise TorrentError("The piece size must be a power of two, 16 KiB or more.")
    if version not in ("v1", "v2", "hybrid"):
        raise TorrentError("The torrent version must be v1, v2 or hybrid.")
    flags = {"v1": lt.create_torrent.v1_only, "v2": lt.create_torrent.v2_only, "hybrid": 0}[version]
    creator = lt.create_torrent(entries, piece_size_kib * KIB if piece_size_kib else 0, flags)
    for tier, url in enumerate(u.strip() for u in trackers if u and u.strip()):
        creator.add_tracker(url, tier)
    for url in (u.strip() for u in web_seeds if u and u.strip()):
        creator.add_url_seed(url)
    if comment:
        creator.set_comment(comment)
    if private:
        creator.set_priv(True)
    creator.set_creator("Media Downloader Ultra")
    total = creator.num_pieces()
    lt.set_piece_hashes(creator, str(src.parent), (lambda i: progress(i + 1, total)) if progress else (lambda i: None))
    data = lt.bencode(creator.generate())
    atomic_write(Path(out_file), data)
    info = lt.torrent_info(lt.bdecode(data))  # type: ignore[arg-type]
    return {
        "file": str(out_file),
        "info_hash": str(info.info_hashes().v1 if info.info_hashes().has_v1() else info.info_hashes().v2),
        "pieces": total,
        "piece_length": int(info.piece_length()),
        "size": int(info.total_size()),
        "magnet": lt.make_magnet_uri(info),
    }


def read_torrent_files(source: Any) -> dict:
    """Name, size and file list of a .torrent (path or bytes) without adding it, for a "choose files" dialog.

    Padding files (v2 / hybrid torrents) are left out, so the list matches ``add(file_priorities=...)``.
    """
    if lt is None:
        raise TorrentError("BitTorrent support needs the 'libtorrent' package (pip install libtorrent).")
    try:
        if isinstance(source, (bytes, bytearray)):
            data = bytes(source)
        else:
            if Path(str(source)).stat().st_size > MAX_TORRENT_FILE:
                raise TorrentError("That file is too large to be a .torrent file.")
            data = Path(str(source)).read_bytes()
        if len(data) > MAX_TORRENT_FILE:
            raise TorrentError("That file is too large to be a .torrent file.")
        info = lt.torrent_info(lt.bdecode(data))  # type: ignore[arg-type]
    except (RuntimeError, ValueError, TypeError, OSError) as exc:
        raise TorrentError(f"That is not a valid .torrent file: {exc}") from exc
    storage = info.layout()
    files = [
        {"path": storage.file_path(i), "size": int(storage.file_size(i))}
        for i in range(storage.num_files())
        if not storage.file_flags(i) & lt.file_storage.flag_pad_file
    ]
    return {
        "name": info.name(),
        "total": int(info.total_size()),
        "files": files,
        "private": bool(info.priv()),
        "comment": _decode(info.comment()),
        "info_hash": str(info.info_hashes().v1 if info.info_hashes().has_v1() else info.info_hashes().v2),
    }


def has_saved_torrents(data_dir: Path | None = None) -> bool:
    """True when a previous run left torrents behind (so the engine should start with the app)."""
    try:
        if data_dir is None:
            from core.base import APP_DATA_DIR

            data_dir = Path(APP_DATA_DIR) / "torrents"
        return any(Path(data_dir).glob("*.fastresume"))
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Shared engine: one per process, with its own once-a-second ticker thread
# ---------------------------------------------------------------------------


def is_torrent_link(text: str) -> bool:
    """A magnet link, or a web address whose path ends in .torrent."""
    text = (text or "").strip()
    if is_magnet(text):
        return True
    if re.match(r"https?://", text, re.I):
        return urllib.parse.urlparse(text).path.lower().endswith(".torrent")
    return False


_MAGNET_IN_TEXT = re.compile(r"magnet:\?[^\s\"'<>]+", re.I)


def torrent_links_from_text(text: str) -> list[str]:
    """Magnet links and links to .torrent files found in pasted text, in order, without duplicates."""
    found: list[str] = []
    for match in _MAGNET_IN_TEXT.findall(text or ""):
        match = match.rstrip(".,;)")
        if match not in found:
            found.append(match)
    for match in re.findall(r"https?://[^\s\"'<>]+", text or "", re.I):
        match = match.rstrip(".,;)")
        if is_torrent_link(match) and match not in found:
            found.append(match)
    return found


# Earlier versions saved these as the defaults; a saved value that still equals the old default moves to the new one
# (the same numbers qBittorrent uses), a value the person chose is left alone.
_OLD_DEFAULTS = {"max_connections": 200, "max_uploads": 8, "file_pool_size": 40}


def upgrade_old_defaults(raw: dict) -> dict:
    out = dict(raw)
    for key, old in _OLD_DEFAULTS.items():
        if out.get(key) == old:
            out[key] = DEFAULTS[key]
    return out


_SEALED = "enc:"


def _seal_password(settings: dict) -> dict:
    """The proxy password is stored protected (Windows data protection), like the saved site logins."""
    out = dict(settings)
    if out.get("proxy_password"):
        from core.net.logins import protect_password

        out["proxy_password"] = _SEALED + protect_password(out["proxy_password"])  # may raise: then nothing is saved
    return out


def _open_password(raw: dict) -> dict:
    out = dict(raw)
    value = out.get("proxy_password")
    if isinstance(value, str) and value.startswith(_SEALED):
        from core.net.logins import reveal_password

        out["proxy_password"] = reveal_password(value[len(_SEALED) :])
    return out


def load_saved_settings() -> dict:
    try:
        from core.base import db_session

        with db_session() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key='torrent_settings'").fetchone()
        return (
            normalize_settings(upgrade_old_defaults(_open_password(json.loads(row[0]))))
            if row
            else normalize_settings({})
        )
    except Exception:  # noqa: BLE001 - no database yet, or damaged: start from the defaults
        return normalize_settings({})


def save_settings_to_db(settings: dict) -> bool:
    try:
        from core.base import db_session

        with db_session(True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv(key, value) VALUES ('torrent_settings', ?)",
                (json.dumps(_seal_password(normalize_settings(settings))),),
            )
        return True
    except Exception:  # noqa: BLE001
        return False


class TorrentHub:
    """Creates the engine on first use, keeps its settings in the database and ticks it from a background thread."""

    def __init__(self, data_dir: Path | None = None, settings: dict | None = None):
        self._dir = Path(data_dir) if data_dir else None
        self._initial = settings
        self.scan_rules_provider: Callable[[], dict[str, Any]] | None = (
            None  # set by the app; copied to the engine when it starts
        )
        self._engine: TorrentEngine | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_tick_error = ""

    def engine(self) -> TorrentEngine:
        with self._lock:
            if self._engine is None:
                if self._dir is None:
                    from core.base import APP_DATA_DIR

                    self._dir = Path(APP_DATA_DIR) / "torrents"
                settings = self._initial if self._initial is not None else load_saved_settings()
                if not settings.get("save_path"):
                    from core.base import load_settings

                    settings = {
                        **settings,
                        "save_path": (load_settings() or {}).get("folder") or str(Path.home() / "Downloads"),
                    }
                self._engine = TorrentEngine(self._dir, settings)

                def _settings_changed(changed: dict[str, Any]) -> None:
                    save_settings_to_db(changed)
                    self._initial = changed

                self._engine.on_settings_changed = _settings_changed
                self._engine.scan_rules_provider = lambda: (
                    self.scan_rules_provider() if self.scan_rules_provider else {}
                )
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, name="mdu-torrents", daemon=True)
                self._thread.start()
                threading.Thread(target=self._engine.rescan_interrupted, name="mdu-torrent-rescan", daemon=True).start()
            return self._engine

    def running(self) -> bool:
        return self._engine is not None

    def activity(self) -> dict:
        """Torrent counts for the tray and the close button; never starts the engine."""
        engine = self._engine
        try:
            return engine.activity() if engine is not None else {"active": 0, "queued": 0, "paused": 0, "seeding": 0}
        except Exception:  # noqa: BLE001 - a status read must not break the window
            return {"active": 0, "queued": 0, "paused": 0, "seeding": 0}

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                if self._engine is not None:
                    self._engine.tick()
            except Exception as exc:  # noqa: BLE001 - one bad tick must not end the ticker
                text = f"{type(exc).__name__}: {exc}"[:200]
                if text != self._last_tick_error:  # logged once per kind of failure, not every second
                    self._last_tick_error = text
                    logging.getLogger("MediaDownloader").warning("Torrent engine tick failed: %s", text)

    def update_settings(self, settings: dict) -> dict:
        normalized = normalize_settings(settings)
        save_settings_to_db(normalized)
        self._initial = normalized
        return self.engine().apply_settings(normalized) if self._engine is not None else normalized

    def settings(self) -> dict:
        return (
            dict(self._engine.settings)
            if self._engine is not None
            else (normalize_settings(self._initial) if self._initial is not None else load_saved_settings())
        )

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        with self._lock:
            engine, self._engine = self._engine, None
        if engine is not None:
            engine.shutdown()


_HUB: TorrentHub | None = None


def hub() -> TorrentHub:
    global _HUB
    if _HUB is None:
        _HUB = TorrentHub()
    return _HUB


def public_torrent(row: dict) -> dict:
    """The fields the API shows for a torrent in a list."""
    keys = (
        "id",
        "name",
        "state",
        "progress",
        "size",
        "done",
        "down_rate",
        "up_rate",
        "uploaded",
        "downloaded",
        "ratio",
        "peers",
        "seeds",
        "eta",
        "queue_position",
        "save_path",
        "label",
        "added_on",
        "completed_on",
        "paused",
        "sequential",
        "super_seeding",
        "private",
        "error",
        "has_metadata",
        "scan_status",
        "scan_detail",
        "waiting_for_disk",
    )
    out = {k: row.get(k) for k in keys}
    out["kind"] = "torrent"
    out["status"] = row.get("state")
    return out


def _number(value: Any, name: str, integer: bool = False):
    """A finite number from a client (or None); anything else is the person's mistake, not a crash."""
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value != value
        or value in (float("inf"), float("-inf"))
    ):
        raise TorrentError(f'"{name}" must be a number')
    return int(value) if integer else value


def apply_action(engine: TorrentEngine, ident: str, action: str, data: dict | None = None) -> Any:
    """One entry point for every per-torrent control, shared by the API and the window."""
    data = data or {}
    simple = {
        "pause": engine.pause,
        "stop-seeding": engine.stop_seeding,
        "resume": engine.resume,
        "force-start": engine.force_start,
        "recheck": engine.recheck,
        "reannounce": engine.reannounce,
    }
    if action in simple:
        simple[action](ident)
    elif action == "sequential":
        engine.set_sequential(ident, bool(data.get("on", True)))
    elif action == "super-seeding":
        engine.set_super_seeding(ident, bool(data.get("on", True)))
    elif action == "label":
        engine.set_label(ident, str(data.get("label", "")))
    elif action == "limits":
        engine.set_limits(
            ident,
            **{
                k: data[k]
                for k in ("download_kib", "upload_kib", "max_connections", "max_uploads")
                if isinstance(data.get(k), int) and not isinstance(data.get(k), bool)
            },
        )
    elif action == "seeding":
        engine.set_seeding_rules(
            ident, ratio=_number(data.get("ratio"), "ratio"), minutes=_number(data.get("minutes"), "minutes", True)
        )
    elif action == "files":
        priorities = data.get("priorities")
        if not isinstance(priorities, dict) or not priorities:
            raise TorrentError('"priorities" must be an object like {"0": "skip", "1": "high"}')
        engine.set_file_priorities(ident, dict(priorities))
    elif action == "trackers":
        mode = data.get("mode", "add")
        urls = data.get("urls")
        if not isinstance(urls, list) or not all(isinstance(u, str) for u in urls):
            raise TorrentError('"urls" must be a list of tracker addresses')
        {"add": engine.add_trackers, "remove": engine.remove_trackers, "replace": engine.set_trackers}.get(
            mode, lambda *_: (_ for _ in ()).throw(TorrentError("mode must be add, remove or replace"))
        )(ident, urls)
    elif action == "peer":
        engine.add_peer(ident, str(data.get("host", "")), _number(data.get("port"), "port", True) or 0)
    elif action == "web-seed":
        engine.add_web_seed(ident, str(data.get("url", "")))
    elif action == "move":
        path = data.get("path")
        if not isinstance(path, str) or not path.strip():
            raise TorrentError('"path" must be the folder to move the files to')
        engine.move_storage(ident, path)
    elif action == "queue":
        engine.queue_move(ident, str(data.get("where", "")))
    elif action == "magnet":
        return {"magnet": engine.magnet_uri(ident)}
    else:
        raise TorrentError(f"Unknown torrent action: {action}")
    return None
