"""Disk-fills-mid-run guard (#17) — report + optional watch. NEVER deletes.

A full disk kills a long training run (checkpoint writes fail). This module
reports free space per fixed drive and can WATCH one drive: a daemon thread
polls free space, tracks the fill rate, and raises an in-app alert when free
space drops to the threshold — or earlier, when the current rate would reach
it within EARLY_WARNING_S. The watch lives in this process: it stops on
request or when the app closes.
"""
import threading
import time
from collections import deque
from datetime import datetime

import psutil

from core.util import log_activity, format_bytes

GIB = 1024 ** 3
DEFAULT_INTERVAL_S = 10
EARLY_WARNING_S = 15 * 60
RATE_WINDOW_S = 120


def drives(usage=psutil.disk_usage, parts=psutil.disk_partitions):
    out = []
    for p in parts(all=False):
        opts = (p.opts or "").lower()
        if "cdrom" in opts or "removable" in opts:
            continue
        try:
            u = usage(p.mountpoint)
        except (OSError, PermissionError):
            continue
        out.append({"drive": p.mountpoint.rstrip("\\") or p.mountpoint, "mountpoint": p.mountpoint,
                    "fstype": p.fstype, "total": u.total, "free": u.free, "percent_used": u.percent,
                    "total_fmt": format_bytes(u.total), "free_fmt": format_bytes(u.free)})
    return out


def _eta_text(seconds):
    if seconds is None:
        return "—"
    if seconds < 90:
        return f"~{int(seconds)} s"
    if seconds < 5400:
        return f"~{int(seconds // 60)} min"
    return f"~{seconds / 3600:.1f} h"


class DiskWatch:
    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.state = {"watching": False, "alerts": [], "alert_seq": 0}

    def start(self, mountpoint, threshold_gb=10, threshold_pct=5, interval=DEFAULT_INTERVAL_S,
              usage=psutil.disk_usage):
        self.stop()
        u = usage(mountpoint)
        threshold = max(float(threshold_gb) * GIB, u.total * float(threshold_pct) / 100.0)
        with self._lock:
            self._stop = threading.Event()
            self.state = {
                "watching": True, "drive": mountpoint.rstrip("\\") or mountpoint, "mountpoint": mountpoint,
                "threshold_gb": float(threshold_gb), "threshold_pct": float(threshold_pct),
                "threshold_bytes": int(threshold), "threshold_fmt": format_bytes(int(threshold)),
                "interval": interval, "total": u.total, "free": u.free, "free_fmt": format_bytes(u.free),
                "rate_bps": None, "rate_fmt": "—", "eta_threshold": "—", "eta_full": "—",
                "level": "good", "message": "Watching.", "alerts": [], "alert_seq": 0,
                "started_at": datetime.now().strftime("%H:%M:%S"), "last_check": None,
            }
        samples = deque()
        stop = self._stop

        def loop():
            alerted = None
            while not stop.is_set():
                try:
                    free = usage(mountpoint).free
                except OSError as e:
                    with self._lock:
                        self.state.update(message=f"Cannot read the drive: {e}", level="info")
                    stop.wait(interval)
                    continue
                now = time.time()
                samples.append((now, free))
                while samples and now - samples[0][0] > RATE_WINDOW_S and len(samples) > 2:
                    samples.popleft()
                rate = None
                if len(samples) >= 2 and now > samples[0][0]:
                    rate = (free - samples[0][1]) / (now - samples[0][0])   # negative = filling
                eta_thr = eta_full = None
                if rate is not None and rate < 0:
                    eta_thr = max(0.0, (free - threshold) / -rate)
                    eta_full = free / -rate
                if free <= threshold:
                    level = "low"
                    msg = (f"Drive {self.state['drive']} is down to {format_bytes(free)} free — at or below "
                           f"your {format_bytes(int(threshold))} threshold. Free space before the run's next write fails.")
                elif eta_thr is not None and eta_thr <= EARLY_WARNING_S:
                    level = "watch"
                    msg = (f"Drive {self.state['drive']} is filling at {format_bytes(-rate)}/s and will reach "
                           f"your threshold in {_eta_text(eta_thr)} (full in {_eta_text(eta_full)}).")
                else:
                    level = "good"
                    msg = f"{format_bytes(free)} free — above your threshold."
                with self._lock:
                    self.state.update(free=free, free_fmt=format_bytes(free), rate_bps=rate,
                                      rate_fmt=(f"{format_bytes(abs(rate))}/s {'filling' if rate < 0 else 'freeing'}"
                                                if rate else "steady"),
                                      eta_threshold=_eta_text(eta_thr), eta_full=_eta_text(eta_full),
                                      level=level, message=msg,
                                      last_check=datetime.now().strftime("%H:%M:%S"))
                    if level in ("low", "watch") and alerted != level:
                        self.state["alert_seq"] += 1
                        self.state["alerts"] = (self.state["alerts"] + [{
                            "seq": self.state["alert_seq"], "level": level, "message": msg,
                            "time": self.state["last_check"]}])[-20:]
                        log_activity(f"Disk guard: {msg}", "WARN")
                    alerted = level if level != "good" else None
                stop.wait(interval)

        self._thread = threading.Thread(target=loop, daemon=True, name="aiw-disk-guard")
        self._thread.start()
        log_activity(f"Disk guard: watching {self.state['drive']} — alert at "
                     f"{self.state['threshold_fmt']} free", "INFO")
        return self.status()

    def stop(self):
        was = self.state.get("watching")
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        with self._lock:
            self.state["watching"] = False
        if was:
            log_activity(f"Disk guard: stopped watching {self.state.get('drive')}", "INFO")
        return self.status()

    def status(self):
        with self._lock:
            return dict(self.state, alerts=list(self.state.get("alerts", [])))


watcher = DiskWatch()
