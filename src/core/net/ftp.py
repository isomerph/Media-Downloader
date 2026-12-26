"""FTP and FTPS downloads for the direct engine (Qt-free).

One control connection per file, passive mode, resume from the ``.part`` file with ``REST``, the same
progress, speed limit, cancel and checksum behaviour as the HTTP engine. FTPS is explicit TLS (``ftps://``,
port 21, ``AUTH TLS``). SFTP is not supported (it needs an SSH library).
"""

from __future__ import annotations

import ftplib
import hashlib
import os
import ssl
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from core.downloads.direct_download import claim_output, release_output
from core.downloads.services import (
    PART_SUFFIX,
    Cancelled,
    DownloadError,
    Result,
    _RateLimiter,
    claim_free_file,
    release_free_file,
    safe_filename,
)
from core.system import suppressed

FTP_SCHEMES = ("ftp", "ftps")
BLOCK = 64 * 1024


def is_ftp_url(url: str) -> bool:
    try:
        return urlsplit((url or "").strip()).scheme.lower() in FTP_SCHEMES
    except ValueError:
        return False


def split_ftp_url(url: str) -> dict:
    """host, port, path, file name and the login for an ftp(s) address."""
    from core.net.logins import login_for, strip_url_credentials

    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise DownloadError(f"Not a valid FTP address: {exc}") from None
    if parts.scheme.lower() not in FTP_SCHEMES or not parts.hostname:
        raise DownloadError("Not an FTP address")
    path = unquote(parts.path or "")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise DownloadError("This FTP address contains control characters")  # %0d%0a would end the command
    name = path.rsplit("/", 1)[-1]
    if not name:
        raise DownloadError("This FTP address is a folder, not a file")
    login = login_for(url)
    user, password = login if login else ("anonymous", "anonymous@")
    return {
        "tls": parts.scheme.lower() == "ftps",
        "host": parts.hostname,
        "port": port or 21,
        "path": path,
        "name": safe_filename(name),
        "user": user,
        "password": password,
        "clean": strip_url_credentials(url),
    }


