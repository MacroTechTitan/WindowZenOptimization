"""Local-AI port / endpoint map (#18) — READ ONLY.

Reuses the security report's listener collector
(scanners.posture.collect_listeners — the app's one listening-socket
implementation) and adds AI labels: a well-known local-AI port, or a
listener owned by a recognised AI-tool process on any port. An AI endpoint
listening on all interfaces is reachable from the local network, which is
flagged; nothing is closed or changed.
"""
import psutil

from core.processes import ai_label, own_pids
from scanners.posture import collect_listeners

# Port -> what usually listens there. "Usually": the owning process is shown
# next to it, and that is what actually matters.
AI_PORTS = {
    11434: "Ollama API",
    11435: "Ollama (second instance)",
    1234: "LM Studio server",
    7860: "Gradio app (e.g. SD WebUI, text-generation-webui)",
    7861: "Gradio app (second instance)",
    8188: "ComfyUI",
    5000: "Flask / common local API port",
    5001: "KoboldCpp",
    8000: "vLLM / FastAPI / Uvicorn",
    8080: "llama.cpp server / common local API port",
    8888: "Jupyter",
    6006: "TensorBoard",
    8501: "Streamlit",
    3000: "Open WebUI / dev server",
    9997: "Xinference",
    4891: "GPT4All API",
}


def ai_ports(listeners=None):
    rows = listeners if listeners is not None else collect_listeners()
    own = own_pids()
    out = []
    for r in rows:
        if r.get("proto") != "TCP":
            continue
        port = r.get("port")
        name = r.get("process") or ""
        cmd = None
        if r.get("pid"):
            try:
                cmd = psutil.Process(r["pid"]).cmdline()
            except (psutil.Error, OSError):
                cmd = None
        is_ai, label = ai_label(name, cmd)
        known = AI_PORTS.get(port)
        if not known and not is_ai:
            continue
        ours = r.get("pid") in own
        exposed = r.get("scope") != "local only"
        out.append({
            "port": port, "address": r.get("address"), "scope": r.get("scope"),
            "pid": r.get("pid"), "process": name,
            "usual_service": known or "",
            "ai_tool": label if is_ai else "",
            "this_app": ours,
            "exposed": exposed and not ours,
            "url": f"http://127.0.0.1:{port}/",
            "note": ("WindowZen itself" if ours else
                     "Reachable from other devices on your network" if exposed else
                     "Only reachable from this PC"),
        })
    out.sort(key=lambda x: (not x["exposed"], x["port"]))
    exposed = [x for x in out if x["exposed"]]
    return {"endpoints": out, "exposed_count": len(exposed),
            "message": (f"{len(exposed)} AI endpoint(s) accept connections from your network. If that "
                        f"is not intended, bind the tool to 127.0.0.1 in its own settings "
                        f"(e.g. OLLAMA_HOST=127.0.0.1)." if exposed else
                        "No AI endpoint is reachable from the network." if out else
                        "No local AI endpoints are listening right now."),
            "read_only": True}
