"""#2 VRAM reclaimer — tested ONLY against a dummy process this test spawns.

On this machine the dummy cannot reliably hold VRAM (no GPU framework is
assumed), so it holds RAM and the route runs in its GPU-less RAM mode, which
is the spec's fallback. No real user process is ever selected.
"""
import os
import unittest

import psutil

from tests.aiw_support import spawn_dummy, reap
from cleaners import processes as cp
from core.processes import token_for, protection_reason


def no_gpu_report(**kw):
    return {"gpus": [], "has_gpu": False, "empty_state": "No dedicated GPU detected — CPU/RAM features still apply.",
            "per_process_vram": {"available": False}, "processes": []}


class TerminateTests(unittest.TestCase):
    def setUp(self):
        self.dummy = spawn_dummy(hold_mb=40)
        self.proc = psutil.Process(self.dummy.pid)
        self.token = token_for(self.proc)

    def tearDown(self):
        reap(self.dummy)

    def test_requires_confirm(self):
        payload, code = cp.terminate([self.token], {self.token}, confirm=False)
        self.assertEqual(code, 400)
        self.assertTrue(self.proc.is_running())

    def test_refuses_token_not_in_server_listing(self):
        payload, code = cp.terminate([self.token], set(), confirm=True)
        self.assertEqual(code, 200)
        self.assertEqual(payload["terminated"], [])
        self.assertIn("not in the current list", payload["refused"][0]["reason"])
        self.assertTrue(self.proc.is_running())

    def test_refuses_reused_pid(self):
        forged = f"{self.dummy.pid}:{self.proc.create_time() - 1000:.3f}"
        payload, _ = cp.terminate([forged], {forged}, confirm=True)
        self.assertEqual(payload["terminated"], [])
        self.assertIn("exited", payload["refused"][0]["reason"])
        self.assertTrue(self.proc.is_running())

    def test_terminates_selected_dummy_and_logs_it(self):
        from core.state import undo_log
        payload, code = cp.terminate([self.token], {self.token}, confirm=True)
        self.assertEqual(code, 200)
        self.assertEqual([d["pid"] for d in payload["terminated"]], [self.dummy.pid])
        self.assertFalse(psutil.pid_exists(self.dummy.pid) and self.proc.is_running())
        self.assertEqual(undo_log[-1]["type"], "process_kill")

    def test_access_denied_is_reported_not_escalated_without_opt_in(self):
        calls = []

        class Denied:
            pid = self.dummy.pid
            def terminate(self): raise psutil.AccessDenied(self.pid)
        orig_resolve, orig_prot, orig_desc = cp.resolve_token, cp.protection_reason, cp.describe
        cp.resolve_token = lambda t: (Denied(), "")
        cp.protection_reason = lambda p, o, u: ""
        cp.describe = lambda p: {"pid": p.pid, "token": self.token, "name": "dummy.exe"}
        try:
            payload, _ = cp.terminate([self.token], {self.token}, confirm=True,
                                      elevator=lambda pid, ct: calls.append(pid) or (True, "x"))
            self.assertEqual(calls, [], "must not elevate unless the user opted in")
            self.assertEqual(len(payload["needs_elevation"]), 1)
            payload, _ = cp.terminate([self.token], {self.token}, confirm=True, elevate=True,
                                      elevator=lambda pid, ct: calls.append(pid) or (True, "x"))
            self.assertEqual(calls, [self.dummy.pid])
        finally:
            cp.resolve_token, cp.protection_reason, cp.describe = orig_resolve, orig_prot, orig_desc


class ProtectionTests(unittest.TestCase):
    def test_own_process_and_system_processes_are_protected(self):
        me = psutil.Process(os.getpid())
        self.assertIn("WindowZen", protection_reason(me))
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() in ("csrss.exe", "explorer.exe", "lsass.exe"):
                self.assertNotEqual(protection_reason(p), "")


class RouteTests(unittest.TestCase):
    def test_list_then_terminate_dummy_through_routes(self):
        import app
        import routes.gpu as rg
        dummy = spawn_dummy(hold_mb=40)
        orig = rg.gpu_status
        rg.gpu_status = no_gpu_report
        try:
            c = app.app.test_client()
            listing = c.get("/api/vram/holders").get_json()
            self.assertEqual(listing["mode"], "ram")
            mine = [r for r in listing["processes"] if r["pid"] == dummy.pid]
            self.assertEqual(len(mine), 1, "dummy python process should be listed")
            self.assertFalse(mine[0]["protected"])
            self.assertTrue(mine[0]["likely_stale"], "orphaned python worker should be flagged")
            self.assertIn("orphaned", mine[0]["stale_reasons"][0])
            me = [r for r in listing["processes"] if r["pid"] == os.getpid()]
            self.assertTrue(me and me[0]["protected"], "the app itself must be protected")
            r = c.post("/api/vram/terminate", json={"tokens": [mine[0]["token"]], "confirm": True})
            self.assertEqual(r.status_code, 200)
            self.assertEqual([d["pid"] for d in r.get_json()["terminated"]], [dummy.pid])
            undo = c.post("/api/undo").get_json()
            self.assertIn("Cannot undo", undo["message"])
        finally:
            rg.gpu_status = orig
            reap(dummy)


if __name__ == "__main__":
    unittest.main()
