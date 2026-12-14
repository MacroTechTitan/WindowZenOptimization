"""Network measurements: speed test, ping, traceroute, connection details.

Everything here reads or measures. Nothing changes a network setting; the DNS,
MTU and reset actions stay in routes/network.py with their own confirmations.
Outside hosts are contacted only when the user presses a button.
"""
import http.client
import re
import socket
import ssl
import statistics
import subprocess
import threading
import time
import urllib.request

from core.state import IS_WINDOWS, _WIN_NO_WINDOW
from core.util import format_bytes, log_activity
from scanners.posture import run_powershell

SPEED_HOST = "speed.cloudflare.com"
UA = {"User-Agent": "WindowZenOptimizer"}
STREAMS = 4
PHASE_SECONDS = 8
PHASE_MAX_BYTES = 200 * 1024 * 1024          # per direction, so a fast line has a known ceiling
DOWN_CHUNK = 25_000_000
UP_BYTES = 384 * 64 * 1024              # 24 MB per upload request

NOTE = ("This measures your connection to Cloudflare's nearest test server right now. WindowZen "
        "does not change your connection's speed. Wi-Fi, other devices and VPNs affect the result.")


class NetToolError(Exception):
    pass


# ─── Speed test ────────────────────────────────────────────────
_speed_lock = threading.Lock()
_speed = {"status": "idle", "progress": 0, "message": "", "result": None, "note": NOTE}


def speed_status():
    return dict(_speed, max_data=format_bytes(2 * PHASE_MAX_BYTES))


def _connect():
    return http.client.HTTPSConnection(SPEED_HOST, timeout=15, context=ssl.create_default_context())


def _tcp_round_trip():
    start = time.perf_counter()
    with socket.create_connection((SPEED_HOST, 443), timeout=5):
        return (time.perf_counter() - start) * 1000


def measure_latency(samples=10, probe=_tcp_round_trip):
    """(median, jitter) in ms of opening a TCP connection: one network round
    trip. Timing an HTTP request instead would add the server's own work."""
    times = [probe() for _ in range(samples)]
    jitter = statistics.mean(abs(a - b) for a, b in zip(times, times[1:]))
    return round(statistics.median(times), 1), round(jitter, 1)


def _ok(status):
    if status == 429:
        raise NetToolError("the test server is limiting requests from your connection after "
                           "recent tests. Wait a few minutes and measure again.")
    if status != 200:
        raise NetToolError(f"the test server answered {status}.")


class _Phase:
    """Several streams for a fixed time. The first half second (TCP ramp-up)
    is not counted."""

    def __init__(self, worker, seconds=PHASE_SECONDS, warmup=0.5):
        self.worker, self.seconds, self.warmup = worker, seconds, warmup
        self.bytes = 0
        self.lock = threading.Lock()
        self.errors = []

    def add(self, n):
        with self.lock:
            self.bytes += n

    def done(self):
        return time.perf_counter() >= self.end or self.bytes >= PHASE_MAX_BYTES

    def _guard(self):
        try:
            self.worker(self)
        except (OSError, http.client.HTTPException, NetToolError) as e:
            self.errors.append(str(e) or type(e).__name__)

    def run(self, on_tick):
        start = time.perf_counter()
        self.end = start + self.seconds
        threads = [threading.Thread(target=self._guard, daemon=True) for _ in range(STREAMS)]
        for t in threads:
            t.start()
        marks, last, stalled, ticks = (0, start), 0, 0, 0
        while any(t.is_alive() for t in threads) and not self.done():
            time.sleep(0.25)
            now, total = time.perf_counter(), self.bytes
            if marks[1] == start and now - start >= self.warmup:
                marks = (total, now)
            elif marks[1] != start:
                ticks += 1
                stalled += total == last
            last = total
            on_tick(min(1.0, (now - start) / self.seconds))
        stop, total = time.perf_counter(), self.bytes
        self.end = 0                          # tell every stream to finish
        for t in threads:
            t.join(timeout=3)
        if not total:
            raise NetToolError(self.errors[0] if self.errors else "No data was transferred.")
        if total <= marks[0]:
            marks = (0, start)
        # Pauses in which nothing at all moved mean the test server (or the
        # line) stopped answering; the average is then not a fair reading.
        self.unsteady = bool(self.errors) or (ticks > 0 and stalled / ticks > 0.15)
        return round((total - marks[0]) * 8 / max(0.001, stop - marks[1]) / 1e6, 1), total


