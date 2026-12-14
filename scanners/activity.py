"""What is using this PC right now: memory, CPU and network connections by
process. Read-only. Ending a task goes through cleaners.processes.terminate,
which re-checks ownership, identity and the critical-process denylist.
"""
import socket
import time

import psutil

from core.processes import current_user, own_pids, protection_reason, token_for
from core.util import format_bytes

NETWORK_NOTE = ("Network activity: which programs have connections open. Windows has no exact per-app "
                "bandwidth figure, so no per-app Mbps is shown. The adapter totals are exact.")
_SAMPLE_S = 0.8


def _snapshot():
    """{pid: (proc, cpu_seconds)} for everything readable."""
    out = {}
    for p in psutil.process_iter():
        try:
            t = p.cpu_times()
            out[p.pid] = (p, t.user + t.system)
        except (psutil.Error, OSError):
            continue
    return out


def top_processes(limit=40, sample=_SAMPLE_S, sort="rss"):
    """CPU is measured over a short sample and is a share of the whole PC,
    as in Task Manager. PID 0 (idle time) is left out."""
    cores = psutil.cpu_count() or 1
    net0, t0, first = psutil.net_io_counters(), time.perf_counter(), _snapshot()
    time.sleep(sample)
    net1, elapsed, second = psutil.net_io_counters(), time.perf_counter() - t0, _snapshot()
    own, me = own_pids(), current_user()
    rows = []
    for pid, (proc, cpu) in second.items():
        if pid == 0:
            continue
        try:
            rss, name, token = proc.memory_info().rss, proc.name(), token_for(proc)
        except (psutil.Error, OSError):
            continue
        before = first.get(pid)
        used = cpu - before[1] if before and before[0] == proc else 0.0
        reason = protection_reason(proc, own, me)
        rows.append({"pid": pid, "name": name, "token": token, "rss": rss, "rss_fmt": format_bytes(rss),
                     "cpu": round(max(0.0, used) / elapsed / cores * 100, 1),
                     "protected": bool(reason), "protected_reason": reason})
    rows.sort(key=lambda r: (r["cpu"], r["rss"]) if sort == "cpu" else r["rss"], reverse=True)
    vm = psutil.virtual_memory()
    return {
        "processes": rows[:limit], "count": len(rows),
        "memory": {"used_fmt": format_bytes(vm.total - vm.available), "total_fmt": format_bytes(vm.total),
                   "percent": vm.percent},
        "network": {"down_mbps": round((net1.bytes_recv - net0.bytes_recv) * 8 / elapsed / 1e6, 2),
                    "up_mbps": round((net1.bytes_sent - net0.bytes_sent) * 8 / elapsed / 1e6, 2)},
    }


def network_activity(connections=None):
    """Processes with connections to another host, most connections first."""
    limited = False
    if connections is None:
        try:
            connections = psutil.net_connections(kind="inet")
        except (psutil.AccessDenied, OSError):
            return {"processes": [], "note": NETWORK_NOTE, "limited": True}
    groups = {}
    for c in connections:
        if not c.raddr or c.raddr.ip in ("127.0.0.1", "::1", "0.0.0.0", "::"):
            continue
        if c.pid is None:
            limited = True
        g = groups.setdefault(c.pid or 0, {"pid": c.pid, "connections": []})
        g["connections"].append({
            "remote": c.raddr.ip, "port": c.raddr.port, "local_port": c.laddr.port,
            "protocol": "TCP" if c.type == socket.SOCK_STREAM else "UDP",
            "state": "" if c.status == psutil.CONN_NONE else c.status})
    rows = []
    for g in groups.values():
        name = "Windows (no owner reported)"
        if g["pid"]:
            try:
                name = psutil.Process(g["pid"]).name()
            except (psutil.Error, OSError):
                name = "(exited or not readable)"
        conns = sorted(g["connections"], key=lambda c: (c["state"] != "ESTABLISHED", c["remote"], c["port"]))
        rows.append({"pid": g["pid"], "name": name, "total": len(conns),
                     "established": sum(1 for c in conns if c["state"] == "ESTABLISHED"),
                     "hosts": len({c["remote"] for c in conns}), "connections": conns[:100]})
    rows.sort(key=lambda r: (r["established"], r["total"]), reverse=True)
    return {"processes": rows, "note": NETWORK_NOTE, "limited": limited}
