"""CaseAgent: runs one ticket through the whole pipeline, using runbooks and similar solved cases.

ticket -> enrich -> retrieve runbooks + retrieve similar solved cases
       -> route (rules first, LLM sees runbook text and past cases) -> guidance -> guardrails
       -> summary -> action (human approval) -> audit log

  * runbook docs used by similar cases get a score boost in retrieval
  * hard rules (asset not found, vague description) are final - the LLM cannot overrule them
  * the routing LLM sees the runbook TEXT (not just ids) and the similar cases as precedent
  * the guidance LLM also sees the cases, but every step must still cite a retrieved runbook section
"""
from collections import Counter

from servewell_agent.retrieval.case_memory import CaseMemory, format_cases
from servewell_agent.config import TOP_K, GUIDANCE_MAX_TOKENS, MAX_CHUNKS_PER_DOC, HUMAN_REVIEW_THRESHOLD
from servewell_agent.pipeline.enrich import enrich_ticket
from servewell_agent.pipeline.guardrails import check_retrieval, check_grounding, check_unsafe_content, check_confidence
from servewell_agent.pipeline.guidance import SYSTEM_PROMPT as GUIDANCE_PROMPT, usable_chunks, offline_steps
from servewell_agent.retrieval.knowledge_base import build_query
from servewell_agent.llm import ask_json
from servewell_agent.audit import log
from servewell_agent.pipeline.actions import run_action
from servewell_agent.pipeline.triage import rule_based_routing, parse_confidence

CASE_DOC_BOOST = 1.3          # multiplier for chunks from docs that similar solved cases used
N_CASES = 3
HARD_SIGNALS = {"asset_not_found", "vague_description"}

ROUTING_PROMPT = """You are an L1 IT support triage assistant for ServeWell, a restaurant chain.
Decide how to route the incident using ONLY the evidence given.
Routing options:
- l1_guided: a runbook can solve it and L1 has not already tried those steps without success.
- l2_escalation: L1 steps were already tried without success, or it needs backend/hardware/engineering access.
- needs_clarification: the ticket is too vague, contradictory, or refers to an asset/system that does not exist.
SIMILAR SOLVED CASES are precedent only. A ticket can look like a past case but differ in a way that
changes the route (prior L1 attempts, a different system, a contradiction). Judge THIS ticket on its own facts.
Answer with JSON only: {"routing": "...", "confidence": 0.0-1.0, "reason": "one or two sentences"}"""

'''
Read the prior L1 notes literally. A note saying the issue was "restored", "resolved" or "working"
means L1's attempt WORKED, so do not escalate for it. Never call a fix temporary or recurring unless
a note or the ticket text says so. The escalation flag alone is not proof that L1 failed.
'''
GUIDANCE_EXTRA = """
6. SIMILAR SOLVED CASES are context for choosing which steps matter. Never copy a step from a case.
   Every step must still come from the RUNBOOK EXCERPTS and cite an excerpt id.
7. A "Known bug" excerpt is a confirmed bug for this exact system version. If it matches the symptoms,
   add one step that names it and its fix, citing its id. If the fix needs admin or IT access
   (installing a patch, changing boot or system settings), the step must tell staff to ask IT to apply it,
   not to do it themselves."""


def known_bug_chunks(ticket, enriched):
    """Known bugs for this exact system version (from kb/system-specs/version-matrix.csv), as citable excerpts."""
    return [{"id": "system-specs/version-matrix.csv#%s" % (ticket.get("system_version") or "").replace(" ", "-"),
             "doc": "system-specs/version-matrix.csv", "heading": "Known bug",
             "text": "Known bug for %s: %s" % (ticket.get("system_version"), bug)}
            for bug in enriched["known_bugs"]]


def decide_routing_with_cases(ticket, enriched, chunks, cases):
    rule_route, rule_reason, signals = rule_based_routing(ticket, enriched)
    votes = dict(Counter(c["routing"] for c in cases))
    result = {"routing": rule_route, "reason": rule_reason, "confidence": 0.6, "source": "rules",
              "signals": signals, "case_votes": votes}
    if HARD_SIGNALS & set(signals):
        result["source"] = "rules (hard rule, LLM skipped)"
        return result

    runbook_text = "\n\n".join("[%s]\n%s" % (c["id"], c["text"][:600]) for c in chunks[:3])
    evidence = ("TICKET:\nSubject: %s\nDescription: %s\nPriority: %s\nL1 history notes: %d\n"
                "Prior L1 notes: %s\nEscalation flag: %s\n\nWARNINGS: %s\n\n"
                "TOP RUNBOOK SECTIONS:\n%s\n\nSIMILAR SOLVED CASES:\n%s\n\nRULE-BASED SUGGESTION: %s (%s)") % (
        ticket["subject"], ticket["description"], ticket["priority"], enriched["history_count"],
        [h["note"] for h in ticket.get("ticket_history", [])], ticket.get("escalation_flag"),
        enriched["warnings"] or "none", runbook_text, format_cases(cases), rule_route, rule_reason)
    result["evidence"] = evidence

    answer = ask_json(ROUTING_PROMPT, evidence)
    if answer and answer.get("routing") in ("l1_guided", "l2_escalation", "needs_clarification"):
        result.update({"routing": answer["routing"], "reason": answer.get("reason", ""),
                       "confidence": parse_confidence(answer.get("confidence")), "source": "llm",
                       "rule_suggestion": rule_route})
    return result


