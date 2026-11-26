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


class Dummy:
    """Handle to a spawned dummy process (by PID; it is not our child)."""
    def __init__(self, pid):
        self.pid = pid


def spawn_dummy(hold_mb=0, seconds=120):
    """Start a throwaway python process (optionally holding RAM) for tests.

    It is launched through a short-lived intermediate so it is NOT a child
    of the test process: the app protects its own descendants, and a real
    user's AI worker is never the app's child either. Because the
    intermediate exits, the dummy is also an orphan (parent gone).

    The caller MUST clean it up with ``reap``. Dummies are the only processes
    the action tests are allowed to kill, suspend or trim.
    """
    import psutil
    code = ("import time\n"
            f"buf = bytearray({int(hold_mb)} * 1024 * 1024)\n"
            "for i in range(0, len(buf), 4096): buf[i] = 1\n"
            f"time.sleep({int(seconds)})\n")
    launcher = ("import subprocess, sys\n"
                f"p = subprocess.Popen([sys.executable, '-c', {code!r}], "
                # Never inherit the launcher's captured pipes, or run() below
                # would wait for the dummy to exit.
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
                "creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))\n"
                "print(p.pid)\n")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    out = subprocess.run([sys.executable, "-c", launcher], capture_output=True,
                         text=True, timeout=30, creationflags=flags)
    pid = int(out.stdout.strip())
    deadline = time.time() + 20
    target = hold_mb * 1024 * 1024 * 0.8
    while time.time() < deadline:
        try:
            if psutil.Process(pid).memory_info().rss >= target:
                break
        except psutil.Error:
            break
        time.sleep(0.2)
    return Dummy(pid)


def spawn_ping(seconds=120):
    """A throwaway NON-AI process (ping.exe to localhost), for quiet-mode
    tests: python dummies are AI tools and are never quiet-mode candidates.
    Launched through an intermediate so it is not the test's child."""
    launcher = ("import subprocess\n"
                f"p = subprocess.Popen(['ping', '-n', '{int(seconds)}', '127.0.0.1'], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
                "creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))\n"
                "print(p.pid)\n")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    out = subprocess.run([sys.executable, "-c", launcher], capture_output=True,
                         text=True, timeout=30, creationflags=flags)
    time.sleep(0.5)
    return Dummy(int(out.stdout.strip()))


def reap(dummy):
    import psutil
    try:
        p = psutil.Process(dummy.pid)
        if p.is_running():
            try:
                p.resume()       # a suspended dummy must not be left frozen
            except psutil.Error:
                pass
            p.kill()
            p.wait(timeout=10)
    except psutil.Error:
        pass
