"""Switch to a compute power plan and back (#12) — reversible.

Before the FIRST switch the previously active plan's GUID is saved in
core.session_state (never overwritten by our own later switches), so
"Restore" returns to exactly what the user had. A target plan that does not
exist on this machine (common on Windows Server) is a clear no-op; this
module never creates a plan. Every switch is logged with an undo entry.
"""
from core import activity_log, session_state
from core.util import log_activity, log_undo
from scanners.network import run_cmd
from scanners.power import list_plans, find_target

PRIOR_KEY = "power_plan_prior"


def set_compute_plan(target, confirm=False, run=run_cmd):
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    if target not in ("high", "ultimate"):
        return {"status": "error", "message": "Target must be 'high' or 'ultimate'."}, 400
    plans, err = list_plans(run)
    if err:
        return {"status": "error", "message": f"Could not read power plans: {err}"}, 500
    plan = find_target(plans, target)
    label = "Ultimate Performance" if target == "ultimate" else "High Performance"
    if not plan:
        return {"status": "noop", "changed": False,
                "message": f"This machine has no {label} plan (common on Windows Server and "
                           f"modern-standby laptops). Nothing was changed."}, 200
    return _switch(plan, plans, run)


def set_plan(guid, confirm=False, run=run_cmd):
    """Switch to any plan already installed on this PC. Creates none."""
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    plans, err = list_plans(run)
    if err:
        return {"status": "error", "message": f"Could not read power plans: {err}"}, 500
    plan = next((p for p in plans if p["guid"] == str(guid).lower()), None)
    if not plan:
        return {"status": "error", "message": "That power plan is not installed on this PC."}, 404
    return _switch(plan, plans, run)


def _switch(plan, plans, run):
    active = next((p for p in plans if p["active"]), None)
    if active and active["guid"] == plan["guid"]:
        return {"status": "noop", "changed": False,
                "message": f"{plan['name']} is already the active plan."}, 200

    if active and not session_state.get(PRIOR_KEY):
        session_state.update(PRIOR_KEY, {"guid": active["guid"], "name": active["name"]})
    rc, out = run(["powercfg", "/setactive", plan["guid"]], 30)
    op = activity_log.start("power_plan")
    if rc != 0:
        activity_log.add_section(op, "Power plan", errors=[{"path": plan["guid"], "error": out}])
        activity_log.finish(op, status="failed", message=f"powercfg /setactive failed: {out}")
        return {"status": "error", "message": f"powercfg /setactive failed: {(out or '').strip()[:200]}"}, 500
    prior = session_state.get(PRIOR_KEY) or {}
    activity_log.add_section(op, "Power plan", count=1,
                             note=f"Switched from {prior.get('name') or '?'} to {plan['name']}. "
                                  f"Restore returns to {prior.get('name') or 'the previous plan'}.")
    activity_log.finish(op, message=f"Power plan set to {plan['name']}.")
    log_activity(f"Power plan switched to {plan['name']} ({plan['guid']}) — "
                 f"previous: {prior.get('name')} ({prior.get('guid')})", "SUCCESS")
    log_undo("power_plan", f"Power plan set to {plan['name']}",
             {"prior_guid": prior.get("guid"), "prior_name": prior.get("name"),
              "set_guid": plan["guid"], "revert": f"powercfg /setactive {prior.get('guid')}"})
    return {"status": "ok", "changed": True, "active": plan, "prior": prior,
            "message": f"{plan['name']} is now active. Restore returns to {prior.get('name')}."}, 200


def restore_plan(confirm=False, run=run_cmd):
    if not confirm:
        return {"status": "error", "requires": "confirm",
                "message": "Explicit confirmation required: send confirm=true."}, 400
    prior = session_state.get(PRIOR_KEY)
    if not prior or not prior.get("guid"):
        return {"status": "noop", "changed": False,
                "message": "No saved plan to restore — the plan was not changed by this app."}, 200
    plans, err = list_plans(run)
    if not err and not any(p["guid"] == prior["guid"] for p in plans):
        session_state.update(PRIOR_KEY, None)
        return {"status": "error", "message": f"The saved plan ({prior.get('name')}) no longer exists. "
                                              f"Pick a plan in Control Panel → Power Options."}, 409
    rc, out = run(["powercfg", "/setactive", prior["guid"]], 30)
    if rc != 0:
        return {"status": "error", "message": f"powercfg /setactive failed: {(out or '').strip()[:200]}"}, 500
    session_state.update(PRIOR_KEY, None)
    op = activity_log.start("power_plan")
    activity_log.add_section(op, "Power plan", count=1, note=f"Restored {prior.get('name')}.")
    activity_log.finish(op, message=f"Power plan restored to {prior.get('name')}.")
    log_activity(f"Power plan restored to {prior.get('name')} ({prior['guid']})", "SUCCESS")
    return {"status": "ok", "changed": True, "restored": prior,
            "message": f"Restored {prior.get('name')}."}, 200
