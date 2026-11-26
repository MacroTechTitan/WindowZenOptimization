"""#17 Disk-fills-mid-run guard — a fake disk_usage that "fills up" drives
the watcher; nothing is written to or deleted from any real drive."""
import time
import unittest
from collections import namedtuple

from scanners.disk_guard import DiskWatch, drives, GIB

Usage = namedtuple("Usage", "total used free percent")


class FakeDisk:
    def __init__(self, total, free, step):
        self.total, self.free, self.step = total, free, step

    def __call__(self, path):
        self.free = max(0, self.free - self.step)
        return Usage(self.total, self.total - self.free, self.free, 100 * (1 - self.free / self.total))


def wait_for(fn, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return None


class DiskGuardTests(unittest.TestCase):
    def setUp(self):
        self.w = DiskWatch()

    def tearDown(self):
        self.w.stop()

    def test_threshold_is_larger_of_gb_and_pct(self):
        disk = FakeDisk(total=1000 * GIB, free=500 * GIB, step=0)
        st = self.w.start("Z:\\", threshold_gb=10, threshold_pct=5, interval=0.05, usage=disk)
        self.assertEqual(st["threshold_bytes"], 50 * GIB)        # 5% of 1 TB > 10 GB

    def test_alerts_before_full_then_at_threshold(self):
        disk = FakeDisk(total=100 * GIB, free=30 * GIB, step=1 * GIB)
        self.w.start("Z:\\", threshold_gb=10, threshold_pct=0, interval=0.05, usage=disk)
        early = wait_for(lambda: next((a for a in self.w.status()["alerts"] if a["level"] == "watch"), None))
        self.assertIsNotNone(early, "early warning from the fill rate")
        self.assertIn("will reach", early["message"])
        hit = wait_for(lambda: next((a for a in self.w.status()["alerts"] if a["level"] == "low"), None))
        self.assertIsNotNone(hit)
        self.assertIn("at or below", hit["message"])
        self.assertEqual(self.w.status()["level"], "low")

    def test_steady_drive_stays_good_and_stop_works(self):
        disk = FakeDisk(total=100 * GIB, free=80 * GIB, step=0)
        self.w.start("Z:\\", threshold_gb=10, threshold_pct=0, interval=0.05, usage=disk)
        wait_for(lambda: self.w.status()["last_check"])
        self.assertEqual(self.w.status()["level"], "good")
        self.assertEqual(self.w.status()["alerts"], [])
        st = self.w.stop()
        self.assertFalse(st["watching"])
        self.assertFalse(self.w._thread.is_alive())

    def test_real_drives_listing_is_read_only(self):
        ds = drives()
        self.assertTrue(any(d["drive"].upper().startswith("C:") for d in ds))

    def test_routes_validate_and_stop(self):
        import app
        c = app.app.test_client()
        r = c.get("/api/disk-guard").get_json()
        self.assertIn("Nothing is ever deleted".lower(), r["note"].lower())
        self.assertEqual(c.post("/api/disk-guard/watch", json={"drive": "Q:"}).status_code, 400)
        ok = c.post("/api/disk-guard/watch", json={"drive": "C:", "threshold_gb": 1, "threshold_pct": 0})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.get_json()["watch"]["watching"])
        self.assertFalse(c.post("/api/disk-guard/stop").get_json()["watch"]["watching"])


if __name__ == "__main__":
    unittest.main()
