"""#15 Thermal / throttle watch — report only; sensors and GPU data faked."""
import unittest

from tests.aiw_support import FakePS
from scanners.thermal import thermal_report


def gpu(name="NVIDIA GeForce RTX 5080", temp=60, throttle=False, util=95):
    return {"name": name, "temp_c": temp, "thermal_throttle": throttle, "util_percent": util,
            "throttle_reasons": [{"key": "hw_thermal", "label": "hardware thermal slowdown"}] if throttle else []}


def counters(limit=100.0, perf=101.0):
    return [{"p": r"\\pc\processor information(_total)\% processor performance", "v": perf},
            {"p": r"\\pc\processor information(_total)\% performance limit", "v": limit}]


def run(raw, gpus, load=90):
    return thermal_report(ps=FakePS({"MSAcpi_ThermalZoneTemperature": raw}),
                          gpu_report={"gpus": gpus}, cpu_percent=load)


class ThermalTests(unittest.TestCase):
    def test_cool_machine_is_good_and_cpu_temp_unavailable_is_info(self):
        r = run({"acpi": [], "hw": [], "counters": counters()}, [gpu()])
        self.assertEqual(r["overall"], "good")
        self.assertIn("sensors are unavailable", r["cpu"]["temp_text"])
        self.assertEqual(r["gpus"][0]["level"], "good")
        self.assertTrue(r["report_only"])

    def test_gpu_thermal_throttle_is_low(self):
        r = run({"counters": counters()}, [gpu(temp=88, throttle=True)])
        self.assertEqual(r["overall"], "low")
        self.assertTrue(r["throttling_now"])
        self.assertIn("Thermal throttling is active", r["gpus"][0]["text"])

    def test_gpu_hot_watch(self):
        r = run({"counters": counters()}, [gpu(temp=84)])
        self.assertEqual(r["overall"], "watch")

    def test_cpu_performance_limit(self):
        self.assertEqual(run({"counters": counters(limit=90)}, [])["overall"], "watch")
        r = run({"counters": counters(limit=60)}, [])
        self.assertEqual(r["overall"], "low")
        self.assertIn("60", r["cpu"]["limit_text"])

    def test_acpi_and_hw_monitor_temps(self):
        r = run({"acpi": [{"name": "TZ00", "c": 97.0}],
                 "hw": [{"name": "CPU Package", "c": 72.0, "source": "LibreHardwareMonitor"}],
                 "counters": counters()}, [])
        self.assertEqual(r["overall"], "low")
        self.assertIn("may not be the CPU core", r["cpu"]["temps"][0]["source"])

    def test_non_nvidia_gpu_temp_not_guessed(self):
        r = run({"counters": counters()}, [gpu(name="AMD Radeon RX 7900 XTX", temp=None, util=None)])
        self.assertEqual(r["gpus"][0]["level"], "info")
        self.assertIsNone(r["gpus"][0]["temp_c"])

    def test_no_gpu_server(self):
        r = run({}, [], load=5)
        self.assertEqual(r["gpus"], [])
        self.assertIn("idle machine reads cool", r["note"])

    def test_live_route(self):
        import app
        r = app.app.test_client().get("/api/thermal").get_json()
        self.assertTrue(r["report_only"])


if __name__ == "__main__":
    unittest.main()