def write_guidance_with_cases(ticket, enriched, chunks, cases):
    excerpts = "\n\n".join("[%s]\n%s" % (c["id"], c["text"][:1800]) for c in chunks)
    prompt = "TICKET: %s\n%s\nSystem version: %s\nPrior L1 notes: %s\n\nRUNBOOK EXCERPTS:\n%s\n\nSIMILAR SOLVED CASES:\n%s" % (
        ticket["subject"], ticket["description"], ticket.get("system_version"),
        [h["note"] for h in ticket.get("ticket_history", [])], excerpts, format_cases(cases, desc_chars=150))
    answer = ask_json(GUIDANCE_PROMPT + GUIDANCE_EXTRA, prompt, max_tokens=GUIDANCE_MAX_TOKENS)
    if answer and answer.get("steps"):
        answer["source"] = "llm"
        # The model sometimes leaves these out; make_summary needs both.
        answer.setdefault("summary_for_store", "Please follow the steps below and tell us the result.")
        answer.setdefault("confirm_question", "Does the problem still happen after these steps?")
        return answer
    return {"steps": offline_steps(chunks), "source": "offline",
            "summary_for_store": "We found a runbook for this issue. Please follow the steps below and tell us the result.",
            "confirm_question": "Does the problem still happen after these steps?"}


