"""Hand a second launch over to the copy that is already running.

Clicking a magnet link or a .torrent file starts a new process. Only one copy may use the queue, so the new one
sends its arguments here and exits; the running window adds them. Local socket only, nothing leaves the computer.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import List, Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

MAX_MESSAGE = 256 * 1024
IDLE_MS = 5000             # a connection that has not delivered a whole message by then is closed
RAISE = "--raise"          # sent when the second launch has nothing to add: just bring the window forward


def socket_name(data_dir: str) -> str:
    """One name per data folder, so a portable copy and an installed copy do not talk to each other."""
    return "mdu-" + hashlib.sha1(str(data_dir).encode("utf-8", "replace")).hexdigest()[:16]


class InstanceServer(QObject):
    """Listens for arguments from later launches. ``received`` carries the argument list."""

    received = Signal(list)

    def __init__(self, name: str, parent: Optional[QObject] = None, idle_ms: int = IDLE_MS) -> None:
        super().__init__(parent)
        self._idle_ms = idle_ms
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        # Only the copy that holds the single-instance lock gets here, so a socket file with this name is left over
        # from a crash and is safe to remove (on Windows a named pipe needs no clean-up).
        QLocalServer.removeServer(name)
        self.listening = self._server.listen(name)
        self._server.newConnection.connect(self._on_connection)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)
            idle = QTimer(sock)                         # dies with the socket; closes a connection that goes quiet
            idle.setSingleShot(True)
            idle.timeout.connect(lambda s=sock: s.disconnectFromServer())
            idle.start(self._idle_ms)

    def _read(self, sock: QLocalSocket) -> None:
        # A message can arrive in several pieces: keep what came and parse once it is complete JSON.
        data = bytes(sock.property("mdu_buffer") or b"") + bytes(sock.readAll())
        if len(data) > MAX_MESSAGE:
            sock.disconnectFromServer()
            return
        try:
            args = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            sock.setProperty("mdu_buffer", data)       # probably unfinished (or cut inside a character); wait for the rest
            return
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            sock.setProperty("mdu_buffer", b"")
            sock.write(b"ok")                     # answer first: the handler may open a dialog and block for a while
            sock.flush()                          # the sender closes the connection once it has read the answer
            self.received.emit(args)
            return
        sock.disconnectFromServer()

    def close(self) -> None:
        """Stop listening and drop every open connection (so nothing is left to fire after the server is gone)."""
        try:
            self._server.newConnection.disconnect(self._on_connection)
        except (RuntimeError, TypeError):
            pass
        for sock in self._server.findChildren(QLocalSocket):
            try:
                sock.readyRead.disconnect()
                sock.disconnected.disconnect()
            except (RuntimeError, TypeError):
                pass
            sock.abort()
            sock.deleteLater()
        self._server.close()


def send_to_running(name: str, args: List[str], timeout_ms: int = 1500, attempts: int = 1, pause_ms: int = 500) -> bool:
    """True when a running copy accepted the arguments. With ``attempts`` above 1 it tries again after ``pause_ms``,
    for a copy that is still starting up (it holds the lock before it is listening) or is busy for a moment."""
    for attempt in range(max(1, attempts)):
        if attempt:
            time.sleep(pause_ms / 1000)
        if _send_once(name, args, timeout_ms):
            return True
    return False


def _send_once(name: str, args: List[str], timeout_ms: int) -> bool:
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
