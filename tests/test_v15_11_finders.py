"""#11 finders: whole drives, the skip list, content matching and Stop."""
import os
import time
import unittest
from unittest import mock

from tests.aiw_support import scratch, write_file
from core import walk
from routes.scanroots import validate_root
from scanners import duplicates, largefiles


class Walk(unittest.TestCase):
    def setUp(self):
        self.root = scratch("finders")

    def add(self, rel, data=b"x" * 2048):
        return write_file(os.path.join(self.root, *rel.split("/")), content=data)

    def names(self, **kw):
        return sorted(os.path.relpath(p, self.root).replace(os.sep, "/") for p, _ in walk.scan_files([self.root], **kw))

    def test_prunes_system_and_own_data(self):
        self.add("keep/a.bin")
        self.add("Windows/b.bin")
        self.add("own/c.bin")
        self.add("$Recycle.Bin/d.bin")
        self.add("Windows.old/e.bin")
        with mock.patch.object(walk, "system_roots", lambda: [os.path.normcase(os.path.join(self.root, "Windows"))]), \
                mock.patch.object(walk, "_own_roots", lambda: [os.path.normcase(os.path.join(self.root, "own"))]):
            self.assertEqual(self.names(), ["keep/a.bin"])

    def test_overlapping_roots_report_each_file_once(self):
        self.add("sub/a.bin")
        found = list(walk.scan_files([self.root, os.path.join(self.root, "sub")]))
        self.assertEqual(len(found), 1)

    def test_roots(self):
        drive = os.path.splitdrive(self.root)[0] + os.sep
        self.assertEqual(walk.root_problem(drive), "")
        self.assertEqual(walk.root_problem(os.path.expanduser("~")), "")
        for bad in (os.environ["SystemRoot"], os.environ["ProgramData"], os.environ["ProgramFiles"], "", "Z:\\no"):
            self.assertTrue(walk.root_problem(bad), bad)
        self.assertTrue(validate_root(drive, allow_drive=True)[0])
        self.assertFalse(validate_root(drive)[0], "the zero-length finder still refuses drives")
        self.assertFalse(validate_root(os.environ["SystemRoot"], allow_drive=True)[0])

    def test_duplicates_match_content_not_name(self):
        self.add("a/photo.jpg", b"A" * 5000)
        self.add("b/other-name.jpg", b"A" * 5000)
        self.add("c/photo.jpg", b"A" * 4999 + b"B")
        self.add("node_modules/x/photo.jpg", b"A" * 5000)
        r = duplicates.scan_duplicates([self.root])
        self.assertEqual(r["group_count"], 1)
        g = r["groups"][0]
        self.assertEqual({c["name"] for c in g["copies"]}, {"photo.jpg", "other-name.jpg"})
        self.assertEqual((g["wasted"], r["reclaimable_bytes"]), (5000, 5000))
        self.assertTrue(all(c["modified"] for c in g["copies"]))

    def test_large_files_sorted_by_size(self):
        self.add("s.bin", b"x" * (1024 * 1024))
        self.add("b.bin", b"x" * (2 * 1024 * 1024))
        self.add("tiny.bin")
        r = largefiles.scan_large_files([self.root, os.environ["SystemRoot"]], 1)
        self.assertEqual([f["name"] for f in r["files"]], ["b.bin", "s.bin"])
        self.assertEqual(len(r["skipped_roots"]), 1)

    def test_stop(self):
        import app
        c = app.app.test_client()
        for i in range(600):
            self.add(f"many/{i}.bin", b"x")

        def slow(path, *a, **k):
            c.post("/api/largefiles/stop", json={})
            return real(path, *a, **k)
        real = walk.is_cloud_placeholder
        with mock.patch.object(walk, "is_cloud_placeholder", slow):
            c.post("/api/largefiles/scan", json={"roots": [self.root], "threshold_mb": 1})
            end = time.time() + 10
            while largefiles.largefiles_results["status"] == "scanning" and time.time() < end:
                time.sleep(0.02)
        self.assertEqual(c.get("/api/largefiles/report").get_json()["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
