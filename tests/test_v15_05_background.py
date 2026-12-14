"""#5 background audit. Service changes run against a fake sc.exe. The only
real task touched is one this test creates and deletes."""
import os
import subprocess
import sys
import unittest
import uuid
from unittest import mock

from tests.aiw_support import FakePS
from core.appdata import state_get, state_set
from core.state import undo_log
from scanners import background as bg
from cleaners import background as cb
from scanners.network import run_cmd

EXE = sys.executable


def svc(name="AcmeHelper", display="Acme Helper", start=2, delayed=False, command=None, depends=(), pid=None):
    return {"name": name, "display": display, "command": command or f'"{EXE}" -x', "status": "running",
            "pid": pid, "reg": {"start": start, "delayed": delayed, "depends": list(depends)}}


class Audit(unittest.TestCase):
    def one(self, company="Acme Corp", **kw):
        rows = bg.audit_services([svc(**kw)], company=lambda p: company)
        return rows[0] if rows else None

    def test_offers_only_plain_third_party_auto_services(self):
        self.assertTrue(self.one()["offer"])
        self.assertFalse(self.one(start=3)["offer"])
        self.assertFalse(self.one(company="")["offer"], "unknown publisher: leave alone")
        self.assertIsNone(self.one(company="Microsoft Corporation"))
        self.assertIsNone(self.one(command=r"C:\Windows\System32\svchost.exe -k netsvcs"))

    def test_denylist(self):
        for name in ("WinDefend", "wuauserv", "BITS", "Audiosrv", "Dhcp"):
            self.assertFalse(self.one(name=name)["offer"], name)
        for display in ("Norton Security", "Contoso VPN Agent", "Realtek Audio Service", "NVIDIA Display Container",
                        "Acronis Backup", "TeamViewer", "Synaptics Touchpad", "Bitdefender Agent", "Acme Driver Host"):
            self.assertFalse(self.one(display=display)["offer"], display)

    def test_dependency_is_not_offered(self):
        rows = bg.audit_services([svc("Base", "Base"), svc("Top", "Top", depends=["base"])],
                                 company=lambda p: "Acme")
        self.assertEqual({r["name"]: r["offer"] for r in rows}, {"Base": False, "Top": True})

    def test_tasks(self):
        def t(name, execute=EXE, **kw):
            return {"name": name, "path": "\\", "state": "Ready", "author": "", "execute": execute,
                    "actions": 1, "triggers": ["MSFT_TaskLogonTrigger"], **kw}
        ps = FakePS({"Get-ScheduledTask": {"ok": True, "tasks": [
            t("Acme Update"), t("MTT WindowZen Maintenance"), t("Gone", r"C:\nope\x.exe"),
            t("Off", state="Disabled"), t("Acme Firewall"), t("Two", actions=2)]}})
        rows, ok = bg.audit_tasks(ps, company=lambda p: "Acme")
        self.assertTrue(ok)
        self.assertEqual([r["display"] for r in rows if r["offer"]], ["Acme Update"])
        self.assertIn("security fixes", next(r for r in rows if r["offer"])["caution"])
        self.assertFalse(bg.audit_tasks(FakePS())[1])


class FakeSc:
    """sc.exe + the registry values it would change."""
    def __init__(self, start=2, delayed=False, deny=False):
        self.reg = {"start": start, "delayed": delayed, "depends": []}
        self.deny, self.calls = deny, []

    def run(self, args, timeout=30):
        self.calls.append(args)
        if self.deny:
            return 5, "[SC] OpenService FAILED 5:\n\nAccess is denied."
        self.reg = {"start": {"auto": 2, "delayed-auto": 2, "demand": 3}[args[4]],
                    "delayed": args[4] == "delayed-auto", "depends": []}
        return 0, "SUCCESS"


class Toggle(unittest.TestCase):
    KEY = "service:AcmeHelper"

    def setUp(self):
        state_set(bg.PRIOR_KEY, None)
        undo_log.clear()
        self.offered = {self.KEY: {"offer": True, "display": "Acme Helper"},
                        "service:WinDefend": {"offer": False, "reason": "critical Windows service", "display": "x"}}

    tearDown = setUp

    def toggling(self, sc):
        return mock.patch.object(bg, "service_registry", lambda n: dict(sc.reg))

    def test_exact_restore_including_delayed_start(self):
        for delayed in (False, True):
            sc = FakeSc(delayed=delayed)
            with self.toggling(sc):
                self.assertEqual(cb.apply([self.KEY], "disable", self.offered, sc.run)["status"], "ok")
                self.assertEqual(sc.reg["start"], 3)
                self.assertEqual(bg.disabled_by_app()[0]["key"], self.KEY)
                self.assertEqual(cb.apply([self.KEY], "restore", run=sc.run)["status"], "ok")
            self.assertEqual((sc.reg["start"], sc.reg["delayed"]), (2, delayed))
            self.assertEqual(bg.disabled_by_app(), [])

    def test_refuses_what_the_audit_does_not_offer(self):
        sc = FakeSc()
        with self.toggling(sc):
            r = cb.apply(["service:WinDefend", "service:Unlisted"], "disable", self.offered, sc.run)
        self.assertEqual((r["done"], len(r["errors"]), sc.calls), ([], 2, []))

    def test_access_denied_changes_and_records_nothing(self):
        sc = FakeSc(deny=True)
        with self.toggling(sc):
            r = cb.apply([self.KEY], "disable", self.offered, sc.run)
        self.assertIn("administrator", r["errors"][0]["error"])
        self.assertEqual((bg.disabled_by_app(), undo_log), ([], []))

    def test_routes_need_confirm(self):
        import app
        c = app.app.test_client()
        for url in ("/api/background/disable", "/api/background/restore"):
            self.assertEqual(c.post(url, json={"keys": [self.KEY]}).status_code, 400)
            self.assertEqual(c.post(url, json={"confirm": True}).status_code, 400)


@unittest.skipUnless(os.name == "nt", "Windows only")
class RealTask(unittest.TestCase):
    """Round trip on a task this test created (never due to run)."""

    def setUp(self):
        self.name = f"\\WZTest-{uuid.uuid4().hex[:8]}"
        r = subprocess.run(["schtasks", "/Create", "/TN", self.name, "/TR", "cmd.exe /c exit", "/SC", "ONCE",
                            "/ST", "00:00", "/SD", "01/01/2099"], capture_output=True, text=True)
        if r.returncode:
            self.skipTest("cannot create a task here: " + (r.stderr or r.stdout).strip())
        self.addCleanup(subprocess.run, ["schtasks", "/Delete", "/TN", self.name, "/F"], capture_output=True)

    def test_round_trip(self):
        key = "task:" + self.name
        row = {"offer": True, "display": self.name}
        self.assertIs(cb.task_enabled(self.name), True)
        cb.disable(key, {key: row}, run_cmd)
        self.assertIs(cb.task_enabled(self.name), False)
        self.assertEqual(state_get(bg.PRIOR_KEY)[key]["prior"], {"enabled": True})
        cb.restore(key, run_cmd)
        self.assertIs(cb.task_enabled(self.name), True)


if __name__ == "__main__":
    unittest.main()
