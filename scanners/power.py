"""Windows power plans (#12) — READ ONLY. cleaners/power.py switches/restores.

Plans are read from ``powercfg /list``. High Performance has a fixed
built-in GUID. Ultimate Performance does not: enabling it duplicates the
hidden template (e9a42b02-…) under a NEW random GUID, so it is recognised by
the template GUID or by its (English) name. Windows Server and modern-standby
laptops often have neither — that is reported, never "fixed" by creating one.
"""
import re

from scanners.network import run_cmd

HIGH_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
ULTIMATE_TEMPLATE_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"
BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"

_LINE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
                   r"\s*(?:\((.*?)\))?\s*(\*)?\s*$")


def list_plans(run=run_cmd):
    """(plans, error). plans = [{guid, name, active}]."""
    rc, out = run(["powercfg", "/list"], 30)
    if rc != 0:
        return [], (out or "powercfg failed").strip()[:200]
    plans = []
    for line in (out or "").splitlines():
        m = _LINE.search(line.strip())
        if m:
            plans.append({"guid": m.group(1).lower(), "name": (m.group(2) or "").strip(),
                          "active": bool(m.group(3))})
    return plans, ""


def find_target(plans, target):
    """The plan dict for 'high' / 'ultimate', or None when absent."""
    if target == "high":
        return next((p for p in plans if p["guid"] == HIGH_GUID), None)
    if target == "ultimate":
        return next((p for p in plans if p["guid"] == ULTIMATE_TEMPLATE_GUID
                     or "ultimate performance" in p["name"].lower()), None)
    return None


def power_report(run=run_cmd):
    from core import session_state
    plans, err = list_plans(run)
    active = next((p for p in plans if p["active"]), None)
    prior = session_state.get("power_plan_prior")
    targets = {t: find_target(plans, t) for t in ("high", "ultimate")}
    return {
        "plans": plans, "active": active, "error": err,
        "high": targets["high"], "ultimate": targets["ultimate"],
        "prior": prior,
        "on_compute_plan": bool(active and any(t and t["guid"] == active["guid"]
                                               for t in targets.values())),
        "note": ("High/Ultimate Performance keep the CPU at higher clocks and stop it parking "
                 "cores, so long runs are not slowed by power saving. They use more power. "
                 "Your previous plan is saved and restored exactly."),
    }
