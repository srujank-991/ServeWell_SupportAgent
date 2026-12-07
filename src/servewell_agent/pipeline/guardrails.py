"""Step 5: safety checks. Each check returns (passed, message)."""
from servewell_agent.config import MIN_RETRIEVAL_SCORE

BLOCKED_WORDS = ["format c:", "delete database", "drop table", "rm -rf", "factory reset", "disable antivirus",
                 "disable firewall", "share your password", "registry edit"]
ALLOWED_ACTIONS = ["post_comment", "update_ticket", "escalate_to_l2"]


def check_retrieval(chunks):
    """Do we actually have a runbook for this? (low score = say so instead of guessing)"""
    if not chunks:
        return False, "No runbook found."
    if chunks[0]["score"] < MIN_RETRIEVAL_SCORE:
        return False, "Best runbook match score %.1f is below %.1f." % (chunks[0]["score"], MIN_RETRIEVAL_SCORE)
    return True, "Runbook match ok (score %.1f)." % chunks[0]["score"]


def check_grounding(guidance, chunks):
    """Every step must cite a chunk we really retrieved."""
    valid_ids = {c["id"] for c in chunks}
    bad = [s["text"][:50] for s in guidance["steps"] if s.get("source") not in valid_ids]
    if not guidance["steps"]:
        return False, "No steps produced."
    if bad:
        return False, "Steps without a valid source: %s" % bad
    return True, "All %d steps cite a retrieved runbook section." % len(guidance["steps"])


def check_unsafe_content(guidance):
    text = " ".join(s["text"].lower() for s in guidance["steps"])
    found = [w for w in BLOCKED_WORDS if w in text]
    if found:
        return False, "Unsafe instruction found: %s" % found
    return True, "No unsafe instructions."


def check_confidence(routing_result, threshold=0.5):
    if routing_result["confidence"] < threshold:
        return False, "Routing confidence %.2f is below %.2f." % (routing_result["confidence"], threshold)
    return True, "Routing confidence ok."


def check_action_allowed(action_name):
    if action_name not in ALLOWED_ACTIONS:
        return False, "Action '%s' is not on the allowed list." % action_name
    return True, "Action allowed."
