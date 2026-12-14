"""#6 drives. Optimize-Volume is never run: the PowerShell runner is a stub."""
import time
import unittest
from unittest import mock

from tests.aiw_support import FakePS, FakeRun
from scanners import drives

TRIM_ON = {("fsutil",): (0, "NTFS DisableDeleteNotify = 0  (Allows TRIM)\nReFS DisableDeleteNotify = 0")}


def drive(letter="C", media="SSD", **kw):
    return {"letter": letter, "media": media, "fs": "NTFS", "size": 1000, "free": 50, "health": "Healthy",
            "model": "Test", "disk": "0", **kw}


def report(*rows, trim=TRIM_ON):
    return drives.report(FakePS({"Get-PhysicalDisk": {"ok": True, "drives": list(rows)}}), FakeRun(trim))


class Report(unittest.TestCase):
    def test_types_health_and_actions(self):
        d = report(drive(), drive("D", "HDD", health="Warning", free=900), drive("E", "Unspecified", health=""))
        c, hdd, usb = d["drives"]
        self.assertEqual((c["type"], c["health"], c["trim"], c["can_retrim"], c["low_space"]),
                         ("SSD", "OK", "On", True, True))
        self.assertEqual((hdd["health"], hdd["can_retrim"], hdd["can_analyze"]), ("Warning", False, True))
        self.assertEqual((usb["type"], usb["health"], usb["can_retrim"]), ("Not reported", "Not reported", False))

    def test_missing_values_are_not_invented(self):
        c = report(drive(), trim={})["drives"][0]
        self.assertEqual((c["wear_percent"], c["temperature_c"], c["trim"], c["can_retrim"]),
                         (None, None, "Could not be read", False))

    def test_trim_setting(self):
        self.assertFalse(drives.trim_enabled(FakeRun({("fsutil",): (0, "DisableDeleteNotify = 1")})))


class Actions(unittest.TestCase):
    def test_retrim_outcomes(self):
        ran = []

        def ok(script):
            ran.append(script)
            return 0, "", ""
        self.assertTrue(drives.retrim("C", ok)[0])
        self.assertIn("Optimize-Volume -DriveLetter C -ReTrim", ran[0])
        self.assertNotIn("Defrag", ran[0])
        self.assertIn("administrator", drives.retrim("C", lambda s: (1, "", "Access denied"))[1])
        for bad in ("", "C:", "C; calc", "c"):
            self.assertFalse(drives.retrim(bad, ok)[0])
        self.assertEqual(len(ran), 1)
        self.assertEqual(drives.analyze("D", lambda s: (0, "7", "")),
                         (True, "Drive D: 7% fragmented. Windows defragments hard disks on its own schedule."))
        self.assertFalse(drives.analyze("D", lambda s: (0, "", ""))[0])

    def test_only_applicable_drives_and_confirm(self):
        import app
        c = app.app.test_client()
        rep = report(drive(), drive("D", "HDD"))
        self.assertEqual(c.post("/api/drives/job", json={"action": "retrim", "letters": ["C"]}).status_code, 400)
        calls = []
        with mock.patch.object(drives, "report", lambda: rep), \
                mock.patch.object(drives, "retrim", lambda x: calls.append(x) or (True, "ok")):
            body = {"action": "retrim", "confirm": True}
            self.assertEqual(c.post("/api/drives/job", json={**body, "letters": ["D"]}).status_code, 409)
            self.assertEqual(c.post("/api/drives/job", json={**body, "letters": ["C", "D"]}).status_code, 200)
            end = time.time() + 10
            while drives.job()["status"] == "running" and time.time() < end:
                time.sleep(0.02)
        self.assertEqual((calls, drives.job()["status"]), (["C"], "done"))


if __name__ == "__main__":
    unittest.main()
