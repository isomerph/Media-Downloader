"""Virus scan of finished downloads: output parsing, the scanner command lines, and the queue hook (fake scanners)."""
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "src", HERE.parent / "src" / "ui", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _quiet_server import QuietThreadingHTTPServer
from core import scanner as S
from core.base import SynchronousScheduler
from core.queue_manager import QueueManager
from core.services import DIRECT_KIND

MARKER = b"EICAR-FAKE-TEST-MARKER"

FAKE = '''#!{python}
import os, sys
args = sys.argv[1:]
with open(os.path.join(os.path.dirname(__file__), "calls.log"), "a") as log:
    log.write(" ".join(args) + "\\n")
path = args[args.index("-File") + 1] if "-File" in args else args[-1]
data = open(path, "rb").read() if os.path.exists(path) else b""
defender = "-Scan" in args
if {slow}:
    import time; time.sleep(30)
if {marker!r} in data:
    if defender:
        print("Scanning %s found 1 threats.\\n\\n----- Threat information -----\\nThreat                  : Virus:DOS/EICAR_Test_File" % path)
        sys.exit(2)
    print("%s: Eicar-Test-Signature FOUND" % path); sys.exit(1)
print("Scanning %s found no threats." % path if defender else "%s: OK" % path)
'''


def make_fake(directory, slow=False):
    script = Path(directory) / "fakescan"
    script.write_text(FAKE.format(python=sys.executable, marker=MARKER, slow=slow))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@unittest.skipIf(os.name == "nt", "the fake scanners are shell-style scripts")
class ScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.script = make_fake(self.tmp)
        self.clean = self.tmp / "clean.bin"; self.clean.write_bytes(b"hello")
        self.bad = self.tmp / "bad.bin"; self.bad.write_bytes(b"xx" + MARKER)

    def test_rules(self):
        risky = {"mode": "Risky files"}
        for name in ("a.exe", "b.ZIP", "c.iso", "d.pdf", "e.ps1"):
            self.assertTrue(S.should_scan(risky, name), name)
        for name in ("v.mp4", "m.mp3", "p.png", "t.part", "x.torrent"):
            self.assertFalse(S.should_scan(risky, name), name)
        self.assertTrue(S.should_scan({"mode": "All files"}, "v.mp4"))
        self.assertFalse(S.should_scan({"mode": "All files"}, "x.part"))
        self.assertFalse(S.should_scan({"mode": "Off"}, "a.exe"))
        self.assertTrue(S.should_scan({"mode": "junk"}, "a.exe"))          # a bad value falls back to the default
        self.assertTrue(S.should_scan(None, "a.exe"))

    def test_defender_command_line_and_verdicts(self):
        scanner = S.Scanner("defender", str(self.script), "Microsoft Defender")
        clean = S.scan_file(str(self.clean), scanner=scanner)
        self.assertEqual((clean["status"], clean["scanner"]), ("clean", "Microsoft Defender"))
        bad = S.scan_file(str(self.bad), scanner=scanner)
        self.assertEqual(bad["status"], "infected")
        self.assertIn("EICAR_Test_File", bad["detail"])
        calls = (self.tmp / "calls.log").read_text().splitlines()
        self.assertEqual(calls[0].split()[:5], ["-Scan", "-ScanType", "3", "-File", str(self.clean)])
        self.assertIn("-DisableRemediation", calls[0])             # report only: the app decides what happens

    def test_clamav_command_line_and_verdicts(self):
        scanner = S.Scanner("clamav", str(self.script), "ClamAV")
        self.assertEqual(S.scan_file(str(self.clean), scanner=scanner)["status"], "clean")
        bad = S.scan_file(str(self.bad), scanner=scanner)
        self.assertEqual((bad["status"], bad["detail"]), ("infected", "Eicar-Test-Signature"))
        self.assertEqual((self.tmp / "calls.log").read_text().splitlines()[0].split()[0], "--no-summary")

    def test_missing_file_means_the_antivirus_removed_it(self):
        scanner = S.Scanner("clamav", str(self.script), "ClamAV")
        result = S.scan_file(str(self.tmp / "gone.bin"), scanner=scanner)
        self.assertEqual(result["status"], "removed")

    def test_no_scanner_is_reported_not_raised(self):
        with patch.object(S, "find_scanner", return_value=None):
            self.assertEqual(S.scan_file(str(self.clean))["status"], "unavailable")

    def test_a_broken_scanner_is_an_error(self):
        result = S.scan_file(str(self.clean), scanner=S.Scanner("clamav", str(self.tmp / "missing"), "ClamAV"))
        self.assertEqual(result["status"], "error")

    def test_abort_stops_a_slow_scan(self):
        slow = make_fake(self.tmp / "slowdir" if (self.tmp / "slowdir").mkdir() is None else self.tmp, slow=True)
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        started = time.monotonic()
        result = S.scan_file(str(self.clean), abort_event=stop, scanner=S.Scanner("clamav", str(slow), "ClamAV"))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(result["status"], "error")
        self.assertIn("cancel", result["detail"].lower())

    def test_judging_real_defender_and_clam_output(self):
        clean = "Scan starting...\nScan finished.\nScanning C:\\f.zip found no threats.\n"
        self.assertEqual(S._judge_defender(0, clean)["status"], "clean")
        infected = ("Scanning C:\\f.exe found 1 threats.\n\n----- Threat information -----\n"
                    "Threat                  : Trojan:Win32/Wacatac.B!ml\nResources               : 1 total\n")
        verdict = S._judge_defender(2, infected)
        self.assertEqual((verdict["status"], verdict["detail"]), ("infected", "Trojan:Win32/Wacatac.B!ml"))
        self.assertEqual(S._judge_defender(2, "Scan failed with error 0x80508023")["status"], "error")
        self.assertEqual(S._judge_clamav(1, "/x: Win.Test.EICAR_HDB-1 FOUND\n")["detail"], "Win.Test.EICAR_HDB-1")
        self.assertEqual(S._judge_clamav(2, "ERROR: Can't open file")["status"], "error")