def _down(phase):
    while not phase.done():
        conn = _connect()
        try:
            conn.request("GET", f"/__down?bytes={DOWN_CHUNK}", headers=UA)
            r = conn.getresponse()
            _ok(r.status)
            while not phase.done():
                block = r.read(64 * 1024)
                if not block:
                    break
                phase.add(len(block))
        finally:
            conn.close()


def _up(phase):
    block = bytes(64 * 1024)
    while not phase.done():
        conn = _connect()
        try:
            conn.putrequest("POST", "/__up")
            for k, v in {**UA, "Content-Type": "application/octet-stream",
                         "Content-Length": str(UP_BYTES)}.items():
                conn.putheader(k, v)
            conn.endheaders()
            for _ in range(UP_BYTES // len(block)):
                if phase.done():
                    return                    # time is up: drop the connection
                conn.send(block)
                phase.add(len(block))
            r = conn.getresponse()
            r.read()
            _ok(r.status)
        finally:
            conn.close()


def _run_speed():
    try:
        _speed.update(message="Measuring latency…", progress=2)
        ping, jitter = measure_latency()
        _speed.update(message="Measuring download…", progress=10)
        d, u = _Phase(_down), _Phase(_up)
        down, down_bytes = d.run(lambda f: _speed.update(progress=10 + int(f * 44)))
        _speed.update(message="Measuring upload…", progress=55)
        up, up_bytes = u.run(lambda f: _speed.update(progress=55 + int(f * 44)))
        result = {"ping_ms": ping, "jitter_ms": jitter, "down_mbps": down, "up_mbps": up,
                  "unsteady": d.unsteady or u.unsteady,
                  "data_used": format_bytes(down_bytes + up_bytes),
                  "measured_at": time.strftime("%Y-%m-%d %H:%M")}
        _speed.update(status="done", progress=100, message="Measurement finished.", result=result)
        log_activity(f"Speed test: {down} Mbps down, {up} Mbps up, {ping} ms", "SUCCESS")
    except Exception as e:
        _speed.update(status="failed", message=f"The speed test could not finish: {e}")
        log_activity(_speed["message"], "WARN")


def start_speed_test():
    with _speed_lock:
        if _speed["status"] == "running":
            raise NetToolError("A speed test is already running.")
        _speed.update(status="running", progress=0, message="Starting…", result=None)
    threading.Thread(target=_run_speed, daemon=True).start()


# ─── Ping / traceroute ─────────────────────────────────────────
_HOST_RE = re.compile(r"(?=.{1,253}\Z)[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?\.?\Z")
_IP6_RE = re.compile(r"(?=[^:]*:[^:]*:)[0-9A-Fa-f:.]{2,45}\Z")
_probe_lock = threading.Lock()
_probe = {"status": "idle", "kind": "", "host": "", "output": "", "summary": ""}
_probe_proc = None


def valid_host(host):
    """A bare host name or IP address. Nothing that could read as an option."""
    return bool(_HOST_RE.match(host or "") or _IP6_RE.match(host or ""))


def probe_status():
    return dict(_probe)


def summarize_ping(output):
    """Computed from the reply lines, which look the same in any language."""
    times = [int(t) for t in re.findall(r"[=<]\s*(\d+)\s*ms.*TTL", output, re.I)]
    if not times:
        return "No replies. The host may be down, or may ignore ping."
    return (f"{len(times)} replies · fastest {min(times)} ms · average "
            f"{round(sum(times) / len(times))} ms · slowest {max(times)} ms")


def _run_probe(args):
    global _probe_proc
    try:
        _probe_proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, creationflags=_WIN_NO_WINDOW)
        with _probe_proc.stdout as out:
            for raw in out:
                _probe["output"] = (_probe["output"] + raw.decode("oem", "replace").rstrip() + "\n")[-20000:]
        _probe_proc.wait()
        if _probe["status"] == "running":
            _probe.update(status="done", summary=summarize_ping(_probe["output"]) if _probe["kind"] == "ping" else "")
    except OSError as e:
        _probe.update(status="failed", summary=str(e))


