"""Pre-release hardening: the #2 VRAM reclaimer can never select or kill a
benign process (explorer.exe, this app, a system/service process).

SAFETY OF THIS TEST: psutil.Process.terminate/kill and the elevation path are
replaced with recorders for the whole test, so even if protection regressed
nothing real could be killed — the test would simply fail.
"""
import os
import unittest
from unittest import mock

import psutil

from cleaners import processes as cp
from core.processes import token_for, protection_reason, ai_label, CRITICAL_NAMES


def _find(pred):
    for p in psutil.process_iter(["name"]):
        try:
            if pred(p):
                return p
        except (psutil.Error, OSError):
            continue
    return None


def benign_targets():
    """explorer.exe, this test process (stands in for the app), and a
    session-0 / SYSTEM service process. Missing ones are skipped."""
    out = {"self": psutil.Process(os.getpid())}
    ex = _find(lambda p: (p.info["name"] or "").lower() == "explorer.exe")
    if ex:
        out["explorer.exe"] = ex
    svc = _find(lambda p: (p.info["name"] or "").lower() == "svchost.exe")
    if svc:
        out["svchost.exe"] = svc
    # A system process whose name is NOT on the denylist, to prove the
    # session-0 / other-user checks hold on their own.
    me = cp.current_user()

    def not_mine(p):
        try:
            return (p.username() or "").lower() != (me or "").lower()
        except psutil.AccessDenied:
            return True
    other = _find(lambda p: (p.info["name"] or "").lower() not in CRITICAL_NAMES
                  and p.pid not in (0, 4) and not_mine(p))
    if other:
        out[f"service:{other.info['name']}"] = other
    return out


class _NoKill:
    """Patch every kill route; record any attempt."""
    def __enter__(self):
        self.calls = []
        rec = lambda kind: (lambda proc, *a, **k: self.calls.append((kind, proc.pid)))
        self._patches = [mock.patch.object(psutil.Process, "terminate", rec("terminate")),
                         mock.patch.object(psutil.Process, "kill", rec("kill")),
                         mock.patch.object(psutil.Process, "suspend", rec("suspend"))]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


class BenignNeverKilled(unittest.TestCase):
    def setUp(self):
        self.targets = benign_targets()
        self.assertIn("self", self.targets)

    def test_every_benign_process_is_protected(self):
        for label, p in self.targets.items():
            with self.subTest(label):
                self.assertNotEqual(protection_reason(p), "", f"{label} must be protected")

    def test_terminate_refuses_benign_even_if_listed_and_confirmed(self):
        """Worst case: the tokens are forced into the server allowlist and the
        request is confirmed with elevation. Nothing may be touched."""
        tokens = {token_for(p): label for label, p in self.targets.items()}
        elevations = []
        with _NoKill() as nk:
            payload, code = cp.terminate(list(tokens), set(tokens), confirm=True, elevate=True,
                                         elevator=lambda pid, ct: elevations.append(pid) or (True, ""))
        self.assertEqual(code, 200)
        self.assertEqual(nk.calls, [], "no terminate/kill call may reach a benign process")
        self.assertEqual(elevations, [], "no elevated taskkill may be launched")
        self.assertEqual(payload["terminated"], [])
        self.assertEqual({r["token"] for r in payload["refused"]}, set(tokens))
        for p in self.targets.values():
            self.assertTrue(p.is_running())

    def test_listing_marks_benign_protected_and_route_never_allows_them(self):
        """Feed a GPU report claiming the benign processes hold VRAM: they are
        listed only as protected rows, and the route's allowlist excludes them."""
        import app
        import routes.gpu as rg
        fake = {"has_gpu": True, "per_process_vram": {"available": True},
                "processes": [{"pid": p.pid, "vram_bytes": 4 << 30, "gpu_util": 0}
                              for p in self.targets.values()]}
        with mock.patch.object(rg, "gpu_status", lambda **kw: fake), _NoKill() as nk:
            c = app.app.test_client()
            listing = c.get("/api/vram/holders").get_json()
            rows = {r["pid"]: r for r in listing["processes"]}
            for label, p in self.targets.items():
                with self.subTest(label):
                    if p.pid in rows:
                        self.assertTrue(rows[p.pid]["protected"], f"{label} listed as selectable")
            self.assertFalse(rg._last_holders["tokens"] & {token_for(p) for p in self.targets.values()})
            r = c.post("/api/vram/terminate",
                       json={"tokens": [token_for(p) for p in self.targets.values()],
                             "confirm": True, "elevate": True}).get_json()
            self.assertEqual(r["terminated"], [])
            self.assertEqual(nk.calls, [])

    def test_nothing_is_ever_preselected_or_acted_on_without_tokens(self):
        with _NoKill() as nk:
            for tokens in (None, [], [""]):
                payload, code = cp.terminate(tokens, {"1:1"}, confirm=True)
                self.assertEqual(code, 400)
            payload, code = cp.terminate(["1:1"], {"1:1"}, confirm=False)
            self.assertEqual(code, 400)
        self.assertEqual(nk.calls, [])

    def test_matching_is_exact_never_substring(self):
        # The denylist and AI-tool recognition compare whole image names.
        for name in ("notpython.exe", "python-helper.exe", "mypython.exe", "nodejs-tool.exe"):
            self.assertFalse(ai_label(name)[0], name)
        self.assertTrue(ai_label("python.exe")[0])
        fake = mock.Mock(pid=99999)
        fake.name.return_value = "Explorer.EXE"
        self.assertIn("system process", protection_reason(fake, own=set(), user="x"))


