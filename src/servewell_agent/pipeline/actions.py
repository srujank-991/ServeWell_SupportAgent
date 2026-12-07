"""Step 6: simulated tools. Nothing here touches a real system - every action is
written to audit_log.jsonl. Write actions need human approval."""
from servewell_agent.audit import log
from servewell_agent.pipeline.guardrails import check_action_allowed


def ask_approval(action_name, details, auto_approve, context=None):
    """Human-in-the-loop checkpoint. `context` is the ticket summary, so the human sees why."""
    if auto_approve:
        return True
    print("\n>>> APPROVAL NEEDED: %s" % action_name)
    if context:
        print(context)          # route, reason, confidence, SLA, warnings, steps
    print("Payload:", details)
    return input("Approve? [y/N] ").strip().lower() == "y"


def run_action(action_name, ticket_id, payload, auto_approve=False, context=None):
    allowed, msg = check_action_allowed(action_name)
    if not allowed:
        log("action_blocked", {"ticket": ticket_id, "action": action_name, "why": msg})
        return {"status": "blocked", "why": msg}

    if not ask_approval(action_name, payload, auto_approve, context):
        log("action_rejected_by_human", {"ticket": ticket_id, "action": action_name})
        return {"status": "rejected_by_human"}

    log("action_done", {"ticket": ticket_id, "action": action_name, "payload": payload})
    return {"status": "done", "action": action_name}
