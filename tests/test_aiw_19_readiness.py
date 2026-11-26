"""#19 AI-readiness report — itemised flags, no score; inputs faked."""
import unittest
from datetime import date

from tests.aiw_support import FakePS
from scanners.readiness import readiness_report, drive_media, fastest_drive

GIB = 1024 ** 3


def gpu_rep(vram_gb=16, driver_date="2026-07-21", cuda="13.3", gpus=None):
    if gpus is None:
        gpus = [{"name": "NVIDIA GeForce RTX 5080", "vendor": "nvidia", "kind": "discrete",
                 "vram_total": vram_gb * GIB, "driver_version": "610.88", "driver_date": driver_date},
                {"name": "AMD Radeon(TM) Graphics", "vendor": "amd", "kind": "integrated",
                 "vram_total": GIB // 2, "driver_date": "2025-09-24"}]
    return {"gpus": gpus, "cuda_version": cuda}


GOOD_TH = {"overall": "good", "flags": [], "throttling_now": False}
GOOD_PF = {"overall": "good", "flags": [{"level": "good", "text": "managed"}], "commit_limit_fmt": "99 GB"}
DRIVES = [{"drive": "C:", "kind": "NVMe SSD", "free": 400 * GIB, "total": 2000 * GIB,
           "free_fmt": "400 GB", "total_fmt": "2 TB"},
          {"drive": "D:", "kind": "HDD", "free": 3000 * GIB, "total": 4000 * GIB,
           "free_fmt": "3 TB", "total_fmt": "4 TB"}]


def run(**kw):
    args = dict(gpu=gpu_rep(), pagefile=GOOD_PF, thermal=GOOD_TH, drives=DRIVES,
                ram_bytes=64 * GIB, today=date(2026, 11, 26))
    args.update(kw)
    return readiness_report(**args)


class ReadinessTests(unittest.TestCase):
    def test_itemised_flags_no_score(self):
        r = run()
        self.assertEqual([i["key"] for i in r["items"]],
                         ["gpu", "ram", "driver", "disk", "thermal", "pagefile"])
        self.assertTrue(all(i["level"] == "good" for i in r["items"]), r["items"])
        self.assertNotIn("score", r)
        self.assertTrue(all(i.get("page") for i in r["items"]))

    def test_fastest_drive_prefers_nvme_over_bigger_hdd(self):
        r = run()
        disk = next(i for i in r["items"] if i["key"] == "disk")
        self.assertIn("C: (NVMe SSD)", disk["value"])
        self.assertEqual(fastest_drive(DRIVES)["drive"], "C:")

    def test_old_driver_small_vram_low_ram(self):
        r = run(gpu=gpu_rep(vram_gb=4, driver_date="2025-01-10"), ram_bytes=8 * GIB)
        by = {i["key"]: i for i in r["items"]}
        self.assertEqual(by["gpu"]["level"], "low")
        self.assertEqual(by["ram"]["level"], "low")
        self.assertEqual(by["driver"]["level"], "low")
        self.assertIn("does not look up the latest version online", by["driver"]["text"])

    def test_32gb_installed_reads_as_good(self):
        r = run(ram_bytes=int(31.1 * GIB))
        self.assertEqual(next(i for i in r["items"] if i["key"] == "ram")["level"], "good")

    def test_gpu_less_server(self):
        r = run(gpu={"gpus": [], "cuda_version": None}, ram_bytes=32 * GIB)
        keys = [i["key"] for i in r["items"]]
        self.assertNotIn("driver", keys)
        self.assertEqual(r["items"][0]["level"], "info")
        self.assertIn("CPU/RAM workloads still apply", r["items"][0]["text"])

    def test_drive_media_mapping(self):
        from collections import namedtuple
        U = namedtuple("U", "total used free percent")
        ps = FakePS({"Get-PhysicalDisk": {
            "parts": [{"letter": "C", "disk": 0}, {"letter": "E", "disk": 1}],
            "disks": [{"id": "0", "media": "SSD", "bus": "NVMe", "name": "Samsung 990"},
                      {"id": "1", "media": "HDD", "bus": "SATA", "name": "WD Red"}]}})
        ds = drive_media(ps=ps, usage=lambda p: U(1000, 400, 600, 40.0))
        self.assertEqual([(d["drive"], d["kind"]) for d in ds], [("C:", "NVMe SSD"), ("E:", "HDD")])

    def test_live_route(self):
        import app
        r = app.app.test_client().get("/api/ai-readiness").get_json()
        self.assertTrue(r["report_only"])
        self.assertGreaterEqual(len(r["items"]), 5)


if __name__ == "__main__":
    unittest.main()