class ElevatedRetryStalePid(unittest.TestCase):
    """The 'Retry as Administrator' path must never stop a process other than
    the one the user selected, even if the PID is reused while the UAC prompt
    is open. Tested only against a dummy process this test spawns."""

    def setUp(self):
        from tests.aiw_support import spawn_dummy
        self.dummy = spawn_dummy(hold_mb=1)
        self.proc = psutil.Process(self.dummy.pid)
        self.token = token_for(self.proc)

    def tearDown(self):
        from tests.aiw_support import reap
        reap(self.dummy)

    def _denied(self):
        pid = self.dummy.pid

        class Denied:
            def __init__(self):
                self.pid = pid

            def terminate(self):
                raise psutil.AccessDenied(pid)
        return Denied()

    def test_refuses_before_uac_when_start_time_changed(self):
        """The process exited and its PID now belongs to something else:
        identity re-check fails, so no elevation is ever requested."""
        elevations, calls = [], iter([(self._denied(), ""), (None, "that process has exited "
                                                             "(its ID now belongs to another program)")])
        with mock.patch.object(cp, "resolve_token", lambda t: next(calls)), \
             mock.patch.object(cp, "protection_reason", lambda p, o, u: ""), \
             mock.patch.object(cp, "describe", lambda p: {"pid": p.pid, "name": "dummy.exe"}):
            payload, _ = cp.terminate([self.token], {self.token}, confirm=True, elevate=True,
                                      elevator=lambda pid, ct: elevations.append(pid) or (True, ""))
        self.assertEqual(elevations, [], "a stale PID must never reach the elevated kill")
        self.assertEqual(payload["elevated"], [])
        self.assertIn("exited", payload["refused"][0]["reason"])

    def test_elevator_receives_the_tokens_start_time(self):
        got = []
        with mock.patch.object(cp, "resolve_token", lambda t: (self._denied(), "")), \
             mock.patch.object(cp, "protection_reason", lambda p, o, u: ""), \
             mock.patch.object(cp, "describe", lambda p: {"pid": p.pid, "name": "dummy.exe"}):
            cp.terminate([self.token], {self.token}, confirm=True, elevate=True,
                         elevator=lambda pid, ct: got.append((pid, ct)) or (True, ""))
        self.assertEqual(got, [(self.dummy.pid, float(self.token.split(":", 1)[1]))])

    @unittest.skipUnless(os.name == "nt", "PowerShell check is Windows-only")
    def test_elevated_script_only_stops_exact_start_time(self):
        """Run the exact script the elevated step runs (here unelevated, on
        our own dummy): a mismatched start time leaves it alive; the real
        start time stops it."""
        import subprocess
        ct = self.proc.create_time()

        def run(script):
            return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
                                   "-Command", script], capture_output=True, timeout=60).returncode

        rc = run(cp.elevated_kill_script(self.dummy.pid, ct - 5))
        self.assertEqual(rc, cp.ELEVATED_STALE)
        self.assertTrue(self.proc.is_running(), "stale start time must not stop the process")
        rc = run(cp.elevated_kill_script(self.dummy.pid, ct))
        self.assertEqual(rc, 0)
        self.proc.wait(timeout=10)
        self.assertFalse(self.proc.is_running())


if __name__ == "__main__":
    unittest.main()
