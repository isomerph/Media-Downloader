"""Builds a DownloadJob for a bare URL from the saved options panel.

Shared by the headless CLI and the local API, so a download started from a script behaves exactly
like one started from the window: format / container / subtitles / SponsorBlock / proxy / headers /
cookies all come from the panel."""
from pathlib import Path

from core.direct_worker import DIRECT_KIND
from core.download_job import DownloadJob
from core.link_router import DIRECT, classify_url, direct_filename


def build_direct_job(panel, folder, retry_policy: dict, url: str, website: str = "CLI"):
    """A plain-file job for the direct engine. Only headers that are safe to keep in the queue file."""
    from core.utils import parse_custom_headers
    headers = {}
    user_agent = panel.user_agent()
    if user_agent:
        headers["User-Agent"] = user_agent
    referer = panel.referer()
    if referer:
        headers["Referer"] = referer
    for key, value in parse_custom_headers(panel.custom_headers()).items():
        if key.lower() not in ("cookie", "authorization"):
            headers[key] = value
    spin = getattr(panel, "aria2c_connections_spin", None)
    options = {
        "_job_kind": DIRECT_KIND,
        "direct_folder": str(folder),
        "direct_connections": int(spin.value()) if spin is not None else 8,
        "direct_headers": headers,
        "direct_sha256": "",
    }
    return DownloadJob(url=url, options=options, title=direct_filename(url), folder=str(folder),
                       website=website, retry_policy=retry_policy)


def build_download_job(panel, folder, base_outtmpl: str, retry_policy: dict, url: str, website: str = "CLI"):
    if classify_url(url) == DIRECT:
        return build_direct_job(panel, folder, retry_policy, url, website)
    from core.utils import (
        resolve_optional_ydl_extras,
        build_aria2c_ydl_options,
        parse_custom_headers,
    )
    options = {
        **resolve_optional_ydl_extras(),
        "outtmpl": str(Path(folder) / base_outtmpl),
        "noplaylist": True,
        "quiet": True, "no_warnings": True,
        "retries": 0, "fragment_retries": 0, "extractor_retries": 0,
        "socket_timeout": 30,
        "continuedl": retry_policy["resume_partial_downloads"],
        "concurrent_fragment_downloads":
            panel.concurrent_fragment_downloads(),
        "http_chunk_size": 10 * 1024 * 1024,
    }
    # Per-site request pacing (PART 2).
    min_ms = panel.min_request_interval_ms()
    max_ms = panel.max_request_interval_ms()
    if min_ms > 0:
        options["sleep_interval"] = min_ms / 1000.0
        if max_ms >= min_ms:
            options["max_sleep_interval"] = max_ms / 1000.0
    # Format / container / audio / subtitles / thumbnail /
    # metadata / SponsorBlock / clip / chapter split all come from
    # this one call — it is the CLI's equivalent of the GUI's
    # _build_download_options media step.
    options.update(panel.build_media_options(
        panel.preferred_quality(),
        audio_formats=None,
        format_selector_override=None,
    ))
    if panel.download_archive_enabled() and panel.download_archive_path():
        options["download_archive"] = panel.download_archive_path()
    aria2c_opts = build_aria2c_ydl_options(
        panel.aria2c_enabled(), panel.aria2c_connections(),
    )
    if aria2c_opts:
        options.update(aria2c_opts)
    # Network: proxy, UA, referer, custom headers, force-IP,
    # source-address, cookies — all mirror _build_base_options so a
    # CLI download behaves identically to a GUI one.
    proxy = panel.proxy()
    if proxy:
        options["proxy"] = proxy
    user_agent = panel.user_agent()
    if user_agent:
        options.setdefault("http_headers", {})["User-Agent"] = user_agent
    referer = panel.referer()
    if referer:
        options.setdefault("http_headers", {})["Referer"] = referer
    custom_headers = parse_custom_headers(panel.custom_headers())
    if custom_headers:
        options.setdefault("http_headers", {}).update(custom_headers)
    force_ip = panel.force_ip_mode()
    if force_ip == "ipv4":
        options["force_ipv4"] = True
    elif force_ip == "ipv6":
        options["force_ipv6"] = True
    src = panel.source_address()
    if src:
        options["source_address"] = src
    options.update(panel.cookie_ydl_options())

    return DownloadJob(
        url=url, options=options, title=url, folder=str(folder),
        website=website,
        retry_policy=retry_policy,
    )
