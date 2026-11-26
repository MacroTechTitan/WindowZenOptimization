"""#6 Ollama model manager — the ollama CLI is STUBBED (FakeRun).

No real model is ever removed: the tests assert on the `ollama rm` commands
that WOULD run. Ollama is not installed on the build machine, so the
CLI-absent (report-only) path is also exercised live in the route test.
"""
import unittest

from tests.aiw_support import FakeRun
from scanners.ai_storage import ollama_models, _ago_days
from cleaners.ai_storage import ollama_remove

LIST = """NAME                    ID              SIZE      MODIFIED
llama3.1:8b             46e0c10c039e    4.9 GB    3 months ago
qwen2.5-coder:7b        2b0496514337    4.7 GB    2 days ago
nomic-embed-text:latest 0a109f422b47    274 MB    About a year ago
"""
PS = """NAME            ID              SIZE      PROCESSOR    UNTIL
qwen2.5-coder:7b 2b0496514337    6.0 GB    100% GPU     4 minutes from now
"""


def ollama_run(rm_rc=0):
    return FakeRun({("ollama", "list"): (0, LIST), ("ollama", "ps"): (0, PS),
                    ("ollama", "rm"): (rm_rc, "deleted" if rm_rc == 0 else "Error: could not connect")})


class OllamaTests(unittest.TestCase):
    def test_list_parses_sizes_loaded_and_unused(self):
        r = ollama_models(ollama_run())
        self.assertTrue(r["cli"])
        by = {m["name"]: m for m in r["models"]}
        self.assertEqual(by["llama3.1:8b"]["bytes"], 4_900_000_000)
        self.assertTrue(by["llama3.1:8b"]["unused"])
        self.assertTrue(by["qwen2.5-coder:7b"]["loaded"])
        self.assertFalse(by["qwen2.5-coder:7b"]["unused"])
        self.assertTrue(by["nomic-embed-text:latest"]["unused"])
        self.assertIn("does not record when a model was last used", r["note"])

    def test_ago_parser(self):
        self.assertEqual(_ago_days("3 weeks ago"), 21)
        self.assertEqual(_ago_days("About a year ago"), 365)
        self.assertEqual(_ago_days("5 minutes ago"), 0)
        self.assertIsNone(_ago_days("yesterday?"))

    def test_cli_absent_is_report_only(self):
        r = ollama_models(FakeRun())
        self.assertFalse(r["cli"])
        self.assertTrue(r["report_only"])
        self.assertIn("not installed or not on PATH", r["note"])
        self.assertTrue(all(not m["removable"] for m in r["models"]))

    def test_remove_runs_ollama_rm_only_for_listed_selected(self):
        run = ollama_run()
        listed = {m["name"] for m in ollama_models(run)["models"]}
        payload, code = ollama_remove(["llama3.1:8b", "evil; del /s"], listed, confirm=True, run=run)
        self.assertEqual(code, 200)
        self.assertEqual(payload["removed"], ["llama3.1:8b"])
        self.assertEqual(len(payload["refused"]), 1)
        rm_calls = [c for c in run.calls if c[:2] == ["ollama", "rm"]]
        self.assertEqual(rm_calls, [["ollama", "rm", "llama3.1:8b"]])

    def test_requires_confirm(self):
        run = ollama_run()
        _, code = ollama_remove(["llama3.1:8b"], {"llama3.1:8b"}, confirm=False, run=run)
        self.assertEqual(code, 400)
        self.assertFalse(run.ran("ollama", "rm"))

    def test_rm_failure_is_reported(self):
        run = ollama_run(rm_rc=1)
        payload, _ = ollama_remove(["llama3.1:8b"], {"llama3.1:8b"}, confirm=True, run=run)
        self.assertEqual(payload["removed"], [])
        self.assertIn("could not connect", payload["errors"][0]["error"])

    def test_undo_points_to_ollama_pull(self):
        import app
        ollama_remove(["llama3.1:8b"], {"llama3.1:8b"}, confirm=True, run=ollama_run())
        msg = app.app.test_client().post("/api/undo").get_json()["message"]
        self.assertIn("ollama pull llama3.1:8b", msg)

    def test_route_live_on_build_machine_without_ollama(self):
        import app
        c = app.app.test_client()
        r = c.get("/api/ollama/models").get_json()
        self.assertIn("models", r)
        if not r["cli"]:
            rr = c.post("/api/ollama/remove", json={"names": ["llama3.1:8b"], "confirm": True}).get_json()
            self.assertEqual(rr["removed"], [])


if __name__ == "__main__":
    unittest.main()
