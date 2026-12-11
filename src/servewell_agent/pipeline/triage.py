"""Step 3: decide the routing.
Routing values: l1_guided, l2_escalation, needs_clarification.

Rules run first and are always available. If an LLM is available it makes the
final call, but it sees the rule result and the evidence."""
import re

# from servewell_agent.config import vprint   # only used by the commented-out code below
# from servewell_agent.llm import ask_json   # only used by the commented-out code below

# Topics that are backend/integration problems - L1 cannot fix these (seen in the training labels).
L2_TOPICS = ["loyalty"]

# Phrases in L1 history notes meaning L1 already escalated or its steps failed.
# On the 220 training tickets: fires on 89, all labelled l2_escalation (chosen on that same data).
HISTORY_L2_PATTERN = re.compile(r"escalat|did not resolve|not resolved|persists")


def history_notes(ticket):
    return [h.get("note", "") for h in ticket.get("ticket_history") or []]


def rule_based_routing(ticket, enriched):
    """Simple, explainable rules. Thresholds come from looking at the training labels."""
    if not enriched["asset_found"]:
        return "needs_clarification", "Asset ID in the ticket is not in the asset list; ask the store to confirm the asset.", ["asset_not_found"]

    if enriched["description_length"] < 50:
        return "needs_clarification", "Ticket description is too short to diagnose.", ["vague_description"]

    text = (ticket["subject"] + " " + ticket["description"]).lower()
    if any(w in text for w in L2_TOPICS):
        return "l2_escalation", "Backend integration issue (loyalty) - outside L1 runbooks.", ["l2_topic"]

    # Long ticket with earlier L1 notes = L1 already tried several things.
    if enriched["history_count"] > 0 and enriched["description_length"] > 600:
        return "l2_escalation", "L1 already worked on this and it is still unresolved.", ["history", "long_description"]

    # Short ticket, but the L1 notes say it was already escalated or the fix did not work.
    if any(HISTORY_L2_PATTERN.search(n.lower()) for n in history_notes(ticket)):
        return "l2_escalation", "L1 history notes say the issue was escalated or not resolved.", ["history_says_unresolved"]

    return "l1_guided", "Known issue type with no sign that L1 steps were exhausted.", []


def parse_confidence(value, default=0.5):
    """Model confidence as a float in [0, 1]. Accepts 0.8, "0.8" or "80%"; anything unreadable -> default.
    The default (0.5) is the guardrail threshold, so an unreadable value never looks more certain than it is."""
    try:
        if isinstance(value, str) and value.strip().endswith("%"):
            value = float(value.strip()[:-1]) / 100
        value = float(value)
    except (TypeError, ValueError):
        return default
    if value != value:                          # NaN
        return default
    return min(max(value, 0.0), 1.0)


# NOT USED: routing with the LLM now happens in agent.py (ROUTING_PROMPT, decide_routing_with_cases).
# Kept here, commented out, for reference.
# SYSTEM_PROMPT = """You are an L1 IT support triage assistant for ServeWell, a restaurant chain.
# Decide how to route the incident. Use ONLY the evidence given.
# Routing options:
# - l1_guided: a runbook can solve it and L1 has not already tried those steps.
# - l2_escalation: L1 steps were already tried without success, or it needs backend/hardware/engineering access.
# - needs_clarification: the ticket is too vague, contradictory, or refers to an asset/system that does not exist.
# Answer with JSON only: {"routing": "...", "confidence": 0.0-1.0, "reason": "one or two sentences"}"""
#
# '''
#
# New
# SYSTEM_PROMPT = """You are an L1 IT support triage assistant for ServeWell, a restaurant chain.
# Decide how to route the incident. Use ONLY the evidence given.
# Routing options:
# - l1_guided: a runbook can solve it and L1 has not already tried those steps.
# - l2_escalation: L1 steps were already tried without success, or it needs backend/hardware/engineering access.
# - needs_clarification: the ticket is too vague, contradictory, or refers to an asset/system that does not exist.
# Rules for reading the evidence:
# - Judge the L1 history notes only by what they literally say. If a note says the issue was "restored", "resolved" or "working", L1's attempt SUCCEEDED. Do not assume a fix was temporary unless a note says so.
# - The escalation flag is a weak signal. It alone is not evidence that L1 failed. Escalate only when the notes or ticket text show the L1 steps did not work, or the fix needs backend/hardware/engineering access.
# - If the rule-based suggestion is l1_guided and you find no explicit sign of failure in the notes, keep l1_guided.
# Answer with JSON only: {"routing": "...", "confidence": 0.0-1.0, "reason": "one or two sentences"}"""
# This adds the three-bullet "Rules for reading the evidence" block. Nothing else in the prompt changes.
# '''
#
# def decide_routing(ticket, enriched, chunks):
#     rule_route, rule_reason, signals = rule_based_routing(ticket, enriched)
#     vprint("\n=== RULE-BASED ROUTING ===")
#     vprint("Rule-based routing:", rule_route, "| reason:", rule_reason, "| signals:", signals)
#     result = {"routing": rule_route, "reason": rule_reason, "confidence": 0.6, "source": "rules", "signals": signals}
#
#     notes = history_notes(ticket)
#     notes_text = "\n".join("- " + n for n in notes) if notes else "none"
#     '''
#     New
# ...L1 history notes (%d):\n%s\nEscalation flag (weak signal, not proof L1 failed): %s\n\nWARNINGS...
# Only the label text changes. The arguments to the % formatting stay the same.
#     '''
#     evidence = "TICKET:\nSubject: %s\nDescription: %s\nPriority: %s\nL1 history notes (%d):\n%s\nEscalation flag: %s\n\nWARNINGS: %s\n\nTOP RUNBOOK SECTIONS: %s\n\nRULE-BASED SUGGESTION: %s (%s)" % (
#         ticket["subject"], ticket["description"], ticket["priority"], len(notes), notes_text,
#         ticket.get("escalation_flag"), enriched["warnings"] or "none",
#         [c["id"] for c in chunks], rule_route, rule_reason)
#     vprint("\n=== ROUTING EVIDENCE ===")
#     vprint(evidence)
#     vprint("\n=== LLM ROUTING DECISION ===")
#     answer = ask_json(SYSTEM_PROMPT, evidence)
#     if answer and answer.get("routing") in ("l1_guided", "l2_escalation", "needs_clarification"):
#         result = {"routing": answer["routing"], "reason": answer.get("reason", ""),
#                   "confidence": parse_confidence(answer.get("confidence")), "source": "llm", "signals": signals,
#                   "rule_suggestion": rule_route}
#     return result