@unittest.skipIf(os.name == "nt", "the fake scanners are shell-style scripts")
class QueueHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        script = make_fake(self.tmp)
        self.scanner = S.Scanner("clamav", str(script), "ClamAV")
        patcher = patch.object(S, "find_scanner", return_value=self.scanner)
        patcher.start()
        self.addCleanup(patcher.stop)

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                body = (b"x" * 5000 + MARKER) if "bad" in self.path else b"y" * 5000
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_HEAD = do_GET

        self.httpd = QuietThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        self.manager = QueueManager(scheduler=SynchronousScheduler())
        self.addCleanup(self.manager.shutdown, 500)
        self.notes = []
        self.manager.notify.connect(lambda *a: self.notes.append(a))

    def run_download(self, name, **rules):
        self.manager.scan_rules = {"mode": "Risky files", "delete": False, **rules}
        item_id = self.manager.enqueue(
            f"{self.base}/{name}", {"_job_kind": DIRECT_KIND, "direct_folder": str(self.tmp), "direct_retries": 0},
            name, str(self.tmp), website="t")
        self.assertTrue(wait_for(lambda: self.manager.get_item(item_id)["status"] in ("Done", "Failed", "Error")),
                        self.manager.get_item(item_id)["status"])
        return self.manager.get_item(item_id)

    def calls(self):
        log = self.tmp / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def test_a_clean_file_is_scanned_and_completes(self):
        item = self.run_download("clean.zip")
        self.assertEqual((item["status"], item["scan_status"], item["scanner"]), ("Done", "clean", "ClamAV"))
        self.assertEqual(len(self.calls()), 1)

    def test_an_infected_file_fails_and_is_kept_by_default(self):
        item = self.run_download("bad.zip")
        self.assertEqual(item["status"], "Failed")
        self.assertEqual(item["scan_status"], "infected")
        self.assertIn("Virus scan (ClamAV): Eicar-Test-Signature", item["error"])
        self.assertTrue((self.tmp / "bad.zip").exists())
        self.assertTrue(any(n[0] == "Virus found" for n in self.notes))
        self.assertEqual(item["error_category"], "virus")
        time.sleep(0.5)
        self.assertEqual(len(self.manager.queue_items), 1)            # flagged files are never retried automatically

    def test_delete_setting_removes_the_flagged_file(self):
        item = self.run_download("bad.zip", delete=True)
        self.assertEqual(item["status"], "Failed")
        self.assertFalse((self.tmp / "bad.zip").exists())
        self.assertIn("deleted", item["scan_detail"])

    def test_after_download_rules_do_not_run_on_an_infected_file(self):
        from core import media
        self.manager.set_post_download_rules_provider(lambda: [{"name": "x", "kind": "any", "action": "convert_audio"}])
        with patch.object(media, "_apply_one", side_effect=AssertionError("a rule ran on an infected file")):
            item = self.run_download("bad.zip")
        self.assertEqual(item["status"], "Failed")

    def test_scope_modes(self):
        self.run_download("clip.mp4")
        self.assertEqual(self.calls(), [])                             # video is not "risky"
        self.run_download("clip2.mp4", mode="All files")
        self.assertEqual(len(self.calls()), 1)
        self.run_download("tool.exe", mode="Off")
        self.assertEqual(len(self.calls()), 1)                         # off: nothing new

    def test_no_scanner_installed_still_completes(self):
        with patch.object(S, "find_scanner", return_value=None):
            item = self.run_download("clean.zip")
        self.assertEqual(item["status"], "Done")
        self.assertEqual(item["scan_status"], "unavailable")

    def test_scan_problem_does_not_fail_the_download(self):
        broken = S.Scanner("clamav", str(self.tmp / "missing"), "ClamAV")
        with patch.object(S, "find_scanner", return_value=broken):
            item = self.run_download("clean.zip")
        self.assertEqual((item["status"], item["scan_status"]), ("Done", "error"))

    def test_result_is_in_history_entries(self):
        entries = []
        self.manager.history_entry.connect(entries.append)
        self.run_download("bad.zip")
        self.assertTrue(wait_for(lambda: bool(entries)))
        self.assertEqual(entries[-1].get("scan_status"), "infected")


if __name__ == "__main__":
    unittest.main()
