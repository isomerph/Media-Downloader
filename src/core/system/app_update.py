"""Checking for, downloading and applying application updates and backups (split out of core.utils)."""

import os
import platform
import re
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from core.base import (
    APP_UPDATE_REPO,
    app_update_repo_is_placeholder,
)

# ============================================================================
# utils - Pure utility functions - formatting, validation, yt-dlp helpers.
# ============================================================================

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|ftps?://|www\.)[^\s<>\"{}]+", re.IGNORECASE)


import core.utils as _utils  # read at call time: core.utils imports this module
from core.system import release_signature as _rs

# Prerelease rank per PEP 440-ish ordering, extended to cover the tags
# release managers actually use: alpha < beta < rc < final. A final
# release sorts strictly above every prerelease of the same core, which
# is what lets "1.2.3-beta2" -> "1.2.3" register as an upgrade.
_PRERELEASE_RANK = {
    "alpha": 1,
    "a": 1,
    "beta": 2,
    "b": 2,
    "rc": 3,
    "pre": 3,
    "preview": 3,
}


_FINAL_RANK = 4


def parse_version(v: str) -> tuple:
    """Version tuple suitable for numeric comparison.

    Core dotted-integer parts (leading "v" stripped, leading zeros
    dropped, non-numeric chunks int()-ed to 0) are followed by a
    two-element prerelease marker: ``(rank, ordinal)``. Rank is 4 for
    a final release, 1/2/3 for alpha/beta/rc, so:

        1.2.3-alpha1 < 1.2.3-beta1 < 1.2.3-beta2 < 1.2.3-rc1 < 1.2.3

    The previous version dropped the "-beta1" suffix entirely, so all
    four of those tuples collapsed to (1,2,3) and the update check
    couldn't see a beta-to-final upgrade. Leading zeros are still
    normalised, so "2026.08.19" and "2026.8.19" compare equal - which
    is what makes calendar-style tags work.

    An unrecognized prerelease tag falls into rank 1 (alpha tier),
    which is the safe direction: a version we can't reason about
    ranks below a final release of the same core, so the update is
    offered rather than suppressed."""
    v = (v or "").lstrip("vV")
    if not v:
        # Empty / scheme-stripped-to-nothing: sort below every real
        # version. Without this early return, core.split(".") on ""
        # produces [""], the loop appends a single 0, and the function
        # falls into the "final release" branch and returns (0, 4, 0)
        # - which actually sorts *above* any real multi-component
        # version like (0, 0, 1, 4, 0). The old `if not parts: return
        # (0,)` guard was dead code because parts was never empty.
        return (0,)
    core, _sep, pre = v.partition("-")
    parts = []
    for chunk in core.split("."):
        m = re.match(r"\d+", chunk)
        parts.append(int(m.group()) if m else 0)
    if not parts:
        return (0,)
    if not pre:
        return tuple(parts) + (_FINAL_RANK, 0)
    if pre[0].isascii() and pre[0].isdigit():  # "1.2.3-1": a packaging revision, not a prerelease
        m = re.match(r"\d+", pre)
        return tuple(parts) + (_FINAL_RANK, int(m.group() if m else 0))
    pre = pre.lower()
    m = re.match(r"([a-z]+)\.?(\d*)", pre)
    kind = m.group(1) if m else ""
    num_text = m.group(2) if m else ""
    rank = _PRERELEASE_RANK.get(kind, 1)
    try:
        ordinal = int(num_text) if num_text else 0
    except ValueError:
        ordinal = 0
    return tuple(parts) + (rank, ordinal)


def app_update_repo_configured() -> bool:
    """False while APP_UPDATE_REPO is still a placeholder - lets callers
    (update_checker's startup check, in-app update menu) skip hitting
    GitHub's API against a repo that doesn't exist instead of silently
    404ing.

    Delegates to constants.app_update_repo_is_placeholder() so the
    definition of "placeholder" lives next to the constant itself (H16).

    The previous version kept a second, hard-coded copy of the
    placeholder string here (``_PLACEHOLDER_APP_UPDATE_REPO =
    "yourusername/media-downloader-ultra"``) and did a bare ``!=``
    against it. Any trivial edit to constants.APP_UPDATE_REPO -
    different username, casing change, trailing slash - would silently
    stop matching, and the app would begin hitting a nonexistent repo
    on every check with no visible error. That's now impossible: the
    two files can't disagree because there's only one definition."""
    return not app_update_repo_is_placeholder()


