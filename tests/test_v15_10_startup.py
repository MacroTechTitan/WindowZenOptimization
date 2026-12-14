"""#10 Startup Manager. The registry flag and folder moves run against a fake
registry value store and .scratch folders; no real startup item is changed."""
import os
import sys
import unittest
from unittest import mock

from tests.aiw_support import scratch, write_file
from cleaners import startup as cs
from core.startup import StartupToggleError
from scanners import startup as scan

XML = """<?xml version="1.0" encoding="UTF-16"?>
<StartupData><Process Name="C:\\Apps\\Big.exe" PID="1"><CpuUsage Units="us">1500000</CpuUsage>
<DiskUsage Units="bytes">10</DiskUsage></Process>
<Process Name="C:\\Apps\\mid.exe"><CpuUsage Units="us">100</CpuUsage><DiskUsage Units="bytes">400000</DiskUsage></Process>
<Process Name="C:\\Apps\\low.exe"><CpuUsage Units="us">100</CpuUsage><DiskUsage Units="bytes">10</DiskUsage></Process>
<Process Name="C:\\Apps\\partial.exe"><CpuUsage Units="us">100</CpuUsage></Process></StartupData>"""


def item(hive="HKCU", name="Acme Chat", enabled=True, path=None, **kw):
    return {"name": name, "path": path or f'"{sys.executable}"', "hive": hive, "enabled": enabled, **kw}


class Listing(unittest.TestCase):
    def see(self, it, company="Acme", **kw):
        return scan.describe(it, company=lambda p: company, **kw)

    def test_denylist(self):
        self.assertTrue(self.see(item())["can_toggle"])
        for bad in (dict(name="Norton Security"), dict(name="Realtek Audio"), dict(name="NVIDIA Container"),
                    dict(path=r"%windir%\system32\SecurityHealthSystray.exe"), dict(path=r"C:\gone\x.exe")):
            r = self.see(item(**bad))
            self.assertFalse(r["can_toggle"], bad)
            self.assertTrue(r["system"] and r["reason"], bad)
        self.assertFalse(self.see(item(), company="Microsoft Corporation")["can_toggle"])
        self.assertFalse(self.see(item(), company="")["can_toggle"])

    def test_enabling_is_always_allowed_and_explained(self):
        r = self.see(item(enabled=False), company="Microsoft Corporation")
        self.assertTrue(r["can_toggle"])
        self.assertIn("not offer to switch it off", r["caution"])

    def test_all_users_items_need_admin(self):
        for hive in ("HKLM", "HKLM32"):
            r = self.see(item(hive), elevated=False)
            self.assertEqual((r["can_toggle"], r["needs_admin"], r["system"]), (False, True, False))
            self.assertTrue(self.see(item(hive), elevated=True)["can_toggle"])
        self.assertTrue(self.see(item("HKCU"), elevated=False)["can_toggle"])

    def test_run_once_is_report_only(self):
        self.assertFalse(self.see(item("RunOnce"))["can_toggle"])

    def test_impact_is_windows_measurement_or_nothing(self):
        levels = scan.parse_startup_info(XML.encode("utf-16"))
        self.assertEqual(levels, {os.path.normcase("C:\\Apps\\Big.exe"): "High", "c:\\apps\\mid.exe": "Medium",
                                  "c:\\apps\\low.exe": "Low"})
        self.assertEqual(scan.parse_startup_info(b"not xml"), {})
        self.assertEqual(scan.measured_impact(scratch("no-startup-info")), {})
        self.assertEqual(self.see(item())["impact"], "Not measured")
        self.assertEqual(self.see(item(), impact={os.path.normcase(sys.executable): "Low"})["impact"], "Low")


class Folder(unittest.TestCase):
    def setUp(self):
        self.live, self.held = scratch("startup-live"), scratch("startup-held")
        write_file(os.path.join(self.live, "Acme.lnk"), content=b"shortcut")

    def move(self, enabled, name="Acme.lnk"):
        cs._move_shortcut(name, "StartupUser", enabled, self.live, self.held)

    def listed(self):
        return [(i["name"], i["enabled"], i["parked"]) for i in scan.folder_items(
            {"StartupUser": self.live}, lambda s: self.held, lambda p: {}, {})]

    def test_round_trip(self):
        self.assertEqual(self.listed(), [("Acme.lnk", True, False)])
        self.move(False)
        self.assertEqual((os.listdir(self.live), self.listed()), ([], [("Acme.lnk", False, True)]))
        self.move(True)
        with open(os.path.join(self.live, "Acme.lnk"), "rb") as f:
            self.assertEqual(f.read(), b"shortcut")

    def test_never_overwrites_or_leaves_the_folder(self):
        write_file(os.path.join(self.held, "Acme.lnk"), content=b"other")
        with self.assertRaises(StartupToggleError):
            self.move(False)
        self.assertTrue(os.path.exists(os.path.join(self.live, "Acme.lnk")))
        for bad in (r"..\Acme.lnk", "", "..", r"C:\x.lnk"):
            with self.assertRaises(StartupToggleError):
                self.move(False, bad)


class Toggle(unittest.TestCase):
    def setUp(self):
        import app
        self.c = app.app.test_client()
        self.rows = [scan.describe(item(), company=lambda p: "Acme"),
                     scan.describe(item(name="Defender Helper"), company=lambda p: "Microsoft Corporation")]
        self.writes = []
        for p in (mock.patch.object(scan, "list_items", lambda sources=None: self.rows),
                  mock.patch("core.startup.set_startup_enabled", lambda *a: self.writes.append(a))):
            p.start()
            self.addCleanup(p.stop)

    def post(self, **body):
        return self.c.post("/api/startup-items/toggle", json=body)

    def test_server_enforces_the_list(self):
        self.assertEqual(self.post(name="Defender Helper", hive="HKCU", enabled=False).status_code, 403)
        self.assertEqual(self.post(name="Unknown", hive="HKLM", enabled=True, path="evil.exe").status_code, 404)
        self.assertEqual(self.post(name="Acme Chat", hive="HKXX", enabled=False).status_code, 400)
        self.assertEqual(self.writes, [])

    def test_disable_then_undo(self):
        self.assertEqual(self.post(name="Acme Chat", hive="HKCU", enabled=False).status_code, 200)
        self.assertEqual(self.writes[-1][:3], ("Acme Chat", "HKCU", False))
        self.assertEqual(self.c.post("/api/undo").status_code, 200)
        self.assertEqual(self.writes[-1], ("Acme Chat", "HKCU", True, self.rows[0]["path"]))

    def test_scan_everything_uses_the_same_denylist(self):
        from cleaners import everything
        _out, plans = everything._scan_startup()
        self.assertEqual(list(plans), ["startup:HKCU:Acme Chat"])


if __name__ == "__main__":
    unittest.main()
