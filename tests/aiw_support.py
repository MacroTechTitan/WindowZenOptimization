"""Shared fakes for the v1.3 AI Workstation tests.

TESTING RULE (docs/BATCH_V13.md): destructive or state-changing behaviour is
tested ONLY against .scratch/ dummy files or processes the test spawns itself.
Real tools (docker, ollama, powercfg, pip...) are never mutated: their command
runner is replaced by ``FakeRun`` and the test asserts on the PLANNED command.
"""
import os
import sys
import shutil
import subprocess
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(REPO, ".scratch", "aiw-tests")
if REPO not in sys.path:
    sys.path.insert(0, REPO)


def scratch(name):
    """A fresh, empty folder under .scratch/aiw-tests/<name>."""
    path = os.path.join(SCRATCH, name)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def write_file(path, size=1024, content=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content if content is not None else b"x" * size)
    return path


class FakeRun:
    """Stand-in for scanners.network.run_cmd: (args, timeout) -> (rc, output).

    ``responses`` maps a tuple prefix of the argv to (rc, output). Every call
    is recorded in ``calls`` so tests can assert on what WOULD have run.
    Unmatched commands answer (-1, "<tool> not found"), i.e. tool absent.
    """
    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls = []

    def __call__(self, args, timeout=30):
        args = list(args)
        self.calls.append(args)
        best = None
        for prefix, resp in self.responses.items():
            n = len(prefix)
            if tuple(args[:n]) == tuple(prefix) and (best is None or n > best[0]):
                best = (n, resp)
        if best:
            resp = best[1]
            return resp(args) if callable(resp) else resp
        return -1, f"{args[0]} not found"

    def ran(self, *prefix):
        return any(tuple(c[:len(prefix)]) == prefix for c in self.calls)


class FakePS:
    """Stand-in for scanners.posture.run_powershell: picks a canned result by
    a substring of the script. Unmatched scripts return {} (query failed)."""
    def __init__(self, by_substring=None):
        self.by_substring = dict(by_substring or {})
        self.calls = []

    def __call__(self, script, timeout=60):
        self.calls.append(script)
        for key, val in self.by_substring.items():
            if key in script:
                return val
        return {}


def spawn_dummy(hold_mb=0, seconds=120):
    """Start a throwaway python process (optionally holding RAM) for tests.

    The caller MUST clean it up with ``reap``. It is the only kind of process
    the action tests are allowed to kill, suspend or trim.
    """
    code = ("import time\n"
            f"buf = bytearray({int(hold_mb)} * 1024 * 1024)\n"
            "for i in range(0, len(buf), 4096): buf[i] = 1\n"
            f"time.sleep({int(seconds)})\n")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen([sys.executable, "-c", code], creationflags=flags)
    time.sleep(1.5 if hold_mb else 0.5)
    return proc


def reap(proc):
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    except Exception:
        pass