def check_app_update(current_version: str, channel: str, repo: str | None = None, proxy: str = "") -> dict:
    """Check APP_UPDATE_REPO's GitHub releases for a newer version.

    Returns a *typed* result so the three distinct outcomes can't be
    collapsed into one, which is what the previous version did by
    returning None for both "nothing newer" and every failure:

        {"status": "update_available", "release": {...}}
            release is the same dict this function used to return:
            {version, tag, notes, html_url, asset_url, expected_sha256,
             prerelease}

        {"status": "up_to_date"}
            The API was reachable and no release is newer than
            current_version on the chosen channel.

        {"status": "error", "error": "<human-readable message>"}
            The check couldn't be completed - network, HTTP, or a
            malformed API response. Callers should surface this rather
            than pretending the version is current (M4).

    Version comparison is numeric (parse_version, dots to int tuples),
    not string equality, so a channel whose latest tag is "2026.8.19"
    is not considered newer than a locally installed "2026.08.19", and
    a release tagged "2026.09.0" is not offered as a downgrade from
    "2026.10.1".

    Meant to run on a background thread (it blocks on network I/O) -
    see update_checker.UpdateCheckMixin._check_app_update, which wraps
    this in run_in_background(). Callers should gate this on
    app_update_repo_configured() - a placeholder repo will 404 and
    come back as {"status": "error"}."""
    import json

    url = f"https://api.github.com/repos/{repo or APP_UPDATE_REPO}/releases"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            # GitHub's API 403s requests with no User-Agent at all.
            "User-Agent": "media-downloader-ultra-update-check",
        },
    )
    try:
        opener = _utils.build_proxy_opener(proxy)
        with opener.open(req, timeout=10) as resp:
            releases = json.load(resp)
    except urllib.error.HTTPError as e:
        # HTTPError is a subclass of URLError, so it must be caught
        # first to preserve the status code in the message.
        reason = getattr(e, "reason", None) or "no reason given"
        e.close()
        return {"status": "error", "error": f"GitHub API returned HTTP {e.code}: {reason}"}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"status": "error", "error": _utils.clean_error_text(str(e))}
    except ValueError as e:
        return {"status": "error", "error": f"Couldn't parse GitHub API response: {e}"}
    except Exception as e:  # noqa: BLE001
        # Catch-all so a bug in a future proxy handler (or a
        # monkeypatched opener in tests) can't escape. The caller is a
        # background thread; anything raised here would vanish
        # silently and leave the UI showing a stale "checking…".
        return {
            "status": "error",
            "error": f"Unexpected error during update check: {_utils.clean_error_text(str(e))}",
        }

    if not isinstance(releases, list):
        return {"status": "error", "error": "Unexpected response shape from GitHub API."}

    include_prerelease = channel == "Beta"
    current = parse_version(current_version)

    # Collect every candidate first, then pick the highest. The GitHub
    # API returns releases sorted by publish date, not by tag version,
    # so "first one newer than current" could pick an older release if
    # two were published out of tag order - e.g. a hotfix for an old
    # line published after a new major. The comparison uses the same
    # parse_version tuple as the per-release gate, so prereleases are
    # ranked correctly against finals and each other.
    candidates = []
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        if rel.get("prerelease") and not include_prerelease:
            continue
        tag = rel.get("tag_name", "")
        version = parse_version(tag)
        if version <= current:
            continue
        candidates.append((version, tag, rel))

    if not candidates:
        return {"status": "up_to_date"}

    candidates.sort(key=lambda item: item[0], reverse=True)

    # Iterate highest-version first. A release whose asset list has
    # nothing for this platform is skipped, so a higher-version
    # release published for a different OS doesn't hide a usable
    # update on an earlier release.
    for _version, tag, rel in candidates:
        assets = rel.get("assets", []) or []
        # Platform-aware pick, not "first .zip" — see
        # _pick_release_asset's docstring.
        chosen_asset = _pick_release_asset(assets)
        if chosen_asset is None:
            # This release doesn't publish a bundle for our platform.
            continue

        asset_url = chosen_asset.get("browser_download_url")
        asset_name = str(chosen_asset.get("name", ""))

        expected_sha256 = None
        signature = "unsigned"
        if asset_url and _is_trusted_release_host(asset_url):
            try:
                expected_sha256, signature = _release_checksum(
                    assets, asset_name, tag, repo or APP_UPDATE_REPO, version=_version, proxy=proxy
                )
            except _rs.SignatureError as error:
                return {
                    "status": "error",
                    "error": (
                        f"The {tag} release's signature could not be verified ({error}), so it was not installed."
                    ),
                }
            except Exception as error:  # noqa: BLE001
                return {
                    "status": "error",
                    "error": f"Couldn't fetch the release's checksums: {_utils.clean_error_text(str(error))}",
                }

        if asset_url and expected_sha256 is None:
            return {
                "status": "error",
                "error": (
                    f"The latest {channel} release doesn't publish checksums "
                    "(SHA256SUMS), so the download "
                    "cannot be verified and was not installed. Wait for "
                    "a release that includes them."
                ),
            }

        return {
            "status": "update_available",
            "release": {
                "version": tag.lstrip("vV") or tag,
                "tag": tag,
                "notes": rel.get("body", "") or "",
                "html_url": rel.get("html_url", ""),
                "asset_url": asset_url,
                "expected_sha256": expected_sha256,
                "signature": signature,
                "prerelease": bool(rel.get("prerelease")),
            },
        }

    # No candidate had a usable asset for this platform.
    return {"status": "up_to_date"}


