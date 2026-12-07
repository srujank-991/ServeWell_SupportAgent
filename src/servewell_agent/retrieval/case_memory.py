"""Case memory: past solved tickets (ticket + label) that the agent can retrieve as precedent.

Only the fields that describe HOW a case was solved are kept (routing, escalation reason,
resolution summary, relevant docs). Grader fields (evaluator_notes, chaos_correct_behavior,
expected_agent_action) are never loaded, so they cannot leak into prompts.

The ticket being processed is always excluded (leave-one-out), so a training ticket never
sees its own label. An unseen ticket is simply not in the memory, so nothing is excluded.
"""
import math

from servewell_agent.retrieval.knowledge_base import tokenize
from servewell_agent.data.loader import load_all_tickets, load_labels

CASE_CATEGORY_BOOST = 1.2   # small preference for cases from the same category


def _case_text(ticket):
    return " ".join([ticket.get("subject", ""), ticket.get("subcategory") or "", ticket.get("description", "")])


class CaseMemory:
    def __init__(self, folder="train", labels_file="train_labels.json"):
        labels = load_labels(labels_file)
        self.cases = []
        for t in load_all_tickets(folder):
            lab = labels.get(t["ticket_id"])
            if not lab:
                continue
            # NOTE: t["resolution_notes"] is deliberately not indexed or stored.
            self.cases.append({
                "ticket_id": t["ticket_id"],
                "category": t["category"],
                "subcategory": t.get("subcategory"),
                "subject": t["subject"],
                "description": t["description"],
                "history_count": len(t.get("ticket_history", [])),
                "routing": lab["correct_routing"],
                "should_escalate": lab.get("should_escalate"),
                "escalation_reason": lab.get("escalation_reason"),
                "resolution_summary": lab.get("correct_resolution_summary"),
                "docs": lab.get("relevant_kb_docs", []),
                "tokens": tokenize(_case_text(t)),
            })
        self.N = len(self.cases)
        self.avg_len = sum(len(c["tokens"]) for c in self.cases) / max(self.N, 1)
        self.df = {}
        for c in self.cases:
            for w in set(c["tokens"]):
                self.df[w] = self.df.get(w, 0) + 1

    def _bm25(self, query_tokens, case, k1=1.5, b=0.75):
        score, length = 0.0, len(case["tokens"])
        for w in set(query_tokens):
            tf = case["tokens"].count(w)
            if tf == 0:
                continue
            idf = math.log(1 + (self.N - self.df[w] + 0.5) / (self.df[w] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self.avg_len))
        return score

    def search(self, ticket, top_k=3):
        """Most similar solved cases for this ticket, never including the ticket itself."""
        q = tokenize(_case_text(ticket))
        scored = []
        for c in self.cases:
            if c["ticket_id"] == ticket.get("ticket_id"):
                continue
            s = self._bm25(q, c)
            if c["category"] == ticket.get("category"):
                s *= CASE_CATEGORY_BOOST
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [dict({k: v for k, v in c.items() if k != "tokens"}, score=round(s, 2)) for s, c in scored[:top_k]]


def format_cases(cases, desc_chars=300):
    """Prompt text for a list of similar cases."""
    if not cases:
        return "none"
    blocks = []
    for i, c in enumerate(cases, 1):
        blocks.append(
            "CASE %d (%s / %s, similarity %.1f)\n  Problem: %s - %s\n  L1 notes before escalation: %d\n"
            "  Routed to: %s%s\n  What fixed it / why it moved on: %s\n  Runbooks used: %s" % (
                i, c["category"], c["subcategory"], c["score"], c["subject"], c["description"][:desc_chars],
                c["history_count"], c["routing"],
                (" (reason: %s)" % c["escalation_reason"]) if c.get("escalation_reason") else "",
                c["resolution_summary"], ", ".join(c["docs"]) or "none"))
    return "\n\n".join(blocks)
