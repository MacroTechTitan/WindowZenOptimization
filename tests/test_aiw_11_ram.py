"""#11 RAM / working-set reclaimer — trims ONLY a dummy process the test
spawns (holding ~150 MB). The standby-list flush is never run for real: the
elevation check and the NT call are injected fakes."""
import unittest

import psutil

from tests.aiw_support import spawn_dummy, reap
from cleaners import processes as cp
from core.processes import token_for


class RamTrimTests(unittest.TestCase):
    def setUp(self):
        self.dummy = spawn_dummy(hold_mb=150)
        self.proc = psutil.Process(self.dummy.pid)
        self.token = token_for(self.proc)

    def tearDown(self):
        reap(self.dummy)

    def test_trims_real_working_set_of_dummy_only(self):
        before = self.proc.memory_info().rss
        self.assertGreater(before, 120 * 1024 * 1024)
        payload, code = cp.trim_ram([self.token], {self.token}, confirm=True,
                                    elevated=lambda: False, purger=lambda: self.fail("no flush"))
        self.assertEqual(code, 200, payload)
        self.assertEqual([t["pid"] for t in payload["trimmed"]], [self.dummy.pid])
        after = self.proc.memory_info().rss
        self.assertLess(after, before * 0.5, (before, after))
        self.assertTrue(self.proc.is_running(), "trimming never closes a process")
        self.assertIn("temporary", payload["note"])

    def test_requires_confirm_and_listing(self):
        _, code = cp.trim_ram([self.token], {self.token}, confirm=False)
        self.assertEqual(code, 400)
        payload, _ = cp.trim_ram([self.token], set(), confirm=True)
        self.assertEqual(payload["trimmed"], [])

    def test_standby_flush_needs_admin(self):
        called = []
        payload, _ = cp.trim_ram([], set(), confirm=True, standby=True,
                                 elevated=lambda: False, purger=lambda: called.append(1) or (True, ""))
        self.assertEqual(called, [])
        self.assertIn("Administrator", payload["standby"]["message"])
        payload, _ = cp.trim_ram([], set(), confirm=True, standby=True,
                                 elevated=lambda: True, purger=lambda: called.append(1) or (True, ""))
        self.assertEqual(called, [1])
        self.assertTrue(payload["standby"]["ok"])


class RamRouteTests(unittest.TestCase):
    def test_listing_protects_the_app_and_trims_dummy(self):
        import os
        import app
        dummy = spawn_dummy(hold_mb=600)   # this machine has ~40 processes over 150 MB
        try:
            c = app.app.test_client()
            d = c.get("/api/ram/processes").get_json()
            mine = [r for r in d["processes"] if r["pid"] == dummy.pid]
            self.assertTrue(mine, "dummy (600 MB) should be among the largest working sets")
            me = [r for r in d["processes"] if r["pid"] == os.getpid()]
            if me:
                self.assertTrue(me[0]["protected"])
            r = c.post("/api/ram/trim", json={"tokens": [mine[0]["token"]], "confirm": True})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["trimmed"][0]["pid"], dummy.pid)
        finally:
            reap(dummy)


if __name__ == "__main__":
    unittest.main()
