"""AI process dashboard (#16) — REPORT ONLY. "What is my machine doing?"

Every process recognised as AI tooling (core.processes.ai_label: python,
node, ollama, ComfyUI, Jupyter, Docker/WSL VM, LM Studio, llama.cpp ...),
with CPU %, RAM, VRAM (joined by PID from scanners.gpu — the same data #1
shows, with its source), disk I/O rate over the sample window, and uptime.
Sorted by VRAM, then RAM. Nothing here acts on a process.
"""
import time

import psutil

from core.processes import ai_label, describe, fmt_uptime, own_pids
from core.util import format_bytes
from scanners.gpu import gpu_status

SAMPLE_S = 0.6


def ai_processes(gpu_report=None, sample_s=SAMPLE_S):
    found = []
    for p in psutil.process_iter(["name"]):
        try:
            name = p.info["name"] or ""
            try:
                cmd = p.cmdline()
            except (psutil.Error, OSError):
                cmd = None
            is_ai, label = ai_label(name, cmd)
        except (psutil.Error, OSError):
            continue
        if is_ai:
            found.append((p, label, cmd))

    # Two-pass sampling: CPU % and disk-I/O rate over the same window.
    io0 = {}
    for p, _, _ in found:
        try:
            p.cpu_percent(None)
        except (psutil.Error, OSError):
            pass
        try:
            c = p.io_counters()
            io0[p.pid] = (c.read_bytes, c.write_bytes)
        except (psutil.Error, OSError, AttributeError):
            pass
    time.sleep(sample_s)

    report = gpu_report if gpu_report is not None else gpu_status(include_processes=True)
    vram = {r["pid"]: r for r in report.get("processes") or []}
    ppv = report.get("per_process_vram") or {}
    ncpu = psutil.cpu_count() or 1
    own = own_pids()
    rows = []
    for p, label, cmd in found:
        try:
            cpu = p.cpu_percent(None) / ncpu
        except (psutil.Error, OSError):
            continue
        info = describe(p)
        rd = wr = None
        try:
            c = p.io_counters()
            if p.pid in io0:
                rd = max(0, c.read_bytes - io0[p.pid][0]) / sample_s
                wr = max(0, c.write_bytes - io0[p.pid][1]) / sample_s
        except (psutil.Error, OSError, AttributeError):
            pass
        g = vram.get(p.pid) or {}
        detail = " ".join(cmd[1:3]) if cmd and len(cmd) > 1 else ""
        rows.append({
            "pid": p.pid, "name": info["name"] or "",
            "label": "WindowZen (this app)" if p.pid in own else label,
            "this_app": p.pid in own,
            "detail": detail[:120],
            "cpu_percent": round(cpu, 1),
            "rss": info["rss"], "rss_fmt": format_bytes(info["rss"]) if info["rss"] else "—",
            "vram_bytes": g.get("vram_bytes"), "vram_fmt": g.get("vram_fmt", "—") if g else "—",
            "vram_source": g.get("vram_source", "") if g else "",
            "gpu_util": g.get("gpu_util") if g else None,
            "read_rate_fmt": f"{format_bytes(rd)}/s" if rd is not None else "—",
            "write_rate_fmt": f"{format_bytes(wr)}/s" if wr is not None else "—",
            "uptime": fmt_uptime(info["uptime_s"]),
        })
    rows.sort(key=lambda r: (r["vram_bytes"] or 0, r["rss"] or 0), reverse=True)
    total_rss = sum(r["rss"] or 0 for r in rows)
    total_vram = sum(r["vram_bytes"] or 0 for r in rows)
    return {"processes": rows, "count": len(rows),
            "total_rss_fmt": format_bytes(total_rss),
            "total_vram_fmt": format_bytes(total_vram) if total_vram else "—",
            "vram_note": ppv.get("note") or report.get("empty_state") or "",
            "has_gpu": report.get("has_gpu", False),
            "sample_seconds": sample_s, "report_only": True}