class CaseAgent:
    def __init__(self, kb, assets, stores, sla, version_matrix, auto_approve=False, memory=None):
        self.kb, self.assets, self.stores, self.sla, self.vm = kb, assets, stores, sla, version_matrix
        self.auto_approve = auto_approve
        self.memory = memory or CaseMemory()
   #This class runs one ticket through the whole pipeline, using runbooks and similar solved cases.
    def retrieve(self, ticket, enriched, cases, max_per_doc=None):
        """Top runbook sections for this ticket. Sections from docs that similar cases used are boosted,
        and at most `max_per_doc` sections come from any one doc (0 = no cap), so one long runbook
        cannot fill every slot. Returns (chunks, boosted doc names)."""
        max_per_doc = MAX_CHUNKS_PER_DOC if max_per_doc is None else max_per_doc
        chunks = self.kb.search(build_query(ticket, enriched), category=ticket["category"], top_k=100000)
        boost_docs = {d for c in cases for d in c["docs"]}
        #system = (ticket.get("system_version") or "").split(" ")[0].lower()   # e.g. "orbitpos"
        for c in chunks:
            if c["doc"] in boost_docs:
                c["score"] = round(c["score"] * CASE_DOC_BOOST, 2)
                """
                if system and c["doc"] == "system-specs/%s.md" % system:
                c["score"] = round(c["score"] * 1.5, 2)
                """
        chunks.sort(key=lambda c: c["score"], reverse=True)
        picked, per_doc = [], Counter()
        for c in chunks:
            if max_per_doc and per_doc[c["doc"]] >= max_per_doc:
                continue
            per_doc[c["doc"]] += 1
            picked.append(c)
            if len(picked) == TOP_K:
                break
        return picked, boost_docs

    def process(self, ticket):
        trace = {"ticket_id": ticket["ticket_id"], "checks": []}

        # 1. enrich
        enriched = enrich_ticket(ticket, self.assets, self.stores, self.sla, self.vm)
        trace["enriched"] = enriched

        # 2a. similar solved cases (the ticket's own label is excluded inside search)
        cases = self.memory.search(ticket, top_k=N_CASES)
        trace["similar_cases"] = [{"id": c["ticket_id"], "score": c["score"], "routing": c["routing"],
                                   "docs": c["docs"], "subject": c["subject"]} for c in cases]

        # 2b. runbook retrieval, boosted toward docs that similar cases used
        chunks, boost_docs = self.retrieve(ticket, enriched, cases)
        trace["boosted_docs"] = sorted(boost_docs)
        trace["retrieved"] = [{"id": c["id"], "score": c["score"]} for c in chunks]
        trace["retrieved_docs"] = list(dict.fromkeys(c["doc"] for c in chunks))
        ok, msg = check_retrieval(chunks)
        trace["checks"].append(("retrieval", ok, msg))

        # 3. routing
        routing = decide_routing_with_cases(ticket, enriched, chunks, cases)
        ok_conf, msg = check_confidence(routing)
        trace["checks"].append(("confidence", ok_conf, msg))
        if not ok_conf:
            routing["routing"] = "needs_clarification"
        if not ok and routing["routing"] == "l1_guided":
            routing["routing"] = "needs_clarification"
            routing["reason"] += " (No good runbook match, so asking for more detail.)"
        trace["routing"] = routing

        # 4. guidance + guardrails (unchanged logic)
        guidance = None
        if routing["routing"] == "l1_guided":
            step_chunks = usable_chunks(chunks) + known_bug_chunks(ticket, enriched)
            guidance = write_guidance_with_cases(ticket, enriched, step_chunks, cases)
            for name, fn in (("grounding", lambda: check_grounding(guidance, step_chunks)),
                             ("unsafe_content", lambda: check_unsafe_content(guidance))):
                passed, msg = fn()
                trace["checks"].append((name, passed, msg))
                if not passed:
                    routing["routing"] = "l2_escalation"
                    routing["reason"] = "Guardrail '%s' failed: %s Sending to a human." % (name, msg)
                    guidance = None
                    break
        trace["guidance"] = guidance

        # 5. summary first, so the human approving the action can read it; 6. actions
        trace["summary"] = self.make_summary(ticket, routing, guidance, enriched)
        trace["action_results"] = self.take_actions(ticket, routing, guidance, enriched, trace["summary"])
        log("ticket_processed", {"ticket": ticket["ticket_id"], "routing": routing["routing"],
                                 "agent": "case_agent", "similar_cases": trace["similar_cases"],
                                 "reason": routing["reason"],
                                 "confidence": routing["confidence"],
                                 "decided_by": routing["source"],
                                 "rule_suggestion": routing.get("rule_suggestion"),
                                 "case_votes": routing.get("case_votes"),            # e.g. {"l2_escalation": 3}
                                 "guidance_source": guidance["source"] if guidance else None,
                                 "retrieved": trace["retrieved"], "checks": trace["checks"]})
        return trace

    def take_actions(self, ticket, routing, guidance, enriched, summary=None):
        tid, results = ticket["ticket_id"], []
        r = routing["routing"]
        # Confident decisions run automatically; the rest wait for a human. --auto-approve skips all prompts.
        auto = self.auto_approve or routing["confidence"] > HUMAN_REVIEW_THRESHOLD
        # What the human sees at the approval prompt: who decided, how sure, and the full summary.
        context = "Decided by: %s | confidence %.2f\n%s" % (routing["source"], routing["confidence"], summary or "")
        if r == "l1_guided":
            results.append(run_action("post_comment", tid, {"steps": [s["text"] for s in guidance["steps"]]},
                                      auto, context))
        elif r == "l2_escalation":
            payload = {"reason": routing["reason"], "asset": ticket.get("asset_id"), "sla": enriched["sla"],
                       "already_tried": [h["note"] for h in ticket.get("ticket_history", [])]}
            results.append(run_action("escalate_to_l2", tid, payload, auto, context))
        else:
            results.append(run_action("post_comment", tid, {"question": routing["reason"]}, auto, context))
        return results

    def make_summary(self, ticket, routing, guidance, enriched):
        lines = ["Ticket %s | %s | %s" % (ticket["ticket_id"], ticket["priority"], ticket["subject"]),
                 "Routing: %s - %s" % (routing["routing"], routing["reason"])]
        if enriched["sla"]:
            lines.append("SLA: first response %s min, resolve %s min, escalate to L2 after %s min" % (
                enriched["sla"]["first_response_minutes"], enriched["sla"]["resolution_target_minutes"],
                enriched["sla"]["escalation_to_l2_minutes"]))
        for w in enriched["warnings"]:
            lines.append("Warning: " + w)
        for b in enriched["known_bugs"]:
            lines.append("Known bug for this version: " + b)
        if guidance:
            lines.append("")
            lines.append(guidance["summary_for_store"])
            for i, s in enumerate(guidance["steps"], 1):
                lines.append("  %d. %s  [%s]" % (i, s["text"], s["source"]))
            lines.append(guidance["confirm_question"])
        elif routing["routing"] == "needs_clarification":
            lines.append("Please send: exact asset ID, what is shown on screen, when it started, and what was already tried.")
        return "\n".join(lines)
