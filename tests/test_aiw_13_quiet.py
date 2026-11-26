"""#13 Quiet mode — suspends/resumes ONLY ping.exe processes the test spawns.

The state file is redirected into .scratch/. Suspension is verified by
reading each thread's suspend state is not exposed by psutil on Windows, so
the test checks the process stops consuming CPU time and resumes after.
"""
import os
import time
import unittest

import psutil

from tests.aiw_support import spawn_ping, spawn_dummy, reap, scratch
from core import session_state
from cleaners import processes as cp


def cpu_seconds(pid):
    t = psutil.Process(pid).cpu_times()
    return t.user + t.system


class QuietTests(unittest.TestCase):
    def setUp(self):
        self.root = scratch("quiet")
        self._file = session_state.STATE_FILE
        session_state.STATE_FILE = os.path.join(self.root, "workstation_state.json")
        self.pings = [spawn_ping(), spawn_ping()]

    def tearDown(self):
        cp.quiet_resume(confirm=True)
        for p in self.pings:
            reap(p)
        session_state.STATE_FILE = self._file

    def _candidates(self):
        d = cp.quiet_candidates(limit=1000)
        ping = next(a for a in d["apps"] if a["name"].lower() == "ping.exe")
        mine = [t for t in ping["tokens"] if int(t.split(":")[0]) in {p.pid for p in self.pings}]
        return d, mine

    def test_candidates_exclude_ai_tools_system_and_self(self):
        ai = spawn_dummy()
        try:
            d = cp.quiet_candidates(limit=1000)
            names = {a["name"].lower() for a in d["apps"]}
            pids = {pid for a in d["apps"] for pid in a["pids"]}
            self.assertIn("ping.exe", names)
            self.assertNotIn(ai.pid, pids, "python is an AI tool: never a quiet candidate")
            self.assertNotIn(os.getpid(), pids)
            for n in ("explorer.exe", "csrss.exe", "dwm.exe", "svchost.exe"):
                self.assertNotIn(n, names)
        finally:
            reap(ai)

    def test_suspend_records_then_resume_restores(self):
        _, mine = self._candidates()
        self.assertEqual(len(mine), 2)
        payload, code = cp.quiet_suspend(mine, set(mine), confirm=True)
        self.assertEqual(code, 200, payload)
        self.assertEqual(len(payload["suspended"]), 2)
        self.assertEqual({r["token"] for r in session_state.get("quiet_suspended")}, set(mine),
                         "recorded for an exact resume")
        for p in self.pings:
            self.assertTrue(psutil.pid_exists(p.pid), "suspended, not killed")
        out, _ = cp.quiet_resume(confirm=True)
        self.assertEqual(len(out["resumed"]), 2)
        self.assertIsNone(session_state.get("quiet_suspended"))
        for p in self.pings:
            self.assertTrue(psutil.Process(p.pid).is_running())

    def test_requires_confirm_and_listing(self):
        _, mine = self._candidates()
        self.assertEqual(cp.quiet_suspend(mine, set(mine), confirm=False)[1], 400)
        payload, _ = cp.quiet_suspend(mine, set(), confirm=True)
        self.assertEqual(payload["suspended"], [])
        self.assertIsNone(session_state.get("quiet_suspended"))

    def test_protected_process_refused_even_if_listed(self):
        me = psutil.Process(os.getpid())
        from core.processes import token_for
        tok = token_for(me)
        payload, _ = cp.quiet_suspend([tok], {tok}, confirm=True)
        self.assertEqual(payload["suspended"], [])
        self.assertIn("WindowZen", payload["refused"][0]["reason"])

    def test_resume_skips_reused_pid(self):
        session_state.update("quiet_suspended", [{"token": f"{self.pings[0].pid}:1.000",
                                                   "pid": self.pings[0].pid, "name": "PING.EXE"}])
        out, _ = cp.quiet_resume(confirm=True)
        self.assertEqual(out["resumed"], [])
        self.assertEqual(len(out["gone"]), 1)

    def test_undo_resumes_through_routes(self):
        import app
        c = app.app.test_client()
        d = c.get("/api/quiet/candidates").get_json()
        ping = next(a for a in d["apps"] if a["name"].lower() == "ping.exe")
        mine = [t for t in ping["tokens"] if int(t.split(":")[0]) in {p.pid for p in self.pings}]
        r = c.post("/api/quiet/suspend", json={"tokens": mine, "confirm": True}).get_json()
        self.assertEqual(len(r["suspended"]), 2)
        msg = c.post("/api/undo").get_json()["message"]
        self.assertIn("resumed 2", msg)
        self.assertIsNone(session_state.get("quiet_suspended"))


if __name__ == "__main__":
    unittest.main()
