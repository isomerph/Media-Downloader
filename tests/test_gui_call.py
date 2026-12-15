import json
import threading
import time
import unittest

import _testkit  # noqa: F401
from core.net.gui_call import Closing, DeadlineInvoker, NotStarted, StillRunning
from core.system.integration import ApiService
from test_integration import GOOD, TOKEN, FakeBackend


class Gui:
    """A stand-in for the GUI thread: tasks are posted here and run only when the test says so."""

    def __init__(self):
        self.tasks = []

    def post(self, task):
        self.tasks.append(task)

    def run_all(self):
        while self.tasks:
            self.tasks.pop(0)()


def invoker(gui, **kwargs):
    return DeadlineInvoker(gui.post, is_gui_thread=lambda: threading.current_thread().name == "gui", **kwargs)


def in_worker(fn):
    """Run fn on a worker thread; returns (thread, outcome dict)."""
    outcome = {}

    def target():
        try:
            outcome["result"] = fn()
        except BaseException as exc:  # noqa: BLE001
            outcome["error"] = exc

    thread = threading.Thread(target=target, name="worker")
    thread.start()
    return thread, outcome


class InvokerTests(unittest.TestCase):
    def test_result_and_errors_come_back(self):
        gui = Gui()
        call = invoker(gui, deadline=5)
        thread, out = in_worker(lambda: call(lambda: 41 + 1))
        while not gui.tasks:
            time.sleep(0.01)
        gui.run_all()
        thread.join()
        self.assertEqual(out["result"], 42)

        def boom():
            raise ValueError("bad")

        thread, out = in_worker(lambda: call(boom))
        while not gui.tasks:
            time.sleep(0.01)
        gui.run_all()
        thread.join()
        self.assertIsInstance(out["error"], ValueError)

    def test_busy_gui_thread_abandons_the_work_and_never_runs_it_later(self):
        gui, ran = Gui(), []
        call = invoker(gui, deadline=0.2, grace=0.2)
        thread, out = in_worker(lambda: call(lambda: ran.append(1)))
        thread.join(5)
        self.assertIsInstance(out["error"], NotStarted)
        gui.run_all()  # the GUI thread finally gets to it: it must be skipped
        self.assertEqual(ran, [])

    def test_started_work_gets_a_grace_period_then_reports_unknown(self):
        gui, finished = Gui(), []

        def slow():
            time.sleep(0.6)
            finished.append(1)

        call = invoker(gui, deadline=0.1, grace=0.1)
        thread, out = in_worker(lambda: call(slow))
        while not gui.tasks:
            time.sleep(0.01)
        runner = threading.Thread(target=gui.run_all, name="gui")
        runner.start()
        thread.join(5)
        self.assertIsInstance(out["error"], StillRunning)
        runner.join()
        self.assertEqual(finished, [1])  # it did complete; the caller was told the outcome was unknown

    def test_started_work_that_finishes_within_grace_returns_normally(self):
        gui = Gui()
        call = invoker(gui, deadline=0.1, grace=2)
        thread, out = in_worker(lambda: call(lambda: (time.sleep(0.3), "ok")[1]))
        while not gui.tasks:
            time.sleep(0.01)
        threading.Thread(target=gui.run_all, name="gui").start()
        thread.join(5)
        self.assertEqual(out["result"], "ok")

    def test_close_releases_waiting_workers_at_once_and_refuses_new_work(self):
        gui = Gui()
        call = invoker(gui, deadline=30, grace=30)
        workers = [in_worker(lambda: call(lambda: 1)) for _ in range(3)]
        while len(gui.tasks) < 3:
            time.sleep(0.01)
        started = time.monotonic()
        call.close()
        for thread, out in workers:
            thread.join(5)
            self.assertIsInstance(out["error"], Closing)
        self.assertLess(time.monotonic() - started, 3)
        thread, out = in_worker(lambda: call(lambda: 1))
        thread.join(5)
        self.assertIsInstance(out["error"], Closing)

    def test_the_gui_thread_itself_runs_inline(self):
        gui = Gui()
        call = invoker(gui)
        result = {}
        thread = threading.Thread(target=lambda: result.update(v=call(lambda: 7)), name="gui")
        thread.start()
        thread.join(5)
        self.assertEqual(result["v"], 7)
        self.assertEqual(gui.tasks, [])


class ApiAnswersTests(unittest.TestCase):
    def _status(self, error):
        def invoke(fn):
            raise error

        service = ApiService(FakeBackend(), TOKEN, invoke=invoke)
        return service.handle("GET", "/v1/status", dict(GOOD))

    def test_each_failure_gets_an_honest_status(self):
        status, payload = self._status(NotStarted("x"))
        self.assertEqual(status, 503)
        self.assertIn("Nothing was changed", payload["error"])
        self.assertEqual(payload["retry_after"], 2)
        status, payload = self._status(StillRunning("x"))
        self.assertEqual(status, 504)
        self.assertIn("Check the queue", payload["error"])
        status, payload = self._status(Closing("x"))
        self.assertEqual(status, 503)
        self.assertIn("closing", payload["error"])


class QtInvokerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _pump_until(self, thread, limit=10.0):
        deadline = time.monotonic() + limit
        while thread.is_alive() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(thread.is_alive())

    def test_worker_call_runs_on_the_gui_thread(self):
        from ui.system.qt_bridge import GuiInvoker

        invoke = GuiInvoker()
        where = {}
        thread, out = in_worker(
            lambda: invoke(lambda: where.setdefault("main", threading.current_thread() is threading.main_thread()))
        )
        self._pump_until(thread)
        self.assertTrue(out["result"])
        invoke.deleteLater()

    def test_closed_invoker_answers_instead_of_hanging(self):
        from ui.system.qt_bridge import GuiInvoker

        invoke = GuiInvoker()
        invoke.close()
        thread, out = in_worker(lambda: invoke(lambda: 1))
        thread.join(5)
        self.assertIsInstance(out["error"], Closing)
        invoke.deleteLater()


class OverTheWireTests(unittest.TestCase):
    def test_a_request_waiting_for_a_busy_gui_thread_is_answered_when_the_app_closes(self):
        import http.client
        import json

        from core.system.integration import ApiServer

        gui = Gui()  # a GUI thread that never gets round to the work
        call = invoker(gui, deadline=30, grace=30)
        server = ApiServer(ApiService(FakeBackend(), TOKEN, invoke=call), port=0)
        server.start()
        self.addCleanup(server.stop)
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        self.addCleanup(conn.close)
        answer = {}

        def ask():
            conn.request("GET", "/v1/status", headers={"Authorization": f"Bearer {TOKEN}"})
            response = conn.getresponse()
            answer["status"], answer["body"] = response.status, json.loads(response.read())

        thread = threading.Thread(target=ask)
        thread.start()
        while not gui.tasks:
            time.sleep(0.01)
        started = time.monotonic()
        call.close()  # what ApiController.shutdown does first
        thread.join(8)
        self.assertEqual(answer.get("status"), 503)
        self.assertIn("closing", answer["body"]["error"])
        server.stop(drain=2.0)
        self.assertLess(time.monotonic() - started, 5)


class ClientDisconnectTests(unittest.TestCase):
    def test_a_client_that_hangs_up_does_not_hurt_the_server(self):
        import http.client
        import socket

        from core.system.integration import ApiServer

        backend = FakeBackend()
        server = ApiServer(ApiService(backend, TOKEN), port=0)
        server.start()
        self.addCleanup(server.stop)
        body = json.dumps({"urls": ["http://93.184.216.34/a.zip"]}).encode()
        for _ in range(3):
            raw = socket.create_connection(("127.0.0.1", server.port), timeout=5)
            raw.sendall(
                b"POST /v1/downloads HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                + f"Authorization: Bearer {TOKEN}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            raw.close()  # gone before the answer is written
        time.sleep(0.3)
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/v1/status", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(conn.getresponse().status, 200)
        self.assertGreaterEqual(len(backend.added), 1)  # the work was done even though nobody read the answer


class IdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.service = ApiService(self.backend, TOKEN)

    def post(self, urls, key=None):
        headers = dict(GOOD)
        if key:
            headers["idempotency-key"] = key
        return self.service.handle("POST", "/v1/downloads", headers, json.dumps({"urls": urls}).encode())

    def test_a_retry_with_the_same_key_adds_nothing_and_repeats_the_answer(self):
        first = self.post(["http://93.184.216.34/a.zip"], "k1")
        again = self.post(["http://93.184.216.34/a.zip"], "k1")
        self.assertEqual(first[0], 200)
        self.assertEqual(first, again)
        self.assertEqual(len(self.backend.added), 1)

    def test_without_a_key_every_post_runs(self):
        self.post(["http://93.184.216.34/a.zip"])
        self.post(["http://93.184.216.34/a.zip"])
        self.assertEqual(len(self.backend.added), 2)

    def test_same_key_with_other_content_is_refused(self):
        self.post(["http://93.184.216.34/a.zip"], "k2")
        status, payload = self.post(["http://93.184.216.34/b.zip"], "k2")
        self.assertEqual(status, 422)
        self.assertEqual(len(self.backend.added), 1)

    def test_failures_are_not_remembered_so_a_retry_can_succeed(self):
        self.assertEqual(self.post([], "k3")[0], 400)
        self.assertEqual(self.post(["http://93.184.216.34/a.zip"], "k3")[0], 200)

    def test_keys_are_per_token_and_bounded_in_length(self):
        self.assertEqual(self.post(["http://93.184.216.34/a.zip"], "x" * 81)[0], 400)
        self.service.IDEMPOTENCY_MAX = 2
        for n in range(5):
            self.post([f"http://93.184.216.34/{n}.zip"], f"key{n}")
        self.assertLessEqual(len(self.service._idem), 2)

    def test_racing_retries_add_once(self):
        results = []
        threads = [
            threading.Thread(target=lambda: results.append(self.post(["http://93.184.216.34/r.zip"], "race")))
            for _ in range(6)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.backend.added), 1)
        self.assertTrue(all(r[0] == 200 for r in results))


if __name__ == "__main__":
    unittest.main()