def start_probe(kind, host):
    host = (host or "").strip()
    if not valid_host(host):
        raise NetToolError("Enter a host name or IP address, for example example.com or 1.1.1.1.")
    if not IS_WINDOWS:
        raise NetToolError("Available on Windows only.")
    args = {"ping": ["ping", "-n", "8", host],
            "trace": ["tracert", "-d", "-h", "30", "-w", "1500", host]}.get(kind)
    if not args:
        raise NetToolError("Unknown test.")
    with _probe_lock:
        if _probe["status"] == "running":
            raise NetToolError("A test is already running.")
        _probe.update(status="running", kind=kind, host=host, output="", summary="")
    threading.Thread(target=_run_probe, args=(args,), daemon=True).start()


def cancel_probe():
    p = _probe_proc
    if _probe["status"] == "running" and p and p.poll() is None:
        _probe.update(status="cancelled", summary="Stopped.")
        p.kill()                      # our own child process


# ─── My connection ─────────────────────────────────────────────
_PS_CONFIG = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$rows = @(Get-NetIPConfiguration -All | ForEach-Object {
  @{ name="$($_.InterfaceAlias)"; description="$($_.InterfaceDescription)"
     status="$($_.NetAdapter.Status)"; link="$($_.NetAdapter.LinkSpeed)"; mac="$($_.NetAdapter.MacAddress)"
     ipv4=@($_.IPv4Address | ForEach-Object { "$($_.IPAddress)" })
     ipv6=@($_.IPv6Address | ForEach-Object { "$($_.IPAddress)" })
     gateway=@(@($_.IPv4DefaultGateway) + @($_.IPv6DefaultGateway) | Where-Object { $_ } | ForEach-Object { "$($_.NextHop)" })
     dns=@($_.DNSServer | ForEach-Object { $_.ServerAddresses } | Where-Object { $_ }) }
})
@{ adapters = $rows } | ConvertTo-Json -Depth 4 -Compress
"""


def connection_info(ps=run_powershell):
    data = ps(_PS_CONFIG, 60)
    rows = data.get("adapters") if isinstance(data, dict) else None
    if isinstance(rows, dict):
        rows = [rows]
    out = []
    for r in rows or []:
        row = {k: r.get(k) or "" for k in ("name", "description", "status", "link", "mac")}
        for k in ("ipv4", "ipv6", "gateway", "dns"):
            v = r.get(k) or []
            row[k] = list(dict.fromkeys([v] if isinstance(v, str) else v))
        row["connected"] = row["status"].lower() == "up"
        out.append(row)
    out.sort(key=lambda r: (not r["gateway"], not r["connected"], r["name"].lower()))
    return {"adapters": out, "ok": rows is not None}


def public_ip():
    """The address websites see. Asks Cloudflare, so only on the user's click."""
    req = urllib.request.Request("https://www.cloudflare.com/cdn-cgi/trace", headers=UA)
    with urllib.request.urlopen(req, timeout=10) as r:
        text = r.read(4096).decode("utf-8", "replace")
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if not fields.get("ip"):
        raise NetToolError("The lookup did not return an address.")
    return {"ip": fields["ip"], "country": fields.get("loc", "")}
