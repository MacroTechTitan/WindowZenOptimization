"""#7 unused apps + leftovers, against dummy folders in .scratch only."""
import os
import time
import unittest
from unittest import mock

from tests.aiw_support import scratch, write_file
from scanners import leftovers, unused

DAY = 86400
OLD = time.time() - 400 * DAY


def age(path, when=OLD):
    for base, dirs, files in os.walk(path, topdown=False):
        for n in files:
            os.utime(os.path.join(base, n), (when, when))
        os.utime(base, (when, when))


class Folders(unittest.TestCase):
    INVENTORY = [{"name": "Contoso Editor", "publisher": "Contoso", "location": ""}]

    def setUp(self):
        self.root = scratch("leftovers")

    def add(self, name, when=OLD):
        write_file(os.path.join(self.root, name, "sub", "data.bin"), 100)
        age(os.path.join(self.root, name), when)
        return os.path.join(self.root, name)

    def found(self, claims=(), in_use=()):
        return [os.path.basename(r["path"]) for r in leftovers.leftover_folders(
            [self.root], self.INVENTORY, set(claims), list(in_use))]

    def test_only_unclaimed_old_folders(self):
        self.add("GoneApp")
        self.add("Contoso Editor")
        self.add("FreshApp", time.time())
        self.add("Microsoft")
        self.assertEqual(self.found(), ["GoneApp"])

    def test_any_other_evidence_keeps_it_off_the_list(self):
        path = self.add("GoneApp")
        self.assertEqual(self.found(claims=["goneapp"]), [])
        self.assertEqual(self.found(in_use=[path.lower() + r"\sub\app.exe"]), [])
        # a recent change deep inside an old folder
        deep = write_file(os.path.join(path, "sub", "new.bin"), 1)
        os.utime(deep)
        os.utime(path, (OLD, OLD))
        self.assertEqual(self.found(), [])

    def test_unreadable_inventory_reports_nothing(self):
        self.add("GoneApp")
        self.assertEqual(leftovers.leftover_folders([self.root], [], set(), []), [])

    def test_logs_skip_databases_and_recent_files(self):
        logs = os.path.join(self.root, "App", "logs")
        write_file(os.path.join(logs, "old.log"))
        write_file(os.path.join(logs, "notes.txt"))
        write_file(os.path.join(self.root, "App", "Local Storage", "leveldb", "000003.log"))
        db = os.path.join(self.root, "Db", "logs")
        write_file(os.path.join(db, "a.log"))
        write_file(os.path.join(db, "CURRENT"))
        age(self.root)
        write_file(os.path.join(logs, "new.log"))
        rows, cut = leftovers.old_logs([self.root])
        self.assertEqual(([os.path.basename(r["path"]) for r in rows], cut), (["old.log"], False))


class Unused(unittest.TestCase):
    NOW = 1_800_000_000

    def check(self, records, running=(), prefetch=None, **app):
        app = {"name": "Contoso Editor 2.1 (x64)", "install_location": r"C:\Program Files\Contoso", "size_mb": 10, **app}
        d = unused.report(6, [app], records, prefetch or {}, list(running), self.NOW)
        return d["apps"][0], d

    def test_old_record_is_flagged(self):
        r, d = self.check({r"C:\Program Files\Contoso\editor.exe": self.NOW - 200 * DAY})
        self.assertEqual((r["unused"], r["months"], d["unused_count"]), (True, 6, 1))

    def test_newest_record_wins(self):
        r, _ = self.check({r"C:\Program Files\Contoso\editor.exe": self.NOW - 400 * DAY,
                           r"C:\Menu\Contoso Editor.lnk": self.NOW - 5 * DAY})
        self.assertEqual((r["unused"], r["days"]), (False, 5))

    def test_no_record_is_never_unused(self):
        r, d = self.check({r"C:\Other\thing.exe": self.NOW - 900 * DAY})
        self.assertEqual((r["unused"], r["last_used"], d["not_recorded"]), (False, "", 1))

    def test_running_app_is_in_use(self):
        path = os.path.normcase(r"C:\Program Files\Contoso\editor.exe")
        with mock.patch("time.time", lambda: self.NOW):
            r, _ = self.check({r"C:\Program Files\Contoso\editor.exe": self.NOW - 900 * DAY}, [path])
        self.assertFalse(r["unused"])


class Remove(unittest.TestCase):
    def setUp(self):
        import app
        self.c = app.app.test_client()
        self.path = write_file(os.path.join(scratch("leftovers-rm"), "gone.bin"), 10)
        patcher = mock.patch.dict(leftovers.results, {"status": "complete", "items": [
            {"path": self.path, "bytes": 10, "bytes_fmt": "10 B"}]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_confirm_and_catalog(self):
        self.assertEqual(self.c.post("/api/leftovers/remove", json={"ids": [self.path]}).status_code, 400)
        r = self.c.post("/api/leftovers/remove", json={"ids": [r"C:\Users\other.txt"], "confirm": True})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(self.path))

    def test_restore_point_failure_stops_the_batch(self):
        with mock.patch("core.safety.create_restore_point", lambda *a, **k: {"created": False, "message": "no"}):
            r = self.c.post("/api/leftovers/remove", json={"ids": [self.path], "confirm": True})
        self.assertEqual((r.status_code, os.path.exists(self.path)), (409, True))

    def test_goes_through_the_recycle_bin(self):
        sent = []

        def recycle(paths, **kw):
            sent.extend(paths)
            os.remove(self.path)
            return {"recycled": list(paths), "blocked": [], "errors": [], "bytes": 10, "permanent": False,
                    "capacity": 0, "message": ""}
        with mock.patch("core.safety.create_restore_point", lambda *a, **k: {"created": True, "message": ""}), \
                mock.patch("core.safety.send_to_recycle_bin", recycle):
            r = self.c.post("/api/leftovers/remove", json={"ids": [self.path], "confirm": True})
        self.assertEqual((r.status_code, sent, leftovers.results["items"]), (200, [self.path], []))


if __name__ == "__main__":
    unittest.main()
