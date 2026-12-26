"""v1.7 #5a System Protection helper. Nothing here runs Checkpoint-Computer,
PowerShell or UAC for real: every runner is faked and the PLANNED command
is checked."""
import base64
import os
import re
import subprocess
import unittest
from unittest import mock

import app
from core import safety, sysprotect as sp

c = app.app.test_client()
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def proc(rc, out="", err=""):
    return subprocess.CompletedProcess([], rc, stdout=out, stderr=err)


class Diagnose(unittest.TestCase):
    def d(self, **kw):
        base = dict(output="", rc=1, elevated=True, protected=True, policy=False)
        base.update(kw)
        return sp.diagnose(**base)

    def test_reasons(self):
        self.assertEqual(self.d(policy=True)["reason"], "policy")
        self.assertEqual(self.d(rc=3)["reason"], "recent_exists", "exit code 3 is locale-independent")
        self.assertEqual(self.d(protected=False)["reason"], "protection_off")
        self.assertEqual(self.d(elevated=False)["reason"], "not_admin")
        self.assertEqual(self.d()["reason"], "unknown")
        self.assertEqual(self.d(protected=None, output="System Restore is disabled")["reason"], "protection_off")

    def test_fix_offers(self):
        off = self.d(protected=False, elevated=False)
        self.assertTrue(off["can_enable"] and off["can_relaunch"])
        self.assertIn("also need WindowZen to run as administrator", sp.message(off))
        admin = self.d(elevated=False)
        self.assertEqual((admin["can_enable"], admin["can_relaunch"]), (False, True))
        recent = self.d(rc=3)
        self.assertIn("continuing is fine", sp.message(recent))
        self.assertFalse(self.d(policy=True, elevated=False)["can_relaunch"])

    def test_protection_state_from_registry(self):
        def reg(values):
            return lambda path, name: values.get(name)
        self.assertTrue(sp.protection_on("C:", reg({sp._SR_CLIENT: [r"\\?\Volume{x}\:(C%3A)"]})))
        self.assertFalse(sp.protection_on("C:", reg({sp._SR_CLIENT: [r"\\?\Volume{x}\:(D%3A)"]})))
        self.assertFalse(sp.protection_on("C:", reg({"RPSessionInterval": 0})))
        self.assertIsNone(sp.protection_on("C:", reg({"RPSessionInterval": 1})))


class RestorePoint(unittest.TestCase):
    def setUp(self):
        sp.clear()

    def test_created(self):
        r = safety.create_restore_point("t", run=lambda *a, **k: proc(0))
        self.assertEqual((r["created"], r["reason"]), (True, ""))

    def test_once_a_day_warning_is_not_reported_as_created(self):
        seen = []

        def run(cmd, **kw):
            seen.append(cmd)
            return proc(3, out="A new system restore point cannot be created because one has already been "
                               "created within the past 1440 minutes.")
        with mock.patch.object(sp, "is_elevated", return_value=True), \
                mock.patch.object(sp, "protection_on", return_value=True), \
                mock.patch.object(sp, "policy_disabled", return_value=False):
            r = safety.create_restore_point("t", run=run)
        self.assertFalse(r["created"])
        self.assertEqual(r["reason"], "recent_exists")
        self.assertIn("-WarningVariable", seen[0][-1])
        self.assertIn("exit 3", seen[0][-1])
        self.assertEqual(sp.status()["last_failure"]["reason"], "recent_exists")

    def test_specific_message_not_generic(self):
        with mock.patch.object(sp, "is_elevated", return_value=False), \
                mock.patch.object(sp, "protection_on", return_value=None), \
                mock.patch.object(sp, "policy_disabled", return_value=False):
            r = safety.create_restore_point("it's", run=lambda *a, **k: proc(1, err="Access is denied"))
        self.assertEqual(r["reason"], "not_admin")
        self.assertIn("Restart WindowZen as administrator", r["message"])
        self.assertNotIn("usually means", r["message"])

    def test_guard_batch_carries_the_diagnosis(self):
        fake = {"created": False, "message": "m", "reason": "protection_off",
                "diagnosis": {"reason": "protection_off", "can_enable": True}}
        with mock.patch.object(safety, "create_restore_point", return_value=fake):
            ok, payload = safety.guard_batch(["x"])
        self.assertFalse(ok)
        self.assertEqual((payload["status"], payload["reason"]), ("restore_point_failed", "protection_off"))
        self.assertTrue(payload["diagnosis"]["can_enable"])