# Filename fragments that identify a release asset as targeting a
# specific platform. Matched case-insensitively against the asset
# name. Kept short on purpose: this is a best-effort heuristic over
# packagers' naming, not a parser, and a packager who uses none of
# these still gets a hit via the "no known platform tag = generic"
# fallback in _pick_release_asset.
_PLATFORM_ASSET_TAGS = {
    "windows": ("windows", "win64", "win32", "win-", "-win."),
    "darwin": ("macos", "osx", "darwin", "-mac", "apple"),
    "linux": ("linux", "-lin"),
}


def platform_asset_tag() -> str:
    """Key of _PLATFORM_ASSET_TAGS that applies to the current
    platform, or "" for a system we don't have tags for."""
    system = platform.system()
    if system == "Windows":
        return "windows"
    if system == "Darwin":
        return "darwin"
    if system == "Linux":
        return "linux"
    return ""


def _pick_release_asset(assets: list, tag: str | None = None) -> dict | None:
    """Choose the platform-appropriate .zip from a release's asset list.

    Preference order:
      1. A .zip whose name contains the current platform's tag
         (e.g. "windows" on Windows).
      2. A .zip that contains no known platform tag at all - a
         generic name like "myapp-1.2.3.zip" that's presumably the
         right binary for whatever platform the user is on.
      3. None.

    Assets naming a *different* platform are skipped outright. The
    old code picked the first `.zip` in API order, which meant a
    repo publishing several per-platform bundles could hand a Mac
    user the Windows installer if GitHub happened to list it
    first; installing it would replace their app with a binary
    that won't run. Worse, it did so silently - the update looked
    successful.

    `tag` overrides the auto-detected platform (used by tests)."""
    if tag is None:
        tag = platform_asset_tag()
    own_fragments = _PLATFORM_ASSET_TAGS.get(tag, ())
    other_fragments = tuple(
        fragment for other_tag, fragments in _PLATFORM_ASSET_TAGS.items() if other_tag != tag for fragment in fragments
    )

    zips = [
        asset for asset in assets if isinstance(asset, dict) and str(asset.get("name", "")).lower().endswith(".zip")
    ]

    def name_of(asset: dict) -> str:
        return str(asset.get("name", "")).lower()

    # Pass 1: platform-specific match. The portable copy is for people who keep it in a folder of their own; the
    # updater replaces the installed program, so it takes the regular package first.
    own = [asset for asset in zips if any(fragment in name_of(asset) for fragment in own_fragments)]
    for asset in own:
        if "portable" not in name_of(asset):
            return asset
    if own:
        return own[0]

    # Pass 2: generic - nothing tells us it's for another platform.
    for asset in zips:
        if not any(fragment in name_of(asset) for fragment in other_fragments):
            return asset

    return None


