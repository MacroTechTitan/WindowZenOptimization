"""Pre-release hardening: the legacy file-organizer / large-file routes act
ONLY on paths the latest scan reported. Tested on .scratch/ files; the
Recycle Bin call and restore point are stubbed so nothing is removed."""
import os
import unittest
from unittest import mock

from tests.aiw_support import scratch, write_file


class LegacyFileRoutesScope(unittest.TestCase):
    def setUp(self):
        import app
        import routes.files as rf
        self.rf = rf
        self.c = app.app.test_client()
        d = scratch("hardening-files")
        self.listed = write_file(os.path.join(d, "listed.bin"), 2048)
        self.unlisted = write_file(os.path.join(d, "unlisted.bin"), 2048)
        self._saved = (dict(rf.large_files_results), dict(rf.file_organizer_results))
        rf.large_files_results["files"] = [{"path": self.listed, "size": 2048}]
        rf.file_organizer_results["duplicates"] = [{"path": self.listed, "size": 2048}]
        self.recycled = []

        def fake_recycle(paths, allow_permanent=False, total_bytes=None):
            self.recycled.extend(paths)
            return {"recycled": [], "blocked": [], "errors": [], "bytes": 0,
                    "permanent": False, "capacity": 0, "message": ""}
        self.patches = [mock.patch.object(rf, "send_to_recycle_bin", fake_recycle),
                        mock.patch.object(rf, "guard_batch",
                                          lambda *a, **k: (True, {"restore_point": {"created": True}}))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.rf.large_files_results.clear(); self.rf.large_files_results.update(self._saved[0])
        self.rf.file_organizer_results.clear(); self.rf.file_organizer_results.update(self._saved[1])

    def test_large_files_delete_ignores_unreported_path(self):
        r = self.c.post("/api/large-files/delete", json={"files": [self.listed, self.unlisted]}).get_json()
        self.assertEqual(self.recycled, [self.listed])
        self.assertIn(self.unlisted, [b["path"] for b in r["blocked"]])

    def test_large_files_delete_refuses_only_unreported(self):
        r = self.c.post("/api/large-files/delete", json={"files": [self.unlisted]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.recycled, [])
        self.assertTrue(os.path.exists(self.unlisted))

    def test_file_organizer_delete_scoped_to_category_report(self):
        r = self.c.post("/api/file-organizer/delete",
                        json={"category": "duplicates", "files": [self.listed, self.unlisted]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.recycled, [self.listed])
        r = self.c.post("/api/file-organizer/delete", json={"category": "installers", "files": [self.listed]})
        self.assertEqual(r.status_code, 400, "listed under another category only")
        r = self.c.post("/api/file-organizer/delete", json={"category": "__class__", "files": [self.listed]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.recycled, [self.listed])

    def test_archive_ignores_unreported_path(self):
        r = self.c.post("/api/large-files/archive",
                        json={"files": [self.listed, self.unlisted], "dry_run": True}).get_json()
        self.assertEqual(r["moved"], 1)
        self.assertIn(self.unlisted, [b["path"] for b in r["blocked"]])


if __name__ == "__main__":
    unittest.main()
