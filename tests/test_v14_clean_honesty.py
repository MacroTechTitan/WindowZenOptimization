"""v1.4 Group 1: the cleaners really delete, and report only what they deleted.

Real deletes, against .scratch/ dummy files only. Items sent to the Recycle
Bin by these tests are found by their original path and purged from the bin
afterwards (scripts/diagnose_clean.py helpers). No real restore point is made.
"""
import importlib.util
import os
import shutil
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "diagnose_clean", os.path.join(REPO, "scripts", "diagnose_clean.py"))
diag = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(diag)

BASE = os.path.join(REPO, ".scratch", "v14-clean-tests")


class _Dummies:
    def __init__(self, name):
        self.base = os.path.join(BASE, name)
        os.makedirs(BASE, exist_ok=True)
        self.files, self.held = diag.make_dummies(self.base)

    def close(self):
        if self.held and not self.held.closed:
            self.held.close()
        diag.purge_from_bin(diag.recycle_bin_entries(self.base))
        shutil.rmtree(self.base, ignore_errors=True)

    def gone(self):
        return [r for r, e in diag.on_disk(self.base, self.files).items() if not e]


@unittest.skipUnless(os.name == "nt", "Recycle Bin behaviour is Windows-only")
class RecycleBinBatch(unittest.TestCase):
    def setUp(self):
        self.d = _Dummies("recycle")

    def tearDown(self):
        self.d.close()

    def test_in_use_item_does_not_stop_the_rest_and_bytes_are_actual(self):
        from core.safety import send_to_recycle_bin
        # The held file sorts mid-batch; everything after it must still move.
        paths = sorted(os.path.join(self.d.base, n) for n in os.listdir(self.d.base))
        r = send_to_recycle_bin(paths, total_bytes=None)
        self.assertEqual(r["in_use"], 1)
        self.assertEqual([e["path"] for e in r["errors"]],
                         [os.path.join(self.d.base, "in-use.tmp")])
        self.assertEqual(len(r["recycled"]), len(paths) - 1)
        moved = sum(self.d.files[g] for g in self.d.gone())
        self.assertEqual(r["bytes"], moved, "reported bytes must equal what actually moved")
        self.assertLess(r["bytes"], r["planned_bytes"])
        self.assertTrue(os.path.exists(os.path.join(self.d.base, "in-use.tmp")))


@unittest.skipUnless(os.name == "nt", "Windows clean paths")
class JunkCleanerRoute(unittest.TestCase):
    def setUp(self):
        import app
        import cleaners.runner as runner
        import cleaners.targets as targets
        self.runner, self.targets = runner, targets
        self.c = app.app.test_client()
        self.d = _Dummies("junk")
        t = dict(targets.get_active_targets()["user_temp"])
        t["paths_fn"] = lambda: [self.d.base]
        self.table = {"user_temp": t}
        self.setting = t["setting"]

    def tearDown(self):
        self.d.close()

    def _run(self):
        with mock.patch.object(self.runner, "get_active_targets", lambda: self.table), \
             mock.patch.object(self.targets, "get_active_targets", lambda: self.table), \
             mock.patch.dict(self.runner.settings, {self.setting: True}), \
             mock.patch.object(self.runner, "run_system_scan", lambda: None):
            r = self.c.post("/api/clean", json={"confirm": True})
            self.assertEqual(r.status_code, 200)
            for _ in range(200):
                s = self.c.get("/api/clean-status").get_json()
                if not s["is_running"]:
                    return s
                time.sleep(0.1)
        self.fail("clean did not finish")

    def test_reports_exactly_what_was_deleted_and_the_skipped_file(self):
        s = self._run()
        self.d.held.close()
        gone = self.d.gone()
        self.assertEqual(s["status"], "complete")
        self.assertEqual(s["items_cleaned"], len(gone))
        self.assertEqual(s["space_freed"], sum(self.d.files[g] for g in gone))
        self.assertEqual(s["skipped"], 1)
        self.assertIn("skipped", s["message"])
        self.assertEqual(s["results"][0]["count"], len(gone))
        self.assertEqual(s["results"][0]["destination"], "permanent")
        self.assertEqual(diag.recycle_bin_entries(self.d.base), [], "junk clean is permanent")

    def test_nothing_to_clean_says_so(self):
        self.d.held.close()
        for n in os.listdir(self.d.base):
            p = os.path.join(self.d.base, n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        self.d.held = None
        s = self._run()
        self.assertEqual(s["items_cleaned"], 0)
        self.assertIn("already tidy", s["message"])

    def test_requires_confirm(self):
        r = self.c.post("/api/clean", json={})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.d.gone()), 0)

    def test_crash_never_leaves_cleaner_stuck_running(self):
        from core.state import cleaning_status

        def boom(*a, **k):
            raise RuntimeError("simulated")
        with mock.patch.object(self.runner, "get_active_targets", lambda: self.table), \
             mock.patch.dict(self.runner.settings, {self.setting: True}), \
             mock.patch.object(self.runner, "clean_target", boom), \
             mock.patch.object(self.runner, "run_system_scan", lambda: None):
            self.runner.run_system_clean()
        self.assertFalse(cleaning_status["is_running"])
        self.assertEqual(cleaning_status["status"], "failed")