# Self-update downloads are only ever trusted from GitHub's own release
# hosts - never from an arbitrary URL, even one that superficially looks
# like a GitHub link (e.g. "github.com.evil.example"). Matched by exact
# host or as a subdomain of one of these, never by substring.
_TRUSTED_UPDATE_HOSTS = ("github.com", "githubusercontent.com")


def _is_trusted_release_host(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _TRUSTED_UPDATE_HOSTS)


def _fetch_small(url: str, proxy: str = "") -> bytes:
    """A small release file (checksums, signature). Raises on any failure; refuses anything over 1 MB."""
    req = urllib.request.Request(url, headers={"User-Agent": "media-downloader-ultra-update-check"})
    with _utils.build_proxy_opener(proxy).open(req, timeout=10) as resp:
        data = resp.read(_rs.MAX_BYTES + 1)
    if len(data) > _rs.MAX_BYTES:
        raise ValueError("file is larger than expected")
    return data


def _asset_url(assets: list, name: str) -> str | None:
    url = next((a.get("browser_download_url") for a in assets if isinstance(a, dict) and a.get("name") == name), None)
    return url if url and _is_trusted_release_host(url) else None


def _release_checksum(
    assets: list, asset_name: str, tag: str, repo: str, version: tuple, proxy: str = ""
) -> tuple[str | None, str]:
    """``(sha256 for asset_name, "verified" | "unsigned")``. The hash is None when the release publishes none.

    Releases from FIRST_SIGNED_RELEASE on must carry SHA256SUMS plus its Sigstore signature; the signature is checked
    before the hash is believed. Older releases fall back to SHA256SUMS or an ``<asset>.sha256`` file, unsigned.
    Raises SignatureError when a signature is required and missing, or present and wrong."""
    sums_url = _asset_url(assets, _rs.SUMS_NAME)
    bundle_url = _asset_url(assets, _rs.BUNDLE_NAME)
    must_sign = _rs.requires_signature(version)
    if sums_url:
        sums = _fetch_small(sums_url, proxy)
        digest = _rs.parse_sha256sums(sums.decode("utf-8", errors="replace")).get(asset_name)
        if bundle_url and must_sign:
            _rs.verify_sums_signature(sums, _fetch_small(bundle_url, proxy), repo, tag)
            return digest, "verified"
        if must_sign:
            raise _rs.SignatureError("this release has no signature file")
        return digest, "unsigned"
    if must_sign:
        raise _rs.SignatureError("this release has no signed checksum file")
    sidecar = _asset_url(assets, f"{asset_name}.sha256")
    if sidecar:
        return _fetch_checksum(sidecar, asset_name, proxy=proxy), "unsigned"
    return None, "unsigned"


def _fetch_checksum(checksum_url: str, asset_name: str, proxy: str = "") -> str | None:
    """Downloads a small "<asset>.sha256" sidecar file and extracts the
    hex digest from it. Tolerates both a bare hex digest and the
    "<hash>  <filename>" form sha256sum(1) produces.

    Returns the lowercase hex digest on success.

    Returns None only for the *expected* absence of a sidecar:
      * HTTP 404 - the release didn't publish one.
      * A body that doesn't contain a valid 64-character hex digest -
        the file exists but is empty or malformed.

    Raises for a real failure to fetch (network error, HTTP 5xx,
    proxy failure). The previous "return None on every error" was
    the bug this fix exists to close: a transient network blip on
    the checksum fetch silently downgraded a verified update to an
    unverified one, and callers had no way to tell "no sidecar
    published" apart from "couldn't reach GitHub to check."

    `proxy` routes the fetch through the user's configured proxy, so a
    corporate-network user whose only route to GitHub is the proxy
    doesn't see the checksum silently go missing and thereby disable
    the integrity check without realising it."""

    req = urllib.request.Request(
        checksum_url,
        headers={"User-Agent": "media-downloader-ultra-update-check"},
    )
    opener = _utils.build_proxy_opener(proxy)
    try:
        with opener.open(req, timeout=10) as resp:
            raw = resp.read(4096)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            error.close()
            return None  # sidecar not published - expected absence
        # Any other HTTP status is a real failure to check; bubble it
        # up so the caller can decide (Stable will refuse to install,
        # Beta will warn and proceed).
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        # Network failure while fetching a checksum that the API says
        # exists. Do not silently return None.
        raise

    try:
        text = raw.decode("utf-8", errors="replace")
    except UnicodeDecodeError:
        return None  # unreadable body; treat as malformed

    first_token = text.strip().split()[0] if text.strip() else ""
    if re.fullmatch(r"[0-9a-fA-F]{64}", first_token):
        return first_token.lower()
    return None


