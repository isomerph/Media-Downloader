"""A test HTTP server that stays quiet when the client hangs up, and loud about everything else.

A download client that cancels, pauses or finishes early closes its socket while the server is still writing,
which raises ConnectionAbortedError (Windows) or BrokenPipeError / ConnectionResetError (elsewhere) inside the
request handler. That is the expected result of the behaviour under test, not a server fault, so it is not
printed. Any other exception in a handler is still reported by the standard machinery.
"""
from http.server import ThreadingHTTPServer
import sys

EXPECTED_DISCONNECTS = (ConnectionAbortedError, BrokenPipeError, ConnectionResetError)


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], EXPECTED_DISCONNECTS):
            return
        super().handle_error(request, client_address)
