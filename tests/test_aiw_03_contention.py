"""#3 GPU contention alert — advisory, reuses #1's process data."""
import unittest

from scanners.gpu import contention, EMPTY_STATE

MB = 1024 * 1024


def report(rows, measured=True, has_gpu=True):
    return {"has_gpu": has_gpu, "processes": rows, "empty_state": "" if has_gpu else EMPTY_STATE,
            "per_process_vram": {"available": measured}}


def row(pid, name, vram_mb=0, util=0.0, compute=False, label=""):
    return {"pid": pid, "name": name, "vram_bytes": vram_mb * MB, "gpu_util": util,
            "compute": compute, "ai_label": label}


class ContentionTests(unittest.TestCase):
    def test_flags_browser_and_obs_alongside_compute(self):
        r = contention(report([
            row(10, "python.exe", 9000, 95.0, compute=True, label="PyTorch"),
            row(20, "chrome.exe", 700, 2.0), row(21, "chrome.exe", 200, 0.5),
            row(30, "obs64.exe", 300, 8.0),
            row(40, "Discord.exe", 10, 0.0),          # below threshold, idle -> not flagged
            row(50, "dwm.exe", 2000, 1.0),             # system compositor -> not a contender
        ]))
        self.assertTrue(r["compute_present"])
        names = [a["name"] for a in r["contenders"]]
        self.assertEqual(names, ["chrome.exe", "obs64.exe"])
        self.assertEqual(r["contenders"][0]["pids"], [20, 21])
        self.assertEqual(r["contenders"][0]["vram_bytes"], 900 * MB)
        self.assertIn("alongside your compute work", r["message"])
        self.assertTrue(r["advisory_only"])

    def test_no_compute_means_reference_only(self):
        r = contention(report([row(20, "chrome.exe", 700, 2.0)]))
        self.assertFalse(r["compute_present"])
        self.assertIn("No compute work", r["message"])

    def test_compute_without_contenders(self):
        r = contention(report([row(10, "ollama_llama_server.exe", 5000, 80, compute=True)]))
        self.assertEqual(r["contenders"], [])
        self.assertIn("No everyday apps", r["message"])

    def test_own_process_tree_is_never_a_contender(self):
        import os
        r = contention(report([row(10, "python.exe", 9000, 95.0, compute=True),
                               row(os.getpid(), "msedgewebview2.exe", 500, 3.0)]))
        self.assertEqual(r["contenders"], [])

    def test_unmeasured_machine_says_so(self):
        r = contention(report([], measured=False))
        self.assertIn("cannot be measured", r["message"])

    def test_no_gpu_uses_empty_state(self):
        r = contention(report([], measured=False, has_gpu=False))
        self.assertEqual(r["message"], EMPTY_STATE)


if __name__ == "__main__":
    unittest.main()
