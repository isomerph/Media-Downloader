"""Write a user-requested file all-or-nothing.

An export that fails half way (disk full, the program stopped, a bug while formatting) must not leave a truncated file
in place of the old one. The text goes to a temporary file in the same folder and replaces the target only after the
whole write has succeeded; otherwise the temporary file is removed and any old file is left untouched."""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import IO


@contextlib.contextmanager
def atomic_open(path: str | os.PathLike[str], encoding: str = "utf-8", newline: str | None = None) -> Iterator[IO[str]]:
    target = Path(path)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as handle:
            yield handle
            handle.flush()
            with contextlib.suppress(OSError):
                os.fsync(handle.fileno())
        if target.exists():
            with contextlib.suppress(OSError):
                os.chmod(tmp_name, target.stat().st_mode & 0o777)
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp_name)
        raise