class FtpDownloader:
    def __init__(
        self,
        url: str,
        folder,
        filename: str | None = None,
        timeout: float = 20.0,
        retries: int = 5,
        speed_limit: int = 0,
        progress: Callable[[dict], None] | None = None,
        cancel=None,
        expected_sha256: str = "",
        backoff: float = 1.0,
        policy: Any = None,
        overwrite: bool = False,
        expected_hash: str = "",
        **_ignored,
    ):
        import threading

        self.info = split_ftp_url(url)
        if policy is not None and getattr(policy, "proxy", None):
            raise DownloadError("FTP cannot use the proxy setting. Turn the proxy off for this download.")
        self.folder = Path(folder)
        self.filename = safe_filename(filename) if filename else self.info["name"]
        self.timeout, self.retries, self.backoff = timeout, max(0, int(retries)), backoff
        self.limiter = _RateLimiter(speed_limit)
        self.progress, self.cancel = progress, cancel or threading.Event()
        self.expected_sha256 = (expected_sha256 or "").lower().strip()
        self.expected_hash = (expected_hash or "").lower().strip()  # "sha1:<hex>", "sha512:<hex>" or "md5:<hex>"
        self.overwrite = overwrite
        self._restarted = False
        self._downloaded = 0
        self._marks: list = []

    # -- connection ---------------------------------------------------------------------------------------------
    def _connect(self) -> ftplib.FTP:
        info = self.info
        ftp: ftplib.FTP
        if info["tls"]:
            ftp = ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=self.timeout)  # noqa: S321 (FTPS)
        else:
            ftp = ftplib.FTP(timeout=self.timeout)  # noqa: S321 (the link is an ftp:// one; the user chose plain FTP)
        try:
            ftp.connect(info["host"], info["port"])
            ftp.login(info["user"], info["password"])
            if info["tls"]:
                ftp.prot_p()  # type: ignore[attr-defined]
            ftp.set_pasv(True)
            ftp.voidcmd("TYPE I")
        except ssl.SSLCertVerificationError as exc:
            self._close(ftp)
            raise DownloadError(
                f"The server's security certificate could not be verified, so nothing was sent: "
                f"{exc.verify_message or exc}"
            ) from exc
        except ftplib.error_perm as exc:
            self._close(ftp)
            raise DownloadError(f"The FTP server refused the login: {exc}") from exc
        except (OSError, ftplib.Error, ssl.SSLError) as exc:
            self._close(ftp)
            raise exc
        return ftp

    @staticmethod
    def _close(ftp) -> None:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            try:
                ftp.close()
            except Exception:  # noqa: BLE001
                suppressed.note()

    def _report(self, state: str, started: float, total: int | None) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        self._marks = [(t, b) for t, b in self._marks if now - t <= 3.0] + [(now, self._downloaded)]
        t0, b0 = self._marks[0]
        speed = (self._downloaded - b0) / (now - t0) if now > t0 else 0.0
        eta = int((total - self._downloaded) / speed) if total and speed > 1 else None
        try:
            self.progress(
                {
                    "state": state,
                    "downloaded": self._downloaded,
                    "total": total,
                    "speed": speed,
                    "eta": eta,
                    "connections": 1,
                }
            )
        except Exception:  # noqa: BLE001
            suppressed.note()

    # -- run ----------------------------------------------------------------------------------------------------
    def run(self) -> Result:
        self._claimed: Path | None = None
        try:
            return self._run()
        finally:
            release_output(self._claimed)

    def _run(self) -> Result:
        self.folder.mkdir(parents=True, exist_ok=True)
        # A part file from an earlier run of this same name is resumed; a name that is finished on the disk or held
        # by another running download gets a number (a stale .part beside a finished file must not decide that).
        final = self._claimed = claim_output(self.folder / self.filename, self.overwrite)
        part = final.with_name(final.name + PART_SUFFIX)
        started = time.monotonic()
        attempt, total, resumed = 0, None, False
        while True:
            if self.cancel.is_set():
                raise Cancelled("Download cancelled")
            ftp = None
            try:
                ftp = self._connect()
                try:
                    total = ftp.size(self.info["path"])
                except (ftplib.Error, ValueError):
                    total = None
                have = part.stat().st_size if part.exists() else 0
                if total is not None and have > total:
                    have = 0
                if have and total is not None and have == total:
                    self._downloaded = have
                    break
                self._downloaded = have
                resumed = resumed or have > 0
                self._restarted = False
                self._transfer(ftp, part, have, total, started)
                if self._restarted:
                    resumed = False  # the server would not resume; everything came again
                if total is not None and part.stat().st_size < total:
                    raise EOFError("The server ended the transfer early")  # retried: the part file is resumed
                break
            except Cancelled:
                raise
            except ftplib.error_perm as exc:
                text = str(exc)
                if text.startswith(("550", "553")):
                    raise DownloadError(f"The file is not on the FTP server or cannot be read: {text}") from exc
                raise DownloadError(f"The FTP server said: {text}") from exc
            except (TimeoutError, OSError, EOFError, ftplib.Error, ssl.SSLError) as exc:
                attempt += 1
                if attempt > self.retries:
                    raise DownloadError(f"The FTP connection failed: {exc}") from exc
                self._sleep(min(30.0, self.backoff * 2 ** (attempt - 1)))
            finally:
                if ftp is not None:
                    self._close(ftp)
        size = part.stat().st_size
        if total is not None and size != total:
            raise DownloadError(f"Size mismatch: got {size} bytes, expected {total}")
        algo, _, wanted = self.expected_hash.partition(":")
        extra = hashlib.new(algo) if wanted and algo in ("sha1", "sha256", "sha384", "sha512", "md5") else None
        digest = hashlib.sha256()
        with open(part, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(block)
                if extra is not None:
                    extra.update(block)
        hexdigest = digest.hexdigest()
        if (self.expected_sha256 and hexdigest != self.expected_sha256) or (
            extra is not None and extra.hexdigest() != wanted
        ):
            part.unlink(missing_ok=True)
            raise DownloadError("Checksum mismatch: the file is damaged or was changed")
        claimed = None
        if final.exists() and not self.overwrite:
            final = claimed = claim_free_file(final)  # a file of this name appeared while we were downloading
        try:
            os.replace(part, final)
        except OSError:
            if claimed is not None:
                release_free_file(claimed)
            raise
        self._report("done", started, total or size)
        return Result(final, size, hexdigest, resumed, 1)

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancel.is_set():
                raise Cancelled("Download cancelled")
            time.sleep(0.05)

    def _transfer(self, ftp: ftplib.FTP, part: Path, have: int, total: int | None, started: float) -> None:
        last = 0.0
        with open(part, "ab" if have else "wb") as out:

            def on_block(block: bytes) -> None:
                nonlocal last
                if self.cancel.is_set():
                    raise Cancelled("Download cancelled")
                try:
                    out.write(block)
                except OSError as exc:  # not a network problem: retrying cannot help
                    raise DownloadError(
                        f"Could not write the file ({exc.strerror or exc}). Check the free space and the folder."
                    ) from exc
                self._downloaded += len(block)
                self.limiter.wait(len(block), self.cancel)
                now = time.monotonic()
                if now - last >= 0.25:
                    last = now
                    self._report("downloading", started, total)

            try:
                ftp.retrbinary(f"RETR {self.info['path']}", on_block, blocksize=BLOCK, rest=have or None)
            except ftplib.error_perm as exc:
                if str(exc).startswith(("500", "501", "502", "504")) and have:  # REST refused: start over
                    out.truncate(0)
                    out.seek(0)
                    self._downloaded = 0
                    self._restarted = True
                    ftp.retrbinary(f"RETR {self.info['path']}", on_block, blocksize=BLOCK)
                else:
                    raise