def download_and_apply_app_update(
    asset_url: str, app_dir: str, expected_sha256: str | None = None, proxy: str = ""
) -> tuple[bool, str]:
    """Downloads a release .zip and extracts it over app_dir, after
    backing up every file it's about to overwrite into a timestamped
    backups/ folder (so a bad update can be manually rolled back).
    Meant to run on a background thread. Returns (ok, message).

    This only overwrites files present in the zip; it never deletes
    files that aren't in the update, and it refuses to extract anything
    that would land outside app_dir (zip-slip guard).

    SECURITY: this function overwrites the app's own files based on a
    URL fetched from a network response - treat it as a supply-chain
    edge, not a routine download:
      - asset_url is only ever followed if it resolves to a GitHub
        release host (see _is_trusted_release_host); anything else is
        refused before a single byte is requested, so a compromised or
        malformed API response can't redirect this into fetching (and
        then running) an arbitrary payload from an arbitrary host.
      - when the release published a "<asset>.sha256" sidecar
        (expected_sha256, from check_app_update), the downloaded bytes
        are hashed and compared before anything is extracted - a
        mismatch aborts with no files touched. If the release didn't
        publish one, the update still proceeds (there's no signature
        scheme to fall back on here), but callers should make sure the
        person sees that integrity couldn't be verified before they
        confirm the install (update_checker._offer_app_update does this).
            `proxy` routes the download and any integrity check through the
        user's configured proxy. Note that both the zip and its sidecar
        checksum travel through the same connection, so a malicious proxy
        could in principle serve matching substitutes for both - the
        checksum catches a compromised GitHub/asset, not a compromised
        proxy. The user who configured the proxy is the one who decided
        to trust it; refusing to use it here would break every corporate
        network where it's the only route to GitHub.
    """
    import hashlib
    import tempfile
    import time
    import zipfile

    if not _is_trusted_release_host(asset_url):
        return False, "Refused to download update: asset URL is not a recognized GitHub release host."

    # Stream to a temp file, hashing as bytes arrive, rather than
    # resp.read() into memory and hashing afterwards. Three reasons:
    #
    #   * Memory: a 200 MB asset used to be held in full twice (the
    #     raw bytes plus the BytesIO copy), on top of whatever the
    #     extraction step was allocating. Streaming keeps the peak
    #     footprint flat regardless of asset size.
    #   * Size cap: the Content-Length header lets us refuse a
    #     too-large download before reading a single body byte, and
    #     the running total catches a server that lied about (or
    #     omitted) the header.
    #   * Integrity: hashing the stream as it lands means the
    #     checksum mismatch is detected after one pass, not two.
    tmp_path: Path | None = None
    try:
        opener = _utils.build_proxy_opener(proxy)
        with opener.open(asset_url, timeout=30) as resp:
            declared_size = resp.headers.get("Content-Length")
            if declared_size is not None:
                try:
                    declared_size = int(declared_size)
                except (TypeError, ValueError):
                    declared_size = None
            if declared_size is not None and declared_size > _MAX_UPDATE_BYTES:
                return False, (
                    f"Update asset is {declared_size} bytes, above the "
                    f"{_MAX_UPDATE_BYTES} byte cap. Refusing to download."
                )

            fd, tmp_name = tempfile.mkstemp(prefix="app_update_", suffix=".zip")
            tmp_path = Path(tmp_name)
            hasher = hashlib.sha256()
            total = 0
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_UPDATE_BYTES:
                        out.close()
                        tmp_path.unlink(missing_ok=True)
                        return False, (
                            f"Update asset exceeded the {_MAX_UPDATE_BYTES} "
                            "byte cap while downloading. Refusing to continue."
                        )
                    hasher.update(chunk)
                    out.write(chunk)
    except Exception as e:  # noqa: BLE001
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False, f"Download failed: {e}"

    if expected_sha256:
        actual = hasher.hexdigest()
        if actual.lower() != expected_sha256.lower():
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False, (
                "Update aborted: downloaded file's checksum doesn't match the "
                "release's published checksum. No files were changed."
            )

    app_dir_path = Path(app_dir).resolve()
    backup_dir = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S")
    # (dest, staged) pairs for files that couldn't be overwritten in
    # place because they were locked (e.g. the running executable or
    # entry script on Windows) - finished off by apply_pending_app_update()
    # on the next launch instead of failing the whole update.
    pending_renames: list = []

    try:
        with zipfile.ZipFile(tmp_path) as zf:
            names = zf.namelist()
            if len(names) > _MAX_UPDATE_MEMBERS or sum(i.file_size for i in zf.infolist()) > _MAX_UPDATE_UNPACKED_BYTES:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                return False, "Update aborted: the package unpacks to far more than expected. No files were changed."
            # Only consider well-formed entries when detecting the
            # release zip's top-level wrapper folder (if any) - an
            # escaping entry (../evil.py) has no common prefix with the
            # legitimate files, which would otherwise poison the prefix
            # detection for everything else and leave real files
            # un-stripped. The zip-slip guard below still independently
            # blocks any escaping entry regardless of this detection.
            safe_names = [n for n in names if not n.startswith("/") and ".." not in Path(n).parts]
            common_prefix = os.path.commonpath(safe_names) if len(safe_names) > 1 else ""
            if common_prefix and all(n.startswith(common_prefix + "/") or n == common_prefix for n in safe_names):
                strip_len = len(common_prefix) + 1
            else:
                strip_len = 0

            for name in names:
                if name.endswith("/"):
                    continue
                rel_name = name[strip_len:]
                if not rel_name:
                    continue
                dest = (app_dir_path / rel_name).resolve()
                if app_dir_path not in dest.parents and dest != app_dir_path:
                    continue  # zip-slip guard: skip anything escaping app_dir

                if dest.exists():
                    backup_target = backup_dir / rel_name
                    backup_target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest, backup_target)

                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with zf.open(name) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                    # Linux: preserve the executable bit from the zip
                    # entry's Unix mode. Without this, a frozen build's
                    # own ELF/binary loses +x and won't relaunch after
                    # the update. On Windows this is a no-op.
                    if platform.system() != "Windows":
                        _mode = zf.getinfo(name).external_attr >> 16
                        if _mode & 0o111:
                            try:
                                os.chmod(dest, _mode & 0o777)
                            except OSError:
                                pass
                except (PermissionError, OSError):
                    # File is locked (typically the running app's own
                    # executable/script). Stage the new content next to
                    # it and defer the actual replace to next startup
                    # rather than aborting the whole update here.
                    staged = dest.with_name(dest.name + ".update_staged")
                    with zf.open(name) as src, _open_private(staged) as out:
                        shutil.copyfileobj(src, out)
                    # R-Update: owner-only. Staged files are replacement
                    # binaries; they shouldn't be readable by other
                    # local users on a shared system, and if they're
                    # writeable by another user that user could replace
                    # the staged content before apply_pending_app_update
                    # runs at next startup - which would then install
                    # whatever they wrote over the app's own binary.
                    try:
                        os.chmod(staged, 0o600)
                    except OSError:
                        pass
                    pending_renames.append((str(dest), str(staged)))
    except Exception as e:  # noqa: BLE001
        # R-Update rollback: the exception fired mid-extraction, so the
        # app is now a mix of old and new files. Every file that was
        # already overwritten has a backup under backup_dir (created
        # before each overwrite above); copy each one back over its
        # target in app_dir_path, so the on-disk state matches the
        # state before this call started. Files that weren't
        # overwritten yet have no backup and are untouched.
        #
        # Rollback happens here, before the `finally` block deletes the
        # downloaded zip, because the copies come from backup_dir (not
        # from the zip). It runs synchronously on the caller's worker
        # thread.
        rollback_errors = []
        try:
            if backup_dir.exists():
                for backup_file in backup_dir.rglob("*"):
                    if not backup_file.is_file():
                        continue
                    try:
                        rel = backup_file.relative_to(backup_dir)
                        target = app_dir_path / rel
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(backup_file, target)
                    except OSError as rb_err:
                        rollback_errors.append(f"{backup_file}: {rb_err}")
        except OSError as rb_err:
            rollback_errors.append(f"backup walk: {rb_err}")

        note = ""
        if rollback_errors:
            note = (
                f" Rollback also failed for {len(rollback_errors)} file(s) "
                f"(first error: {rollback_errors[0]}). The app may be in a "
                f"partially-updated state - reinstall from the release page "
                f"if it won't run."
            )
        elif backup_dir.exists():
            note = " Attempted rollback from the backups folder."
        return False, (f"Update failed while applying files: {e}.{note}")
    finally:
        # The zip has been fully read into ZipFile's own structures
        # by the time the `with` exits; the temp file is now dead
        # weight. Remove it here so both the success and failure
        # paths clean up.
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    if pending_renames:
        try:
            _save_pending_update(app_dir_path, pending_renames)
        except OSError as e:
            return False, (
                f"Updated most files (backed up to {backup_dir}), but couldn't record "
                f"{len(pending_renames)} locked file(s) to finish replacing on restart: {e}"
            )
        names_text = ", ".join(Path(dest).name for dest, _ in pending_renames)
        return True, (
            f"Updated. Previous files backed up to {backup_dir}. "
            f"{len(pending_renames)} file(s) currently in use ({names_text}) will finish "
            "updating automatically the next time you start the app."
        )

    return True, f"Updated. Previous files backed up to {backup_dir}."


