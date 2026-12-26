"""#14 scheduled maintenance. The app's own task is never created here; one
test registers a task under its own random name that runs nothing, and deletes it."""
import os
import unittest
import uuid
import xml.etree.ElementTree as ET
from unittest import mock

from tests.aiw_support import FakePS, FakeRun
from cleaners import maintenance as m
from scanners.network import run_cmd

SID = "S-1-5-21-1-2-3-1001"
XML = ("<Task><Triggers><CalendarTrigger><StartBoundary>2026-12-01T09:30:00</StartBoundary><ScheduleByWeek>"
       "<DaysOfWeek>\n <Friday /></DaysOfWeek></ScheduleByWeek></CalendarTrigger></Triggers></Task>")


def found(args="temp,trim"):
    return FakePS({m.TASK: {"ok": True, "found": True, "enabled": True, "arguments": f"{m.FLAG} {args}",
                            "xml": XML, "result": 0, "last": "", "next": "2026-12-18 09:30"}})


class Definition(unittest.TestCase):
    def test_only_the_three_safe_actions(self):
        self.assertEqual(set(m.ACTIONS), {"temp", "trim", "bin", "backup"})
        for bad in ("", "uninstall", "temp,services", "temp --x"):
            with self.assertRaises(ValueError):
                m.parse_actions(bad)

    def test_values_are_validated(self):
        good = (["trim", "temp"], "weekly", "Friday", "09:30", SID, r"C:\A & B\x.exe")
        root = ET.fromstring(m.build_xml(*good).replace('encoding="UTF-16"', ""))
        text = {e.tag.rsplit("}", 1)[-1]: e.text for e in root.iter()}
        self.assertEqual(text["Arguments"], f"{m.FLAG} temp,trim")
        self.assertEqual((text["Command"], text["RunLevel"]), (r"C:\A & B\x.exe", "HighestAvailable"))
        for i, bad in ((1, "daily"), (2, "Friday/><x"), (3, "9:30"), (3, "25:00"), (4, "")):
            args = list(good)
            args[i] = bad
            with self.assertRaises(ValueError):
                m.build_xml(*args)
        with self.assertRaises(ValueError):
            m.build_xml(["temp"], "monthly", "31", "09:30", SID, "x")


class Schedule(unittest.TestCase):
    def test_not_offered_without_the_installed_elevated_app(self):
        run = FakeRun()
        self.assertIn("installed app", m.create(["temp"], "weekly", "Friday", "09:30", run)["message"])
        with mock.patch.object(m.sys, "frozen", True, create=True), mock.patch.object(m, "is_elevated", lambda: False), \
                mock.patch.object(m.sys, "executable", os.path.join(os.environ["ProgramFiles"], "MTT", "a.exe")):
            self.assertIn("administrator", m.create(["temp"], "weekly", "Friday", "09:30", run)["message"])
        self.assertEqual(run.calls, [])

    def test_create_is_read_back(self):
        run = FakeRun({("whoami.exe",): (0, f'"pc\\u","{SID}"'), ("schtasks.exe", "/Create"): (0, "")})
        with mock.patch.object(m, "unavailable", lambda: ""):
            r = m.create(["temp", "trim"], "weekly", "Friday", "09:30", run, found())
            self.assertEqual((r["status"], r["schedule"]["next"]), ("ok", "2026-12-18 09:30"))
            self.assertEqual((r["schedule"]["day"], r["schedule"]["time"]), ("Friday", "09:30"))
            r = m.create(["bin"], "weekly", "Friday", "09:30", run, found())
            self.assertEqual(r["status"], "error")      # Windows holds something else

    def test_off_by_default_and_remove_when_absent(self):
        run, none = FakeRun(), FakePS({m.TASK: {"ok": True, "found": False}})
        self.assertFalse(m.status(none)["scheduled"])
        self.assertEqual(m.remove(run, none)["status"], "ok")
        self.assertEqual(run.calls, [])

    def test_uninstallers_remove_the_same_task(self):
        for f in ("installer.nsi", "installer.iss"):
            with open(f, encoding="utf-8") as fh:
                self.assertIn(f'/Delete /TN ""{m.TASK}""' if f.endswith("iss") else f'/Delete /TN "{m.TASK}"', fh.read())

    def test_real_round_trip_with_a_task_that_runs_nothing(self):
        name = f"MTT WindowZen Test {uuid.uuid4().hex[:8]}"
        xml = m.build_xml(["temp"], "monthly", "15", "09:30", m._sid(run_cmd), "rundll32.exe", level="LeastPrivilege")
        ok, out = m.register(xml, name)
        self.addCleanup(run_cmd, ["schtasks.exe", "/Delete", "/TN", name, "/F"], 30)
        if not ok:
            self.skipTest(f"Windows refused a task for this account: {out}")
        s = m.status(name=name)
        self.assertEqual((s["frequency"], s["day"], s["time"], s["actions"]), ("monthly", "15", "09:30", ["temp"]))
        self.assertIn("-15 09:30", s["next"])
        self.assertEqual(m.remove(name=name)["status"], "ok")
        self.assertFalse(m.status(name=name)["scheduled"])


class UnattendedRun(unittest.TestCase):
    def run_it(self, arg, **results):
        calls, rows = [], []

        def step(name):
            def go():
                calls.append(name)
                r = results.get(name, (True, "done"))
                if isinstance(r, Exception):
                    raise r
                return r
            return go
        with mock.patch.multiple(m, _temp=step("temp"), _trim=step("trim"), _bin=step("bin")), \
                mock.patch.object(m.audit, "record", lambda *a, **k: rows.append(a)):
            return m.run(arg), calls, rows

    def test_runs_only_what_was_chosen_and_logs_each(self):
        code, calls, rows = self.run_it("temp,trim")
        self.assertEqual((code, calls, len(rows)), (0, ["temp", "trim"], 2))
        code, calls, rows = self.run_it("temp,uninstall")
        self.assertEqual((code, calls, rows[0][2]), (2, [], "failed"))

    def test_a_failure_is_logged_and_does_not_stop_the_rest(self):
        code, calls, rows = self.run_it("temp,trim,bin", temp=OSError("x"))
        self.assertEqual((code, calls), (1, ["temp", "trim", "bin"]))
        self.assertEqual([r[2] for r in rows], ["failed", "completed", "completed"])

    def test_temp_step_uses_the_unattended_allowlist(self):
        with mock.patch("cleaners.runner.run_system_clean") as clean:
            m._temp()
        clean.assert_called_once_with(scheduled=True)

    def test_routes_need_confirm(self):
        import app
        c = app.app.test_client()
        with mock.patch("cleaners.maintenance.create") as create, mock.patch("cleaners.maintenance.remove") as remove:
            self.assertEqual(c.post("/api/schedule/set", json={"actions": ["temp"]}).status_code, 400)
            self.assertEqual(c.post("/api/schedule/set", json={"confirm": True}).status_code, 400)
            self.assertEqual(c.post("/api/schedule/remove", json={}).status_code, 400)
        self.assertFalse(create.called or remove.called)


if __name__ == "__main__":
    unittest.main()
