"""Process helpers shared by the AI Workstation features (#2, #11, #13, #16).

This module only IDENTIFIES and DESCRIBES processes. It never terminates,
suspends or trims anything — cleaners/processes.py owns those actions and
calls ``protection_reason`` before every one of them.

Identity: every process the UI shows carries a ``token`` of
"<pid>:<create_time>". Actions take tokens, never bare PIDs, and
``resolve_token`` refuses a token whose PID now belongs to a different
process (Windows reuses PIDs quickly), so a stale screen can never point an
action at the wrong program.
"""
import os
import ctypes
import time

import psutil

from core.state import IS_WINDOWS

# ─── Never-touch processes ─────────────────────────────────────
# Lower-case image names. Killing, suspending or trimming any of these can
# hang the desktop, break logon, or blue-screen the machine. The list is
# deliberately broad: a process missing from it is still protected by the
# session-0 and other-user checks in ``protection_reason``.
CRITICAL_NAMES = frozenset({
    "system", "system idle process", "idle", "registry", "secure system",
    "memory compression", "memcompression",
    "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "lsaiso.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe",
    "explorer.exe", "sihost.exe", "ctfmon.exe", "taskhostw.exe",
    "runtimebroker.exe", "searchhost.exe", "searchindexer.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "textinputhost.exe", "spoolsv.exe", "audiodg.exe", "conhost.exe",
    "dllhost.exe", "wudfhost.exe", "userinit.exe", "logonui.exe",
    "lockapp.exe", "consent.exe", "dashost.exe", "wmiprvse.exe",
    "msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe",
    "securityhealthservice.exe", "securityhealthsystray.exe",
    "smartscreen.exe", "trustedinstaller.exe", "tiworker.exe",
    "wlanext.exe", "unsecapp.exe", "vmcompute.exe", "vmms.exe",
    # GPU driver containers: suspending one can freeze the display.
    "nvdisplay.container.exe", "nvcontainer.exe", "atiesrxx.exe",
    "atieclxx.exe", "amdfendrsr.exe", "igfxem.exe", "igfxcuiservice.exe",
})

# ─── AI tooling recognised by #16 (and the stale check in #2) ──
# Image-name stems (lower-case, no .exe) -> label shown in the UI.
AI_TOOL_STEMS = {
    "python": "Python", "pythonw": "Python", "python3": "Python",
    "node": "Node.js", "ollama": "Ollama", "ollama app": "Ollama",
    "ollama_llama_server": "Ollama runner", "llama-server": "llama.cpp",
    "llama-cli": "llama.cpp", "koboldcpp": "KoboldCpp",
    "lm studio": "LM Studio", "lmstudio": "LM Studio", "lms": "LM Studio",
    "comfyui": "ComfyUI", "jupyter": "Jupyter", "jupyter-lab": "Jupyter",
    "jupyter-notebook": "Jupyter", "docker": "Docker",
    "dockerd": "Docker", "com.docker.backend": "Docker",
    "docker desktop": "Docker", "vmmem": "WSL / Docker VM",
    "vmmemwsl": "WSL / Docker VM", "wsl": "WSL", "wslhost": "WSL",
    "conda": "conda", "uv": "uv", "torchrun": "PyTorch",
    "tensorboard": "TensorBoard", "text-generation-launcher": "TGI",
    "vllm": "vLLM",
}

# Command-line hints that refine a generic python/node process.
CMDLINE_HINTS = (
    ("comfyui", "ComfyUI"), ("main.py --listen", "ComfyUI"),
    ("jupyter", "Jupyter"), ("ipykernel", "Jupyter kernel"),
    ("gradio", "Gradio"), ("streamlit", "Streamlit"),
    ("stable-diffusion-webui", "SD WebUI"), ("webui.py", "SD WebUI"),
    ("torch", "PyTorch"), ("transformers", "Transformers"),
    ("tensorboard", "TensorBoard"), ("vllm", "vLLM"),
    ("text-generation", "Text generation"), ("ollama", "Ollama"),
)


def stem(name):
    n = (name or "").lower()
    return n[:-4] if n.endswith(".exe") else n


