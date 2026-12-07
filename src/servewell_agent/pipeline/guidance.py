"""Step 4: write step-by-step guidance for the store, grounded in retrieved runbook chunks.
Online mode: the LLM writes the steps and must cite chunk ids.
Offline mode: we copy the numbered steps straight out of the best runbook chunk."""
import re

from servewell_agent.config import GUIDANCE_MAX_TOKENS, vprint
from servewell_agent.llm import ask_json

SYSTEM_PROMPT = """You help restaurant store staff fix IT problems. Write short, safe, numbered steps.
RULES:
1. Use ONLY the runbook excerpts provided. Do not invent steps, menus, or commands.
2. Every step must have a "source" that is one of the excerpt ids.
3. Choose steps that match the system version in the ticket.
4. Skip steps the ticket says were already tried.
5. Use simple words. Staff are not engineers.
Answer with JSON only:
{"steps": [{"text": "...", "source": "<excerpt id>"}], "summary_for_store": "2-3 sentences", "confirm_question": "how will the store confirm it is fixed?"}"""


SKIP_HEADINGS = ["escalat", "related", "overview", "affected", "symptom", "information to collect", "ticket format"]


def usable_chunks(chunks, limit=5):
    """Keep only chunks that contain actual fix steps (drop overview / escalation / symptom sections)."""
    keep = [c for c in chunks if not any(w in c["heading"].lower() for w in SKIP_HEADINGS)]
    return keep[:limit]


def offline_steps(chunks):
    """Pull numbered or bullet lines from the top chunks (no LLM)."""
    steps = []
    for c in chunks:
        for line in c["text"].split("\n"):
            m = re.match(r"^\s*(?:\d+\.|-)\s+(.*)", line)
            text = re.sub(r"\*\*", "", m.group(1)).strip() if m else ""
            # Skip list headings such as "Under Print Settings, check:"; their sub-items are the actual steps.
            if len(text) > 15 and not text.endswith(":"):
                steps.append({"text": text, "source": c["id"]})
            if len(steps) >= 6:
                return steps
    return steps


def write_guidance(ticket, enriched, chunks):
    excerpts = "\n\n".join("[%s]\n%s" % (c["id"], c["text"][:1800]) for c in chunks)
    prompt = "TICKET: %s\n%s\nSystem version: %s\nPrior L1 notes: %s\n\nRUNBOOK EXCERPTS:\n%s" % (
        ticket["subject"], ticket["description"], ticket.get("system_version"),
        [h["note"] for h in ticket.get("ticket_history", [])], excerpts)
    vprint("\n=== WRITING GUIDANCE LLM ===")
    vprint("Ticket subject:", ticket["subject"], "| description:", ticket["description"], "| system version:", ticket.get("system_version"))
    vprint("Prior L1 notes:", [h["note"] for h in ticket.get("ticket_history", [])])
    vprint("Runbook excerpts:\n%s" % excerpts)
    answer = ask_json(SYSTEM_PROMPT, prompt, max_tokens=GUIDANCE_MAX_TOKENS)
    if answer and answer.get("steps"):
        answer["source"] = "llm"
        return answer
    steps = offline_steps(chunks)
    return {"steps": steps, "source": "offline",
            "summary_for_store": "We found a runbook for this issue. Please follow the steps below and tell us the result.",
            "confirm_question": "Does the problem still happen after these steps?"}
