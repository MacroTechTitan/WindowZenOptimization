"""v1.4 Group 3: Scan Everything + One-Click Optimize, end to end through
the real routes, against .scratch/ dummy files only.

Substituted: the Deep Clean target table (one regenerable temp target and
one recycle target, both pointing into .scratch/), the user folders scanned
for large files and duplicates, the System Restore call, and the startup
registry write. Read-only scanners that would read the real machine
(package caches, AI storage, installers, hibernation, posture) return fixed
results. Anything recycled is purged from the Recycle Bin afterwards.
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

BASE = os.path.join(REPO, ".scratch", "v14-everything")


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


@unittest.skipUnless(os.name == "nt", "Windows clean paths")
class ScanEverythingAndOptimize(unittest.TestCase):
    def setUp(self):
        import app
        import cleaners.everything as ev
        from scanners.deepclean import DEEPCLEAN_TARGETS
        self.ev = ev
        self.c = app.app.test_client()
        shutil.rmtree(BASE, ignore_errors=True)
        self.temp = os.path.join(BASE, "temp")
        self.user = os.path.join(BASE, "user")
        self.jump = os.path.join(BASE, "jump")
        self.temp_files, self.held = diag.make_dummies(self.temp)
        _write(os.path.join(self.jump, "recent.lnk"), b"x" * 4096)
        self.big = os.path.join(self.user, "movie.mkv")
        _write(self.big, os.urandom(2 * 1024 * 1024))
        payload = os.urandom(64 * 1024)
        self.dup_old = os.path.join(self.user, "a", "report.pdf")
        self.dup_new = os.path.join(self.user, "b", "report (1).pdf")
        _write(self.dup_old, payload)
        _write(self.dup_new, payload)
        os.utime(self.dup_old, (time.time() - 86400, time.time() - 86400))

        ut = dict(DEEPCLEAN_TARGETS["user_temp"], paths_fn=lambda: [self.temp])
        jl = dict(DEEPCLEAN_TARGETS["jump_lists"], paths_fn=lambda: [self.jump])
        empty = lambda *a, **k: ([], {})
        self.rp_calls = []

        def fake_guard(paths, proceed=False, description=""):
            self.rp_calls.append(list(paths))
            if self.rp_ok:
                return True, {"restore_point": {"created": True, "message": "test restore point"}}
            if proceed:
                return True, {"restore_point": {"created": False, "message": "proceeding"}}
            return False, {"status": "restore_point_failed", "message": "no restore point (test)",
                           "restore_point": {"created": False, "message": "no restore point (test)"}}
        self.rp_ok = True
        self.startup_writes = []
        startup_item = [{"name": "Spotify", "hive": "HKCU", "can_toggle": True, "path": "spotify.exe", "enabled": True,
                         "category": "safe_to_disable", "impact": "High",
                         "recommendation": "Disable — launch it when you want music."}]
        self.patches = [
            mock.patch.dict(DEEPCLEAN_TARGETS, {"user_temp": ut, "jump_lists": jl}, clear=True),
            mock.patch.object(ev, "_user_roots", lambda: [self.user]),
            mock.patch.object(ev, "LARGE_FILE_MB", 1),
            mock.patch.object(ev, "guard_batch", fake_guard),
            mock.patch("cleaners.deepclean.guard_batch",
                       lambda *a, **k: self.fail("Deep Clean must reuse Optimize's restore point")),
            mock.patch.object(ev, "_scan_package_caches", empty),
            mock.patch.object(ev, "_scan_ai_models", empty),
            mock.patch.object(ev, "_scan_installers", lambda taken: ([], {})),
            mock.patch.object(ev, "_scan_hibernation", empty),
            mock.patch.object(ev, "_scan_posture", lambda: ([ev._finding(
                "posture:0", "posture", "Security posture", "Firewall: profile off", "detail",
                actionable=False, destination="none")], {})),
            mock.patch("routes.apps.list_startup_items", lambda *a: (True, startup_item, "")),
            mock.patch("core.startup.set_startup_enabled",
                       lambda *a, **k: self.startup_writes.append(a)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        if self.held and not self.held.closed:
            self.held.close()
        diag.purge_from_bin(diag.recycle_bin_entries(BASE))
        shutil.rmtree(BASE, ignore_errors=True)

    # helpers
    def _scan(self):
        self.assertEqual(self.c.post("/api/everything/scan").status_code, 200)
        for _ in range(300):
            s = self.c.get("/api/everything/status").get_json()
            if s["status"] == "complete":
                return s
            time.sleep(0.1)
        self.fail("scan did not finish")

    def _optimize(self, ids, **extra):
        r = self.c.post("/api/optimize", json={"confirm": True, "ids": ids, **extra})
        self.assertEqual(r.status_code, 200, r.get_json())
        for _ in range(300):
            s = self.c.get("/api/optimize/status").get_json()
            if s["status"] in ("complete", "blocked", "failed"):
                return s
            time.sleep(0.1)
        self.fail("optimize did not finish")

    def _by_id(self, scan):
        return {f["id"]: f for f in scan["findings"]}

    # tests
    def test_scan_labels_safe_prechecked_and_risky_unchecked(self):
        s = self._scan()
        f = self._by_id(s)
        self.assertEqual(f["deepclean:user_temp"]["safety"], "safe")
        self.assertTrue(f["deepclean:user_temp"]["checked"])
        self.assertEqual(f["deepclean:user_temp"]["destination"], "permanent")
        self.assertFalse(f["deepclean:jump_lists"]["checked"], "user history is not pre-checked")
        large = [x for x in s["findings"] if x["kind"] == "large_file"]
        dups = [x for x in s["findings"] if x["kind"] == "duplicates"]
        self.assertEqual([x["title"] for x in large], ["movie.mkv"])
        self.assertEqual(len(dups), 1)
        for x in large + dups + [f["startup:HKCU:Spotify"]]:
            self.assertEqual(x["safety"], "review")
            self.assertFalse(x["checked"])
        self.assertFalse(f["posture:0"]["actionable"])
        self.assertFalse(f["posture:0"]["checked"])
        self.assertTrue(all(st["status"] == "done" for st in s["steps"]), s["steps"])
        # nothing was touched by scanning
        self.assertTrue(os.path.exists(self.big) and os.path.exists(self.dup_new))

    def test_default_selection_cleans_safe_items_only_without_restore_point(self):
        s = self._scan()
        ids = [f["id"] for f in s["findings"] if f["checked"]]
        self.assertEqual(ids, ["deepclean:user_temp"])
        o = self._optimize(ids)
        self.held.close()
        self.assertEqual(o["status"], "complete", o)
        self.assertEqual(self.rp_calls, [], "regenerable-only selection needs no restore point")
        gone = [r for r, e in diag.on_disk(self.temp, self.temp_files).items() if not e]
        self.assertEqual(sorted(gone), sorted(k for k in self.temp_files if k != "in-use.tmp"))
        res = o["result"]
        self.assertEqual(res["bytes_permanent"], sum(self.temp_files[g] for g in gone))
        self.assertEqual(res["bytes_recycled"], 0)
        self.assertEqual(res["skipped"], 1)
        self.assertIn("freed now", res["message"])
        # user files and settings untouched
        self.assertTrue(os.path.exists(self.big))
        self.assertTrue(os.path.exists(self.dup_new))
        self.assertTrue(os.path.exists(os.path.join(self.jump, "recent.lnk")))
        self.assertEqual(self.startup_writes, [])
        self.assertTrue(o.get("log_id"))

    def test_ticked_user_files_go_to_recycle_bin_after_one_restore_point(self):
        s = self._scan()
        ids = [f["id"] for f in s["findings"]
               if f["kind"] in ("large_file", "duplicates", "startup")] + ["deepclean:jump_lists"]
        o = self._optimize(ids)
        self.assertEqual(o["status"], "complete", o)
        self.assertEqual(len(self.rp_calls), 1, "exactly one restore point for the batch")
        self.assertTrue(o["restore_point"]["created"])
        self.assertFalse(os.path.exists(self.big))
        self.assertFalse(os.path.exists(self.dup_new))
        self.assertTrue(os.path.exists(self.dup_old), "the oldest copy always survives")
        binned = {os.path.normcase(e[2]) for e in diag.recycle_bin_entries(BASE)}
        for p in (self.big, self.dup_new, os.path.join(self.jump, "recent.lnk")):
            self.assertIn(os.path.normcase(p), binned)
        res = o["result"]
        self.assertEqual(res["bytes_recycled"], 2 * 1024 * 1024 + 64 * 1024 + 4096)
        self.assertEqual(res["bytes_permanent"], 0)
        self.assertEqual(res["settings_changed"], 1)
        self.assertEqual(self.startup_writes[0][:3], ("Spotify", "HKCU", False))
        # the safe temp target was not ticked, so it was not touched
        self.assertTrue(all(diag.on_disk(self.temp, self.temp_files).values()))

    def test_restore_point_failure_blocks_until_user_confirms(self):
        s = self._scan()
        self.rp_ok = False
        large = [f["id"] for f in s["findings"] if f["kind"] == "large_file"]
        o = self._optimize(large)
        self.assertEqual(o["status"], "blocked")
        self.assertTrue(os.path.exists(self.big), "nothing deleted without a restore point")
        o = self._optimize(large, proceed_without_restore_point=True)
        self.assertEqual(o["status"], "complete")
        self.assertFalse(os.path.exists(self.big))

    def test_only_ids_from_the_scan_are_acted_on(self):
        s = self._scan()
        o = self._optimize(["large:99", "posture:0", f"files:{self.dup_old}"])
        self.assertEqual(o["status"], "complete")
        self.assertEqual(o["result"]["count"], 0)
        self.assertEqual(len(o["result"]["refused"]), 3)
        self.assertTrue(os.path.exists(self.dup_old) and os.path.exists(self.big))

    def test_confirm_is_required(self):
        self._scan()
        r = self.c.post("/api/optimize", json={"ids": ["deepclean:user_temp"]})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(all(diag.on_disk(self.temp, self.temp_files).values()))


if __name__ == "__main__":
    unittest.main()
