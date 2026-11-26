"""#20 Pre-run checklist — report only; every input faked except the live
route test (read-only). Each line must point at the feature that fixes it."""
import unittest
from collections import namedtuple

from scanners.readiness import prerun_checklist

GIB = 1024 ** 3
U = namedtuple("U", "total used free percent")

GPU = {"gpus": [{"name": "RTX", "kind": "discrete", "vram_total": 16 * GIB, "vram_used": 2 * GIB}],
       "processes": [], "per_process_vram": {"available": True}, "has_gpu": True}
POWER_OK = {"on_compute_plan": True, "active": {"name": "High performance"},
            "high": {"guid": "x"}, "ultimate": None}
POWER_BAL = {"on_compute_plan": False, "active": {"name": "Balanced"},
             "high": {"guid": "x"}, "ultimate": None}
POWER_SERVER = {"on_compute_plan": False, "active": {"name": "Balanced"}, "high": None, "ultimate": None}
COOL = {"overall": "good", "flags": [], "throttling_now": False}
HOT = {"overall": "low", "throttling_now": True,
       "flags": [{"level": "low", "text": "GPU RTX: Thermal throttling is active now (88 °C)"}]}


def run(**kw):
    args = dict(drive="C:", gpu=GPU, holders=("vram", []), power=POWER_OK, thermal=COOL,
                contention_report={"contenders": [], "measured": True},
                usage=lambda p: U(1000 * GIB, 500 * GIB, 500 * GIB, 50.0))
    args.update(kw)
    return prerun_checklist(**args)


class PrerunTests(unittest.TestCase):
    def test_all_clear(self):
        r = run()
        self.assertEqual([l["status"] for l in r["lines"]], ["pass"] * 5)
        self.assertEqual(r["summary"], "All clear for a big run.")
        self.assertEqual([l["fix"] for l in r["lines"]], [17, 2, 12, 15, 3])
        self.assertTrue(r["report_only"])

    def test_each_line_warns_on_its_condition(self):
        r = run(usage=lambda p: U(1000 * GIB, 950 * GIB, 50 * GIB, 95.0),
                holders=("vram", [{"name": "python.exe", "vram_fmt": "6 GB", "likely_stale": True}]),
                power=POWER_BAL, thermal=HOT,
                contention_report={"contenders": [{"name": "chrome.exe", "vram_fmt": "1.2 GB", "vram_bytes": 1200 * 1024 ** 2},
                                                {"name": "msedgewebview2.exe", "vram_fmt": "91 MB", "vram_bytes": 91 * 1024 ** 2,
                                                 "gpu_util": 0}], "measured": True})
        self.assertEqual([l["status"] for l in r["lines"]], ["warn"] * 5)
        self.assertEqual(r["warnings"], 5)
        by = {l["key"]: l for l in r["lines"]}
        self.assertIn("below", by["disk"]["text"])
        self.assertIn("python.exe", by["vram"]["text"])
        self.assertIn("Balanced", by["power"]["text"])
        self.assertIn("88", by["thermal"]["text"])
        self.assertIn("chrome.exe", by["contention"]["text"])
        self.assertNotIn("msedgewebview2", by["contention"]["text"], "light apps are not heavy")

    def test_vram_more_than_half_used_warns(self):
        busy = dict(GPU, gpus=[dict(GPU["gpus"][0], vram_used=12 * GIB)])
        r = run(gpu=busy)
        self.assertEqual(next(l for l in r["lines"] if l["key"] == "vram")["status"], "warn")

    def test_gpu_less_server_passes_gpu_lines(self):
        r = run(gpu={"gpus": [], "processes": []}, power=POWER_SERVER,
                contention_report={"contenders": [], "measured": False})
        by = {l["key"]: l for l in r["lines"]}
        self.assertEqual(by["vram"]["status"], "pass")
        self.assertIn("No dedicated GPU", by["vram"]["text"])
        self.assertEqual(by["power"]["status"], "pass")
        self.assertIn("Windows Server", by["power"]["text"])

    def test_route_validates_drive_and_runs_live(self):
        import app
        c = app.app.test_client()
        self.assertEqual(c.get("/api/prerun-check?drive=../etc").status_code, 400)
        r = c.get("/api/prerun-check?drive=C:").get_json()
        self.assertEqual(r["drive"], "C:")
        self.assertEqual(len(r["lines"]), 5)


if __name__ == "__main__":
    unittest.main()
