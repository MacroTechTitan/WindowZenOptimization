"""#1 GPU / VRAM monitor — multi-vendor detection, empty state, no faked numbers."""
import unittest

from tests.aiw_support import FakeRun, FakePS
from scanners import gpu

NV_QUERY = ("nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,memory.free,"
            "utilization.gpu,temperature.gpu,power.draw,power.limit,driver_version,"
            "pci.bus_id,clocks_event_reasons.active")

NV_ROW = "0, NVIDIA GeForce RTX 5080, 16303, 3394, 12584, 7, 61, 120.5, 360.00, 610.88, 00000000:01:00.0, 0x0000000000000000"
NV_HEADER = "| NVIDIA-SMI 610.88   KMD Version: 610.88   CUDA UMD Version: 13.3 |"

ADAPTER_NV = {"name": "NVIDIA GeForce RTX 5080", "compat": "NVIDIA", "adapter_ram": 4293918720,
              "driver_version": "32.0.16.1088", "driver_date": "2026-07-21T00:00:00",
              "pnp": r"PCI\VEN_10DE&DEV_2C02&SUBSYS_53101462&REV_A1\43ABC", "status": "OK"}
ADAPTER_AMD_IGPU = {"name": "AMD Radeon(TM) Graphics", "compat": "Advanced Micro Devices, Inc.",
                    "adapter_ram": 536870912, "driver_version": "32.0.21030.2001",
                    "pnp": r"PCI\VEN_1002&DEV_13C0&SUBSYS_7E571462&REV_C2\4&3055", "status": "OK"}
ADAPTER_AMD_RX = {"name": "AMD Radeon RX 7900 XTX", "compat": "Advanced Micro Devices, Inc.",
                  "adapter_ram": 4293918720, "driver_version": "31.0.24027.1012",
                  "pnp": r"PCI\VEN_1002&DEV_744C&SUBSYS_0E3B1002&REV_C8\6&1", "status": "OK"}
ADAPTER_BASIC = {"name": "Microsoft Basic Display Adapter", "compat": "(Standard display types)",
                 "adapter_ram": None, "pnp": r"PCI\VEN_1234&DEV_1111&SUBSYS_00000000&REV_02\3&1"}

# Registry display-class rows: includes a STALE entry for a GPU that was
# removed (RTX 5060) and a duplicate AMD entry with another revision.
REGISTRY = [
    ("pci\\ven_10de&dev_2d05&subsys_53711462", 8546942976),      # stale RTX 5060
    ("PCI\\VEN_1002&DEV_13C0&REV_CB", 536870912),                  # other revision
    ("PCI\\VEN_1002&DEV_13C0&REV_C2", 536870912),
    ("pci\\ven_10de&dev_2c02&subsys_53101462", 17094934528),
    ("PCI\\VEN_1002&DEV_744C", 25753026560),
]


def nv_run(rows=(NV_ROW,), compute="1234, C:\\x\\python.exe, [N/A]"):
    return FakeRun({
        NV_QUERY[:1] + (NV_QUERY[1],): (0, "\n".join(rows)),
        ("nvidia-smi", "--query-compute-apps=pid,process_name,used_memory"): (0, compute),
        ("nvidia-smi",): (0, NV_HEADER),
    })


