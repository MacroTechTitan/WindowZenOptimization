"""Battery health from Windows' own ``powercfg /batteryreport`` (read-only)."""
import os
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from core.appdata import data_dir
from core.state import IS_WINDOWS, _WIN_NO_WINDOW


def _int(text):
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def parse_report(data):
    """{batteries: [...], usage: [...]} from the XML form of the report.

    A value the battery does not report is None. Wear is worked out only when
    both capacities are present.
    """
    root = ET.fromstring(data)
    for e in root.iter():
        e.tag = e.tag.rsplit("}", 1)[-1]
    batteries = []
    for b in root.iterfind("./Batteries/Battery"):
        design, full = _int(b.findtext("DesignCapacity")), _int(b.findtext("FullChargeCapacity"))
        batteries.append({
            "name": (b.findtext("Id") or "").strip() or "Battery",
            "manufacturer": (b.findtext("Manufacturer") or "").strip(),
            "chemistry": (b.findtext("Chemistry") or "").strip(),
            "design_mwh": design or None, "full_mwh": full or None,
            "cycles": _int(b.findtext("CycleCount")) or None,
            # A new battery can hold slightly more than its design figure.
            "wear_percent": max(0, round((design - full) * 100 / design, 1)) if design and full else None})
    usage = []
    for u in root.iterfind("./RecentUsage/UsageEntry"):
        full = _int(u.get("FullChargeCapacity"))
        if full and u.get("EntryType") != "ReportGenerated":
            usage.append({"time": (u.get("LocalTimestamp") or "").replace("T", " ")[:16],
                          "state": u.get("EntryType") or "", "source": "Plugged in" if u.get("Ac") == "1" else "Battery",
                          "charge_percent": min(100, round(_int(u.get("ChargeCapacity")) * 100 / full))})
    return {"batteries": batteries, "usage": usage[-20:][::-1]}


def _powercfg(path, xml):
    args = ["powercfg", "/batteryreport"] + (["/xml"] if xml else []) + ["/output", path]
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=60,
                       creationflags=_WIN_NO_WINDOW)
    return r.returncode == 0 and os.path.isfile(path)


def report(powercfg=_powercfg):
    """``present`` False hides the panel: no battery, so nothing to show."""
    out = {"present": False, "batteries": [], "usage": [], "error": ""}
    if not IS_WINDOWS:
        return out
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "battery.xml")
        try:
            if not powercfg(path, True):
                return {**out, "error": "Windows did not create a battery report."}
            with open(path, "rb") as f:
                out.update(parse_report(f.read()))
        except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as e:
            return {**out, "error": f"The battery report could not be read: {e}"}
    out["present"] = bool(out["batteries"])
    return out


def full_report(powercfg=_powercfg):
    """Write Windows' full HTML report and return its path, or ''."""
    path = os.path.join(data_dir(), "battery-report.html")
    try:
        return path if powercfg(path, False) else ""
    except (OSError, subprocess.SubprocessError):
        return ""