@unittest.skipUnless(os.name == "nt", "Windows clean paths")
class DeepCleanRoute(unittest.TestCase):
    def setUp(self):
        self.d = _Dummies("deep")

    def tearDown(self):
        self.d.close()

    def test_locked_file_mid_batch_and_honest_summary(self):
        import app
        import cleaners.deepclean as dc
        from scanners.deepclean import DEEPCLEAN_TARGETS
        t = dict(DEEPCLEAN_TARGETS["user_temp"])
        t["paths_fn"] = lambda: [self.d.base]
        no_rp = lambda *a, **k: (True, {"restore_point": {"created": False, "message": "test"}})
        with mock.patch.dict(DEEPCLEAN_TARGETS, {"user_temp": t}), \
             mock.patch.object(dc, "guard_batch", no_rp):
            c = app.app.test_client()
            self.assertEqual(c.post("/api/deepclean/apply",
                                    json={"confirm": True, "targets": ["user_temp"]}).status_code, 200)
            for _ in range(200):
                st = c.get("/api/deepclean/status").get_json()
                if st["status"] in ("complete", "blocked"):
                    break
                time.sleep(0.1)
        self.d.held.close()
        moved = sum(self.d.files[g] for g in self.d.gone())
        self.assertEqual(len(self.d.gone()), len(self.d.files) - 1, "only the in-use file stays")
        s = st["summary"]
        self.assertEqual(s["bytes_recycled"], moved)
        self.assertEqual(s["bytes_permanent"], 0)
        self.assertEqual(s["in_use"], 1)
        self.assertIn("Recycle Bin", st["message"])
        self.assertNotIn("Reclaimed", st["message"])
        self.assertEqual(st["results"][0]["destination"], "recycle_bin")


class SummaryWording(unittest.TestCase):
    def test_empty_and_mixed(self):
        from cleaners.deepclean import summarize_results
        self.assertIn("already tidy", summarize_results([])["message"])
        s = summarize_results([
            {"count": 3, "bytes": 3000, "permanent": True},
            {"count": 2, "bytes": 2000, "permanent": False},
            {"count": 0, "bytes": 0, "in_use": 4, "errors": [{}] * 4},
        ])
        self.assertEqual((s["count"], s["bytes_permanent"], s["bytes_recycled"], s["in_use"]),
                         (5, 3000, 2000, 4))
        self.assertIn("freed", s["message"])
        self.assertIn("Recycle Bin", s["message"])


class ScanProgress(unittest.TestCase):
    def test_scan_results_expose_live_progress_fields(self):
        import app
        d = app.app.test_client().get("/api/scan-results").get_json()
        for k in ("scanning", "progress", "current"):
            self.assertIn(k, d)


if __name__ == "__main__":
    unittest.main()
