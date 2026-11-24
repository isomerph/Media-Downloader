"""Hand a second launch over to the copy that is already running.

Clicking a magnet link or a .torrent file starts a new process. Only one copy may use the queue, so the new one
sends its arguments here and exits; the running window adds them. Local socket only, nothing leaves the computer.
"""
from __future__ import annotations

import hashlib
import json
from typing import List, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

MAX_MESSAGE = 256 * 1024
RAISE = "--raise"          # sent when the second launch has nothing to add: just bring the window forward


def socket_name(data_dir: str) -> str:
    """One name per data folder, so a portable copy and an installed copy do not talk to each other."""
    return "mdu-" + hashlib.sha1(str(data_dir).encode("utf-8", "replace")).hexdigest()[:16]


class InstanceServer(QObject):
    """Listens for arguments from later launches. ``received`` carries the argument list."""

    received = Signal(list)

    def __init__(self, name: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(name)               # a stale socket file from a crash
        self.listening = self._server.listen(name)
        self._server.newConnection.connect(self._on_connection)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock: QLocalSocket) -> None:
        # A message can arrive in several pieces: keep what came and parse once it is complete JSON.
        data = bytes(sock.property("mdu_buffer") or b"") + bytes(sock.readAll())
        if len(data) > MAX_MESSAGE:
            sock.disconnectFromServer()
            return
        try:
            args = json.loads(data.decode("utf-8"))
        except UnicodeDecodeError:
            args = None
        except ValueError:
            sock.setProperty("mdu_buffer", data)       # probably unfinished; wait for the rest
            return
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            sock.write(b"ok")                     # answer first: the handler may open a dialog and block for a while
            sock.flush()                          # the sender closes the connection once it has read the answer
            self.received.emit(args)
            return
        sock.disconnectFromServer()

    def close(self) -> None:
        self._server.close()


def send_to_running(name: str, args: List[str], timeout_ms: int = 1500) -> bool:
    """True when a running copy accepted the arguments."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(json.dumps(list(args) or [RAISE]).encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    ok = sock.waitForReadyRead(timeout_ms) and bytes(sock.readAll()) == b"ok"
    sock.disconnectFromServer()
    return ok