class Enable(unittest.TestCase):
    def script_of(self, params):
        enc = params.rsplit(" ", 1)[1]
        return base64.b64decode(enc).decode("utf-16-le")

    def test_enable_runs_only_enable_computer_restore(self):
        calls = []

        def runner(exe, params):
            calls.append((exe, params))
            return 0, ""
        with mock.patch.object(sp, "policy_disabled", return_value=False):
            r = sp.enable("C:", runner=runner, check=lambda d: True)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(self.script_of(calls[0][1]), "Enable-ComputerRestore -Drive 'C:\\' -ErrorAction Stop")

    def test_declined_and_failed(self):
        with mock.patch.object(sp, "policy_disabled", return_value=False):
            self.assertEqual(sp.enable("C:", runner=lambda e, p: (None, "declined"))["status"], "declined")
            self.assertEqual(sp.enable("C:", runner=lambda e, p: (1, ""))["status"], "error")
            self.assertEqual(sp.enable("C:", runner=lambda e, p: (0, ""), check=lambda d: False)["status"], "error")
        with self.assertRaises(ValueError):
            sp.enable_script("C:; Disable-ComputerRestore")

    def test_relaunch(self):
        exits = []
        with mock.patch.object(sp, "is_elevated", return_value=False):
            r = sp.relaunch_as_admin(shell=lambda e, p: 42, exit_after=lambda: exits.append(1))
            self.assertEqual((r["status"], exits), ("ok", [1]))
            r = sp.relaunch_as_admin(shell=lambda e, p: 5, exit_after=lambda: exits.append(2))
            self.assertEqual((r["status"], exits), ("declined", [1]), "a declined prompt keeps the app running")
        exe, params = sp.relaunch_command()
        self.assertEqual(exe, "cmd.exe")
        self.assertIn("ping -n 4", params)

    def test_routes_need_confirm(self):
        self.assertEqual(c.post("/api/system-protection/enable", json={}).status_code, 400)
        self.assertEqual(c.post("/api/system-protection/relaunch-admin", json={}).status_code, 400)
        d = c.get("/api/system-protection/status").get_json()
        self.assertIn(d["reason"], ("protection_off", "not_admin", "recent_exists", "policy", "unknown"))


class NeverDisables(unittest.TestCase):
    BANNED = re.compile(r"Disable-ComputerRestore|vssadmin\s+delete|Delete-Shadow|SRRemoveRestorePoint"
                        r"|Win32_ShadowCopy.*Delete|DisableSR\s*=\s*1", re.I)

    def test_no_code_path_disables_protection_or_deletes_points(self):
        hits = []
        for folder in ("core", "routes", "cleaners", "scanners", "static/js"):
            for name in os.listdir(os.path.join(REPO, folder)):
                if not name.endswith((".py", ".js")):
                    continue
                with open(os.path.join(REPO, folder, name), encoding="utf-8") as f:
                    for i, line in enumerate(f, 1):
                        if self.BANNED.search(line) and "BANNED" not in line and "enable_script" not in line:
                            hits.append(f"{folder}/{name}:{i}")
        self.assertEqual(hits, [])
        rules = [str(r) for r in app.app.url_map.iter_rules() if "system-protection" in str(r)]
        self.assertEqual(sorted(rules), ["/api/system-protection/enable", "/api/system-protection/relaunch-admin",
                                         "/api/system-protection/status"])

    def test_ui_offers_the_fixes(self):
        with open(os.path.join(REPO, "static", "js", "files_text.js"), encoding="utf-8") as f:
            js = f.read()
        for text in ("Turn on System Protection", "Restart WindowZen as administrator"):
            self.assertIn(text, js)


if __name__ == "__main__":
    unittest.main()