_PENDING_UPDATE_FILENAME = "_pending_update.json"


# Hard ceiling on a release asset, checked against both the
# server-declared Content-Length (before any bytes are read) and the
# running total while streaming. 500 MB is generous for a
# PyInstaller-bundled app; anything larger is either a mistake or a
# hostile response, and either way the right move is to refuse
# rather than let the download fill the disk.
_MAX_UPDATE_BYTES = 500 * 1024 * 1024


_MAX_UPDATE_UNPACKED_BYTES = 3 * 1024 * 1024 * 1024


_MAX_UPDATE_MEMBERS = 50_000


def _write_text_atomic(path: Path, text: str) -> None:
    """Write beside the target and swap it in, so a crash leaves the old file or the new one, never half."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _save_pending_update(app_dir_path: Path, pending_renames: list) -> None:
    """pending_renames: list of (dest_path_str, staged_path_str) pairs
    still waiting to be swapped in - see apply_pending_app_update()."""
    import json

    path = app_dir_path / _PENDING_UPDATE_FILENAME
    _write_text_atomic(path, json.dumps(pending_renames))
    # R-Update: owner-only. The file lists full paths under the
    # install directory; not credentials, but on a shared system
    # another user shouldn't be able to read the update history,
    # and more importantly shouldn't be able to *write* it - a
    # tampered marker file could point apply_pending_app_update at
    # an attacker-controlled staged path on next startup.
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _open_private(path: Path):
    """Create ``path`` for writing, readable and writable by this user only from the first byte (a file made with a
    plain ``open`` and ``chmod``-ed afterwards is briefly open to other users of a shared install folder)."""
    try:
        os.unlink(path)
    except OSError:
        pass
    return os.fdopen(os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def apply_pending_app_update(app_dir: str) -> None:
    """Finishes an app self-update that couldn't overwrite some files
    last run because they were locked (typically the running .exe or
    the main script itself, on Windows, where an open file can't be
    replaced in place). Call this once at startup, before anything else
    has a chance to open those same files.

    Safe to call even when there's nothing pending: it's a no-op if the
    marker file from download_and_apply_app_update() isn't present.
    """
    import json

    app_dir_path = Path(app_dir).resolve()
    marker = app_dir_path / _PENDING_UPDATE_FILENAME
    if not marker.exists():
        return

    try:
        pending = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marker.unlink(missing_ok=True)
        return

    if not isinstance(pending, list):
        marker.unlink(missing_ok=True)
        return
    still_pending = []
    for pair in pending:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
            continue
        dest_str, staged_str = pair
        try:
            dest, staged = Path(dest_str), Path(staged_str)
            inside = app_dir_path in dest.resolve().parents and app_dir_path in staged.resolve().parents
        except (TypeError, ValueError, OSError):
            continue
        if not inside:
            continue  # a tampered marker must not move files outside the app folder
        if not staged.exists():
            continue  # nothing left to apply for this one
        try:
            os.replace(staged, dest)
        except OSError:
            # Still locked (e.g. still running under this same file
            # name) - leave it queued for the next startup instead of
            # losing track of it.
            still_pending.append((dest_str, staged_str))

    if still_pending:
        _write_text_atomic(marker, json.dumps(still_pending))
    else:
        marker.unlink(missing_ok=True)


_BACKUP_NAME_RE = re.compile(r"\d{8}_\d{6}")


def list_app_backups(app_dir: str) -> list[dict]:
    """The copies kept by earlier updates (and earlier rollbacks), newest first.

    Each is ``{"name", "when", "files"}``; ``name`` is the folder under ``<app>/backups``."""
    root = Path(app_dir) / "backups"
    out: list[dict] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not (entry.is_dir() and _BACKUP_NAME_RE.fullmatch(entry.name)):
            continue
        count = sum(1 for f in entry.rglob("*") if f.is_file())
        if count:
            when = f"{entry.name[:4]}-{entry.name[4:6]}-{entry.name[6:8]} {entry.name[9:11]}:{entry.name[11:13]}"
            out.append({"name": entry.name, "when": when, "files": count})
    return sorted(out, key=lambda b: b["name"], reverse=True)


def restore_app_backup(app_dir: str, name: str) -> tuple[bool, str]:
    """Put the files of one backup back, so the app returns to the version it had before that update.

    The current copies are saved first as a new backup, so a rollback can itself be undone. A file that is in use
    (the running program on Windows) is staged and swapped in at the next start, exactly like an update."""
    import json

    if not _BACKUP_NAME_RE.fullmatch(name or ""):
        return False, "That is not a backup name."
    app_dir_path = Path(app_dir).resolve()
    source = app_dir_path / "backups" / name
    if not source.is_dir():
        return False, "That backup no longer exists."
    files = [f for f in source.rglob("*") if f.is_file()]
    if not files:
        return False, "That backup is empty."
    offset = 0
    safety = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S")
    while safety.exists():  # two restores in the same second must not share a folder
        offset += 1
        safety = app_dir_path / "backups" / time.strftime("%Y%m%d_%H%M%S", time.localtime(time.time() + offset))
    pending: list = []
    restored = 0
    try:
        for backup_file in files:
            rel = backup_file.relative_to(source)
            dest = (app_dir_path / rel).resolve()
            if app_dir_path not in dest.parents:
                continue  # never write outside the app folder
            if dest.exists():
                kept = safety / rel
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, kept)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(backup_file, dest)
            except OSError:
                staged = dest.with_name(dest.name + ".update_staged")
                with open(backup_file, "rb") as read_from, _open_private(staged) as write_to:
                    shutil.copyfileobj(read_from, write_to)
                try:
                    os.chmod(staged, 0o600)
                except OSError:
                    pass
                pending.append((str(dest), str(staged)))
            restored += 1
    except OSError as exc:
        return False, f"Restoring stopped: {exc}. The copy of your current files is in backups/{safety.name}."
    if pending:
        marker = app_dir_path / _PENDING_UPDATE_FILENAME
        try:
            existing = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = []
        _save_pending_update(app_dir_path, list(existing) + pending)
    note = " Restart the app to finish." if pending else " Restart the app to use it."
    return True, f"Restored {restored} file(s) from {name}.{note}"