def ai_label(name, cmdline=None):
    """(is_ai, label) for a process by image name, refined by command line."""
    s = stem(name)
    label = AI_TOOL_STEMS.get(s)
    if label is None:
        return False, ""
    if s in ("python", "pythonw", "python3", "node") and cmdline:
        joined = " ".join(cmdline).lower()
        for hint, hint_label in CMDLINE_HINTS:
            if hint in joined:
                return True, hint_label
    return True, label


# ─── Session / ownership ───────────────────────────────────────
def session_id(pid):
    """Terminal-services session of a PID, or None when unknown.

    Session 0 is where services run: nothing the user starts lives there,
    so actions never touch session-0 processes.
    """
    if not IS_WINDOWS:
        return None
    try:
        sid = ctypes.c_ulong(0)
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(ctypes.c_ulong(pid), ctypes.byref(sid))
        return sid.value if ok else None
    except Exception:
        return None


def current_user():
    try:
        return psutil.Process(os.getpid()).username()
    except (psutil.Error, OSError):
        return None


def own_pids():
    """This app's process, its ancestors (launcher, pywebview host) and its
    descendants (WebView2 renderers). None of these may ever be acted on."""
    pids = {os.getpid()}
    try:
        me = psutil.Process(os.getpid())
        for p in me.parents():
            pids.add(p.pid)
        for c in me.children(recursive=True):
            pids.add(c.pid)
    except (psutil.Error, OSError):
        pass
    return pids


def protection_reason(proc, own=None, user=None):
    """Why ``proc`` may not be killed/suspended/trimmed, or '' when it may.

    Fails closed: anything that cannot be inspected is protected.
    """
    try:
        pid = proc.pid
        name = proc.name()
    except (psutil.Error, OSError):
        return "process cannot be inspected"
    if pid in (0, 4):
        return "Windows kernel process"
    if name.lower() in CRITICAL_NAMES:
        return f"{name} is a Windows system process"
    if pid in (own if own is not None else own_pids()):
        return "this is part of WindowZen itself"
    sid = session_id(pid)
    if sid == 0:
        return "runs in the services session (session 0)"
    try:
        owner = proc.username()
    except (psutil.AccessDenied, psutil.Error, OSError):
        return "owned by another user or the system (access denied)"
    me = user if user is not None else current_user()
    if me and owner and owner.lower() != me.lower():
        return f"owned by another user ({owner})"
    return ""


# ─── Identity tokens ───────────────────────────────────────────
def token_for(proc):
    try:
        return f"{proc.pid}:{proc.create_time():.3f}"
    except (psutil.Error, OSError):
        return ""


def resolve_token(token):
    """psutil.Process for a token, or (None, reason) when it no longer matches."""
    try:
        pid_s, ct_s = str(token).split(":", 1)
        pid, ct = int(pid_s), float(ct_s)
    except (ValueError, AttributeError):
        return None, "malformed process reference"
    try:
        proc = psutil.Process(pid)
        if abs(proc.create_time() - ct) > 0.01:
            return None, "that process has exited (its ID now belongs to another program)"
        return proc, ""
    except psutil.NoSuchProcess:
        return None, "that process has already exited"
    except (psutil.Error, OSError) as e:
        return None, f"cannot open process: {e}"


def describe(proc, now=None):
    """Plain dict for the UI. Missing fields are None, never guessed."""
    now = now or time.time()
    out = {"pid": proc.pid, "token": token_for(proc), "name": "", "rss": None,
           "uptime_s": None, "parent_alive": None, "ppid": None}
    try:
        with proc.oneshot():
            out["name"] = proc.name()
            try:
                out["rss"] = proc.memory_info().rss
            except (psutil.Error, OSError):
                pass
            try:
                out["uptime_s"] = max(0, int(now - proc.create_time()))
            except (psutil.Error, OSError):
                pass
            try:
                ppid = proc.ppid()
                out["ppid"] = ppid
                out["parent_alive"] = bool(ppid) and psutil.pid_exists(ppid)
            except (psutil.Error, OSError):
                pass
    except (psutil.Error, OSError):
        pass
    return out


def fmt_uptime(seconds):
    if seconds is None:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h {(seconds % 3600) // 60}m"
    return f"{seconds // 86400}d {(seconds % 86400) // 3600}h"
