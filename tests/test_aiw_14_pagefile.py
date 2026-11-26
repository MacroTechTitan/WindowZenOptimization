"""#14 Page-file advisor — advice only; WMI is faked. Nothing is ever changed."""
import unittest

from tests.aiw_support import FakePS
from scanners.pagefile import pagefile_advice, MANUAL_STEPS

GB = 1024 ** 3


def advise(raw, ram=32 * GB, vram=None, model=None, free=500 * GB):
    return pagefile_advice(ps=FakePS({"Win32_PageFileUsage": raw}), ram_bytes=ram,
                           largest_vram=vram, largest_model_bytes=model,
                           disk_free=lambda drive: free)


def usage(alloc_mb, peak_mb=100, current_mb=50):
    return {"name": "C:\\pagefile.sys", "allocated_mb": alloc_mb,
            "current_mb": current_mb, "peak_mb": peak_mb}


class PagefileTests(unittest.TestCase):
    def test_automatic_is_good_with_no_suggestion(self):
        r = advise({"usage": usage(8192), "settings": [], "automatic": True})
        self.assertEqual(r["overall"], "good")
        self.assertIsNone(r["suggestion"])
        self.assertTrue(r["changes_nothing"])

    def test_no_page_file_is_low_with_manual_steps(self):
        r = advise({"usage": [], "settings": [], "automatic": False})
        self.assertEqual(r["overall"], "low")
        self.assertIn("no page file", r["flags"][0]["text"])
        self.assertEqual(r["manual_steps"], MANUAL_STEPS)
        self.assertIn("sysdm.cpl", " ".join(r["manual_steps"]))
        self.assertIsNotNone(r["suggestion"])

    def test_fixed_small_page_file(self):
        r = advise({"usage": usage(8192), "automatic": False,
                    "settings": {"name": "C:\\pagefile.sys", "initial_mb": 8192, "maximum_mb": 8192}})
        self.assertEqual(r["overall"], "low")          # 8 GB < half of 32 GB
        r = advise({"usage": usage(20480), "automatic": False,
                    "settings": {"name": "C:\\pagefile.sys", "initial_mb": 20480, "maximum_mb": 20480}})
        self.assertEqual(r["overall"], "watch")

    def test_peak_near_size_and_big_model_are_watch(self):
        r = advise({"usage": usage(40960, peak_mb=38000), "automatic": True, "settings": []},
                   model=50 * GB)
        texts = " ".join(f["text"] for f in r["flags"])
        self.assertIn("Peak page-file use", texts)
        self.assertIn("largest GPU/model", texts)
        self.assertEqual(r["overall"], "watch")

    def test_auto_on_nearly_full_drive(self):
        r = advise({"usage": usage(8192), "settings": [], "automatic": True}, free=5 * GB)
        self.assertEqual(r["overall"], "watch")

    def test_unreadable(self):
        r = advise({})
        self.assertEqual(r["flags"][0]["level"], "info")

    def test_live_route_is_read_only(self):
        import app
        r = app.app.test_client().get("/api/pagefile/advice").get_json()
        self.assertTrue(r["changes_nothing"])
        self.assertIn("flags", r)


if __name__ == "__main__":
    unittest.main()
