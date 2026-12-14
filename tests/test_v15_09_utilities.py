"""#9 utilities. The real Recycle Bin is never emptied."""
import hashlib
import os
import unittest
from unittest import mock

import app
from tests.aiw_support import FakePS, scratch, write_file
from cleaners import recyclebin
from core import activity_log, audit
from core.util import log_activity, log_undo
from routes import utilities
from scanners.specs import specs_text

c = app.app.test_client()


class Notes(unittest.TestCase):
    def test_round_trip_and_limits(self):
        text = "line 1\r\nline 2 \u2713\n"
        self.assertEqual(c.post("/api/notes", json={"text": text}).status_code, 200)
        self.assertEqual(c.get("/api/notes").get_json()["text"], text)
        self.assertEqual(c.post("/api/notes", json={"text": "x" * (utilities.MAX_NOTES + 1)}).status_code, 413)
        self.assertEqual(c.post("/api/notes", json={}).status_code, 400)
        self.assertEqual(c.get("/api/notes").get_json()["text"], text, "a refused save keeps the old notes")


class Checksum(unittest.TestCase):
    def test_file_and_text(self):
        path = write_file(os.path.join(scratch("sums"), "a.bin"), content=b"abc")
        want = hashlib.sha256(b"abc").hexdigest()
        for body in ({"path": path}, {"text": "abc"}):
            d = c.post("/api/util/checksum", json={**body, "expected": " " + want.upper()}).get_json()
            self.assertEqual((d["sums"]["sha256"], d["compare"]["match"], d["compare"]["algorithm"]),
                             (want, True, "SHA-256"))
        self.assertEqual(c.post("/api/util/checksum", json={"path": "nope"}).status_code, 400)

    def test_no_match_and_garbage(self):
        sums = utilities.checksums([b"abc"])
        self.assertFalse(utilities.compare("0" * 40, sums)["match"])
        self.assertIn("not an MD5", utilities.compare("hello", sums)["message"])
        self.assertIsNone(utilities.compare("  ", sums))


class Password(unittest.TestCase):
    def test_length_and_sets(self):
        for _ in range(50):
            pw = utilities.generate_password(8, list(utilities.CHARSETS))
            self.assertEqual(len(pw), 8)
            for pool in utilities.CHARSETS.values():
                self.assertTrue(set(pw) & set(pool))
        r = c.post("/api/util/password", json={"length": 30, "sets": ["digits"]})
        self.assertTrue(r.get_json()["password"].isdigit())
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        for bad in ({"length": 7, "sets": ["lower"]}, {"length": 20, "sets": []}, {"length": "20", "sets": ["lower"]}):
            self.assertEqual(c.post("/api/util/password", json=bad).status_code, 400)

    def test_never_logged(self):
        pw = c.post("/api/util/password", json={"length": 24, "sets": ["lower"]}).get_json()["password"]
        self.assertFalse(audit.read(pw))


class RecycleBin(unittest.TestCase):
    def test_reports_the_measured_difference(self):
        sizes = iter([(5000, 4, True), (1000, 1, True)])
        with mock.patch.object(recyclebin, "measure", lambda: next(sizes)), \
                mock.patch.object(recyclebin, "_shell_empty", lambda: 0) as _:
            r = recyclebin.empty()
        self.assertEqual((r["bytes"], r["items"]), (4000, 3))
        self.assertIn("1 item(s) could not be removed", r["message"])

    def test_confirm_required(self):
        with mock.patch.object(recyclebin, "empty") as emptied:
            self.assertEqual(c.post("/api/util/recycle-bin/empty", json={}).status_code, 400)
        emptied.assert_not_called()


class Specs(unittest.TestCase):
    def test_text(self):
        ps = FakePS({"CurrentVersion": {"ok": True, "os": "Microsoft Windows 11 Home", "display": "25H2",
                                        "build": "26200.1", "arch": "64-bit", "cpu": "Test CPU", "gpus": "One GPU"}})
        text = specs_text(ps, lambda: {"drives": []}, lambda: {"ram_type": "Unknown"})
        self.assertIn("Windows 11 Home 25H2 (build 26200.1, 64-bit)", text)
        self.assertIn("GPU: One GPU", text)
        self.assertIn("Motherboard: Not reported", text)
        self.assertNotIn(os.environ.get("COMPUTERNAME", "\0"), text)


class Audit(unittest.TestCase):
    def setUp(self):
        audit.clear()

    def test_collects_operations_changes_and_activity(self):
        op = activity_log.start("leftovers")
        activity_log.add_section(op, "x", count=2, bytes_freed=2048,
                                 items=activity_log.make_items([r"C:\secret\diary.txt"]))
        activity_log.finish(op, message="2 item(s)")
        log_undo("background", "Something was set to Manual", {})
        log_activity("=cmd|calc finished", "SUCCESS")
        rows = c.get("/api/audit").get_json()["rows"]
        self.assertEqual([r["kind"] for r in rows[:3]], ["activity", "change", "operation"])
        self.assertEqual((rows[2]["count"], rows[2]["bytes"], rows[2]["status"]), (2, 2048, "completed"))
        with open(audit.path(), encoding="utf-8") as f:
            self.assertNotIn("diary.txt", f.read(), "file lists are not written to disk")
        self.assertEqual(len(c.get("/api/audit?kind=operation").get_json()["rows"]), 1)
        self.assertEqual(len(c.get("/api/audit?q=MANUAL").get_json()["rows"]), 1)
        self.assertEqual(c.get("/api/audit?since=2999-01-01").get_json()["rows"], [])
        self.assertIn("'=cmd|calc", c.get("/api/audit/export?format=csv").get_data(as_text=True))
        for fmt in ("txt", "json"):
            r = c.get("/api/audit/export?format=" + fmt)
            self.assertIn("attachment", r.headers["Content-Disposition"])
            self.assertIn("Leftover files removed", r.get_data(as_text=True))

    def test_size_cap_keeps_the_newest(self):
        with mock.patch.object(audit, "MAX_BYTES", 4000):
            for i in range(100):
                audit.record("activity", f"event {i}")
            self.assertLess(os.path.getsize(audit.path()), 4200)
        self.assertEqual(audit.read()[0]["what"], "event 99")

    def test_clear_needs_confirm(self):
        audit.record("activity", "keep me")
        self.assertEqual(c.post("/api/audit/clear", json={}).status_code, 400)
        self.assertTrue(audit.read("keep me"))


if __name__ == "__main__":
    unittest.main()