class GpuDetectionTests(unittest.TestCase):
    def setUp(self):
        gpu.clear_cache()

    def test_nvidia_plus_amd_igpu_both_listed_with_honest_depth(self):
        ps = FakePS({"Win32_VideoController": [ADAPTER_NV, ADAPTER_AMD_IGPU]})
        r = gpu.gpu_status(run=nv_run(), ps=ps, reg_reader=lambda: REGISTRY)
        names = [g["name"] for g in r["gpus"]]
        self.assertEqual(names, ["NVIDIA GeForce RTX 5080", "AMD Radeon(TM) Graphics"])
        nv, amd = r["gpus"]
        self.assertEqual(nv["detail_source"], "nvidia-smi")
        self.assertEqual(nv["vram_total"], 16303 * 1024 * 1024)
        self.assertEqual(nv["temp_c"], 61.0)
        self.assertEqual(r["cuda_version"], "13.3")
        self.assertEqual(amd["kind"], "integrated")
        self.assertIsNone(amd["vram_used"], "AMD usage must not be invented")
        self.assertIn("shared memory", amd["depth"])
        self.assertTrue(r["has_dedicated_gpu"])
        self.assertEqual(r["empty_state"], "")

    def test_stale_registry_entries_are_not_matched(self):
        vram = gpu.registry_vram([ADAPTER_NV["pnp"], ADAPTER_AMD_IGPU["pnp"]], lambda: REGISTRY)
        self.assertEqual(vram[ADAPTER_NV["pnp"]], 17094934528)       # not the 5060's 8 GB
        self.assertEqual(vram[ADAPTER_AMD_IGPU["pnp"]], 536870912)

    def test_amd_only_box_uses_registry_vram_not_4gb_wmi_cap(self):
        ps = FakePS({"Win32_VideoController": [ADAPTER_AMD_RX]})
        r = gpu.gpu_status(run=FakeRun(), ps=ps, reg_reader=lambda: REGISTRY)
        self.assertFalse(r["nvidia_available"])
        self.assertIn("not found", r["nvidia_note"])
        (g,) = r["gpus"]
        self.assertEqual(g["vendor"], "amd")
        self.assertEqual(g["kind"], "discrete")
        self.assertEqual(g["vram_total"], 25753026560)
        self.assertEqual(g["vram_source"], "registry (qwMemorySize)")
        self.assertTrue(r["has_dedicated_gpu"])

    def test_wmi_fallback_labels_the_4gb_cap(self):
        ps = FakePS({"Win32_VideoController": [ADAPTER_AMD_RX]})
        r = gpu.gpu_status(run=FakeRun(), ps=ps, reg_reader=lambda: [])
        self.assertIn("capped at 4 GB", r["gpus"][0]["vram_source"])

    def test_server_with_no_gpu_gives_clean_empty_state(self):
        ps = FakePS({"Win32_VideoController": [ADAPTER_BASIC]})
        r = gpu.gpu_status(run=FakeRun(), ps=ps, reg_reader=lambda: [])
        self.assertEqual(r["gpus"], [])
        self.assertFalse(r["has_gpu"])
        self.assertEqual(r["empty_state"], gpu.EMPTY_STATE)

    def test_powershell_unavailable_is_still_an_empty_state(self):
        r = gpu.gpu_status(run=FakeRun(), ps=FakePS(), reg_reader=lambda: [], include_processes=True)
        self.assertEqual(r["empty_state"], gpu.EMPTY_STATE)
        self.assertFalse(r["per_process_vram"]["available"])
        self.assertIn("not available", r["per_process_vram"]["note"])

    def test_intel_arc_card_vs_core_ultra_igpu(self):
        self.assertEqual(gpu._kind("intel", "Intel(R) Arc(TM) A770 Graphics", 16 * 2**30), "discrete")
        self.assertEqual(gpu._kind("intel", "Intel(R) Arc(TM) B580 Graphics", 12 * 2**30), "discrete")
        self.assertEqual(gpu._kind("intel", "Intel(R) Arc(TM) Graphics", 128 * 2**20), "integrated")
        self.assertEqual(gpu._kind("intel", "Intel(R) UHD Graphics 770", 128 * 2**20), "integrated")

    def test_old_driver_rejecting_new_field_retries_with_old_name(self):
        def answer(args):
            if "clocks_event_reasons.active" in args[1]:
                return 2, 'Field "clocks_event_reasons.active" is not a valid field to query.'
            return 0, NV_ROW.replace("0x0000000000000000", "0x0000000000000040")
        run = FakeRun({("nvidia-smi", ): (0, NV_HEADER)})
        run.responses[("nvidia-smi",)] = lambda a: answer(a) if len(a) > 1 else (0, NV_HEADER)
        res = gpu.collect_nvidia(run)
        self.assertTrue(res["available"])
        self.assertTrue(res["gpus"][0]["thermal_throttle"])
        self.assertEqual(res["gpus"][0]["throttle_reasons"][0]["key"], "hw_thermal")

    def test_per_process_vram_falls_back_to_windows_counters_when_nvsmi_na(self):
        import os
        me = os.getpid()
        counters = {"mem": [{"i": f"pid_{me}_luid_0x0_0x1_phys_0", "v": 512 * 1024 * 1024}],
                    "eng": [{"i": f"pid_{me}_luid_0x0_0x1_phys_0_eng_1_engtype_Compute_0", "v": 40.0}]}
        ps = FakePS({"Win32_VideoController": [ADAPTER_NV], "GPU Process Memory": counters})
        r = gpu.gpu_status(include_processes=True, run=nv_run(compute=f"{me}, python.exe, [N/A]"),
                           ps=ps, reg_reader=lambda: REGISTRY)
        row = next(p for p in r["processes"] if p["pid"] == me)
        self.assertEqual(row["vram_bytes"], 512 * 1024 * 1024)
        self.assertEqual(row["vram_source"], "Windows GPU counter")
        self.assertTrue(row["compute"])
        self.assertEqual(r["per_process_vram"]["source"], "Windows GPU counter")

    def test_nvsmi_na_without_counters_reports_not_reported(self):
        import os
        me = os.getpid()
        ps = FakePS({"Win32_VideoController": [ADAPTER_NV]})
        r = gpu.gpu_status(include_processes=True, run=nv_run(compute=f"{me}, python.exe, [N/A]"),
                           ps=ps, reg_reader=lambda: REGISTRY)
        row = next(p for p in r["processes"] if p["pid"] == me)
        self.assertIsNone(row["vram_bytes"])
        self.assertEqual(row["vram_source"], "not reported")


class GpuRouteTests(unittest.TestCase):
    def test_route_never_errors(self):
        import app
        import routes.gpu as rg
        orig = rg.gpu_status
        rg.gpu_status = lambda **kw: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            r = app.app.test_client().get("/api/gpu/status")
        finally:
            rg.gpu_status = orig
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["has_gpu"])
        self.assertIn("CPU/RAM features still apply", r.get_json()["empty_state"])


if __name__ == "__main__":
    unittest.main()
