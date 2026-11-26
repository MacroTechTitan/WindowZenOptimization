"""#16 AI process dashboard — report only. A dummy python process the test
spawns must appear with RAM; a faked GPU report supplies its VRAM by PID."""
import unittest

from tests.aiw_support import spawn_dummy, reap
from scanners.ai_processes import ai_processes

MB = 1024 * 1024


class AiProcessTests(unittest.TestCase):
    def setUp(self):
        self.dummy = spawn_dummy(hold_mb=60)

    def tearDown(self):
        reap(self.dummy)

    def test_lists_dummy_with_ram_and_joined_vram_sorted_first(self):
        fake_gpu = {"has_gpu": True, "per_process_vram": {"available": True, "note": "test"},
                    "processes": [{"pid": self.dummy.pid, "vram_bytes": 9000 * MB, "vram_fmt": "8.8 GB",
                                   "vram_source": "Windows GPU counter", "gpu_util": 50.0}]}
        r = ai_processes(gpu_report=fake_gpu, sample_s=0.2)
        self.assertTrue(r["report_only"])
        top = r["processes"][0]
        self.assertEqual(top["pid"], self.dummy.pid, "largest VRAM sorts first")
        self.assertEqual(top["label"], "Python")
        self.assertGreater(top["rss"], 50 * MB)
        self.assertEqual(top["vram_source"], "Windows GPU counter")
        self.assertIn("/s", top["read_rate_fmt"])

    def test_gpu_less_box(self):
        r = ai_processes(gpu_report={"has_gpu": False, "processes": [],
                                     "empty_state": "No dedicated GPU detected — CPU/RAM features still apply.",
                                     "per_process_vram": {"available": False}}, sample_s=0.2)
        mine = next(p for p in r["processes"] if p["pid"] == self.dummy.pid)
        self.assertEqual(mine["vram_fmt"], "—")
        self.assertIn("CPU/RAM", r["vram_note"])

    def test_own_process_is_labelled(self):
        import os
        r = ai_processes(gpu_report={"processes": []}, sample_s=0.1)
        me = next(p for p in r["processes"] if p["pid"] == os.getpid())
        self.assertTrue(me["this_app"])
        self.assertEqual(me["label"], "WindowZen (this app)")

    def test_live_route(self):
        import app
        r = app.app.test_client().get("/api/ai-processes").get_json()
        self.assertIn(self.dummy.pid, [p["pid"] for p in r["processes"]])


if __name__ == "__main__":
    unittest.main()
