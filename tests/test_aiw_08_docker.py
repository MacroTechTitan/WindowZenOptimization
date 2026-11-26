"""#8 Docker reclaimer — docker is STUBBED. No real image, container or
build cache is ever pruned: tests assert on the prune commands that WOULD
run. On the build machine Docker is installed but its engine is stopped,
so the live route test exercises the engine-not-running path."""
import json
import unittest

from tests.aiw_support import FakeRun
from scanners.ai_storage import docker_report, _docker_size
from cleaners.ai_storage import docker_prune

EXE = r"C:\fake\docker.exe"
DF = "\n".join(json.dumps(r) for r in [
    {"Type": "Images", "TotalCount": "12", "Active": "3", "Size": "18.4GB", "Reclaimable": "9.1GB (49%)"},
    {"Type": "Containers", "TotalCount": "4", "Active": "1", "Size": "220MB", "Reclaimable": "180MB (81%)"},
    {"Type": "Local Volumes", "TotalCount": "2", "Active": "1", "Size": "3GB", "Reclaimable": "1GB (33%)"},
    {"Type": "Build Cache", "TotalCount": "57", "Active": "0", "Size": "6.2GB", "Reclaimable": "6.2GB"},
])
DANGLING = "\n".join(json.dumps({"ID": i, "Repository": "<none>", "Size": s})
                     for i, s in (("a1b2", "1.5GB"), ("c3d4", "700MB")))
STOPPED = json.dumps({"Names": "old_vllm", "Image": "vllm/vllm-openai", "Status": "Exited (0) 3 weeks ago"})


def docker_run():
    return FakeRun({
        (EXE, "system", "df"): (0, DF),
        (EXE, "images"): (0, DANGLING),
        (EXE, "ps"): (0, STOPPED),
        ("docker", "image", "prune"): (0, "Deleted Images:\n...\nTotal reclaimed space: 2.2GB"),
        ("docker", "builder", "prune"): (0, "Total reclaimed space: 6.2GB"),
        ("docker", "container", "prune"): (0, "Total reclaimed space: 180MB"),
        ("docker", "system", "prune"): (0, "Total reclaimed space: 15GB"),
    })


def which(name):
    return EXE if name == "docker" else None


class DockerTests(unittest.TestCase):
    def setUp(self):
        import shutil
        self._which = shutil.which
        shutil.which = lambda name, *a, **k: "docker" if name == "docker" else None

    def tearDown(self):
        import shutil
        shutil.which = self._which

    def test_report_categories(self):
        r = docker_report(docker_run(), which)
        by = {c["key"]: c for c in r["categories"]}
        self.assertEqual(by["dangling_images"]["count"], 2)
        self.assertEqual(by["dangling_images"]["bytes"], 2_200_000_000)
        self.assertEqual(by["build_cache"]["bytes"], 6_200_000_000)
        self.assertEqual(by["stopped_containers"]["count"], 1)
        self.assertIn("Volumes are never pruned", r["note"])

    def test_engine_down_is_report_only(self):
        run = FakeRun({(EXE, "system", "df"): (1, "failed to connect to the docker API")})
        r = docker_report(run, which)
        self.assertTrue(r["docker"])
        self.assertFalse(r["engine_running"])
        self.assertIn("engine is not running", r["note"])
        payload, code = docker_prune(["build_cache"], r, confirm=True, run=run)
        self.assertEqual(code, 400)

    def test_not_installed(self):
        r = docker_report(FakeRun(), lambda n: None)
        self.assertFalse(r["docker"])

    def test_scoped_prunes_only_for_selected(self):
        run = docker_run()
        report = docker_report(run, which)
        payload, code = docker_prune(["dangling_images", "stopped_containers"], report, confirm=True, run=run)
        self.assertEqual(code, 200)
        prunes = [c[1:] for c in run.calls if "prune" in c]
        self.assertEqual(prunes, [["image", "prune", "-f"], ["container", "prune", "-f"]])
        self.assertEqual(payload["bytes"], 2_200_000_000 + 180_000_000)
        self.assertFalse(any("-a" in c for c in run.calls if "prune" in c), "no blanket prune")

    def test_system_prune_all_needs_its_own_opt_in(self):
        run = docker_run()
        report = docker_report(run, which)
        payload, code = docker_prune(["system_prune_all"], report, confirm=True, run=run)
        self.assertEqual(code, 400)
        self.assertFalse(run.ran("docker", "system", "prune"))
        payload, code = docker_prune(["system_prune_all"], report, confirm=True,
                                     opt_in_system_prune_all=True, run=run)
        self.assertEqual(code, 200)
        self.assertTrue(run.ran("docker", "system", "prune", "-a", "-f"))
        self.assertFalse(any("--volumes" in c for c in run.calls))

    def test_requires_confirm(self):
        run = docker_run()
        _, code = docker_prune(["build_cache"], docker_report(run, which), confirm=False, run=run)
        self.assertEqual(code, 400)
        self.assertFalse(run.ran("docker", "builder", "prune"))

    def test_size_parser(self):
        self.assertEqual(_docker_size("512.3MB"), 512_300_000)
        self.assertEqual(_docker_size("0B"), 0)
        self.assertEqual(_docker_size("1.5kB"), 1500)


class DockerLiveRouteTest(unittest.TestCase):
    def test_live_report_route_never_prunes(self):
        import app
        c = app.app.test_client()
        r = c.get("/api/docker/report").get_json()
        self.assertIn("note", r)
        if not r.get("engine_running"):
            rr = c.post("/api/docker/prune", json={"categories": ["build_cache"], "confirm": True})
            self.assertEqual(rr.status_code, 400)


if __name__ == "__main__":
    unittest.main()
