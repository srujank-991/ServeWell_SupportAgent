"""Score the CaseAgent against labeled tickets (leave-one-out).
  servewell-eval                      # pilot categories (POS, Printers)
  servewell-eval --all-categories
  servewell-eval --no-llm             # rules only (no API calls)
  servewell-eval --limit 20           # first 20 tickets (saves API calls)
  servewell-eval --output my_run.json # save results to this file instead of results/eval_<timestamp>.json
Each ticket's own label is excluded from the case memory, so these numbers are not inflated by leakage.
Every run is saved as a new JSON file (metrics, settings, every ticket's result).
"""
import argparse
import datetime
import json
import os
from collections import defaultdict
from pathlib import Path

from servewell_agent.config import CATEGORY_DOCS, MODEL, ROOT
from servewell_agent.data.loader import load_all_tickets, load_labels, load_assets, load_stores, load_sla, load_version_matrix
from servewell_agent.retrieval.knowledge_base import KnowledgeBase
from servewell_agent.agent import CaseAgent
from servewell_agent.retrieval.case_memory import CaseMemory


def evaluate(agent, tickets, labels):
    m = {"n": 0, "correct": 0, "tp": 0, "fp": 0, "fn": 0, "rec_hit": 0, "rec_tot": 0, "top1": 0,
         "l1": 0, "grounded": 0}
    by_chaos = defaultdict(lambda: [0, 0])
    errors, per_ticket = [], []
    for t in tickets:
        label = labels[t["ticket_id"]]
        trace = agent.process(t)
        got, want = trace["routing"]["routing"], label["correct_routing"]
        per_ticket.append({
            "ticket_id": t["ticket_id"], "category": t["category"], "subject": t["subject"],
            "expected": want, "got": got, "correct": got == want,
            "decided_by": trace["routing"]["source"], "confidence": trace["routing"]["confidence"],
            "reason": trace["routing"]["reason"],
            "expected_docs": label["relevant_kb_docs"], "retrieved_docs": trace["retrieved_docs"],
            "checks": [{"name": n, "passed": ok, "message": msg} for n, ok, msg in trace["checks"]],
        })
        m["n"] += 1
        m["correct"] += got == want
        chaos = t.get("chaos_type") or label.get("chaos_type") or "none"
        by_chaos[chaos][0] += got == want
        by_chaos[chaos][1] += 1
        if got != want:
            errors.append((t["ticket_id"], want, got, t["subject"][:50]))
        g2, w2 = got == "l2_escalation", want == "l2_escalation"
        m["tp"] += g2 and w2
        m["fp"] += g2 and not w2
        m["fn"] += (not g2) and w2
        for doc in label["relevant_kb_docs"]:
            m["rec_tot"] += 1
            m["rec_hit"] += doc in trace["retrieved_docs"]
        m["top1"] += bool(trace["retrieved_docs"]) and trace["retrieved_docs"][0] in label["relevant_kb_docs"]
        if got == "l1_guided":
            m["l1"] += 1
            m["grounded"] += all(ok for name, ok, _ in trace["checks"] if name == "grounding")
    return m, by_chaos, errors, per_ticket


def pct(a, b):
    return "%5.1f%%" % (100.0 * a / max(b, 1))


def ratio(a, b):
    return round(a / b, 4) if b else None


def save_results(path, args, mode, m, by_chaos, errors, per_ticket):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "run_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "model": MODEL if mode == "LLM" else None,
        "settings": {"folder": args.folder, "labels": args.labels, "all_categories": args.all_categories,
                     "limit": args.limit},
        "metrics": {
            "tickets": m["n"],
            "routing_accuracy": ratio(m["correct"], m["n"]),
            "l2_precision": ratio(m["tp"], m["tp"] + m["fp"]),
            "l2_recall": ratio(m["tp"], m["tp"] + m["fn"]),
            "retrieval_recall_at_10": ratio(m["rec_hit"], m["rec_tot"]),
            "retrieval_top1_doc_hit": ratio(m["top1"], m["n"]),
            "grounding_pass_l1": ratio(m["grounded"], m["l1"]),
        },
        "counts": m,
        "by_chaos_type": {k: {"correct": v[0], "total": v[1]} for k, v in sorted(by_chaos.items())},
        "routing_errors": [{"ticket_id": i, "expected": w, "got": g, "subject": s} for i, w, g, s in errors],
        "tickets": per_ticket,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    write_markdown(report, path.with_suffix(".md"))
    return path


def _p(x):
    return "n/a" if x is None else "%.1f%%" % (100 * x)


def write_markdown(report, path):
    """Human-readable version of a saved eval report (same data as the JSON)."""
    m, s = report["metrics"], report["settings"]
    ticks = report["tickets"]
    hit = sum(len([d for d in t["expected_docs"] if d in t["retrieved_docs"]]) for t in ticks)
    total = sum(len(t["expected_docs"]) for t in ticks)
    lines = [
        "# Evaluation results — %s" % report["run_at"], "",
        "- Mode: **%s**%s" % (report["mode"], " (`%s`)" % report["model"] if report["model"] else ""),
        "- Tickets: %d (folder `%s`, %s, limit %s)" % (
            m["tickets"], s["folder"], "all categories" if s["all_categories"] else "POS + Printers",
            s["limit"] or "none"),
        "",
        "| Metric | Result |", "|---|---|",
        "| Routing accuracy | **%s** (%d/%d) |" % (_p(m["routing_accuracy"]), report["counts"]["correct"], m["tickets"]),
        "| L2 precision / recall | %s / %s |" % (_p(m["l2_precision"]), _p(m["l2_recall"])),
        "| Retrieval recall@10 | %s (%d of %d expected docs) |" % (_p(m["retrieval_recall_at_10"]), hit, total),
        "| Retrieval top-1 doc hit | %s |" % _p(m["retrieval_top1_doc_hit"]),
        "| Grounding pass (L1 tickets) | %s |" % _p(m["grounding_pass_l1"]),
        "",
        "## Per ticket", "",
        "| Ticket | Subject | Expected | Got | Decided by | Confidence | Expected docs found |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in ticks:
        found = len([d for d in t["expected_docs"] if d in t["retrieved_docs"]])
        lines.append("| %s | %s | %s | %s %s | %s | %.2f | %d of %d |" % (
            t["ticket_id"], t["subject"][:50].replace("|", "/"), t["expected"], t["got"],
            "✓" if t["correct"] else "✗", t["decided_by"], t["confidence"], found, len(t["expected_docs"])))
    lines += ["", "## Routing errors", ""]
    if report["routing_errors"]:
        lines += ["| Ticket | Expected | Got | Subject |", "|---|---|---|---|"]
        lines += ["| %s | %s | %s | %s |" % (e["ticket_id"], e["expected"], e["got"], e["subject"].replace("|", "/"))
                  for e in report["routing_errors"]]
    else:
        lines.append("None.")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--folder", default="train")
    p.add_argument("--labels", default="train_labels.json")
    p.add_argument("--all-categories", action="store_true")
    p.add_argument("--no-llm", action="store_true", help="ignore ANTHROPIC_API_KEY (rules only)")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--output", help="JSON file to save results to (default: results/eval_<mode>_<timestamp>.json)")
    args = p.parse_args()

    if args.no_llm:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    labels = load_labels(args.labels)
    tickets = [t for t in load_all_tickets(args.folder) if t["ticket_id"] in labels]
    if not args.all_categories:
        tickets = [t for t in tickets if t["category"] in CATEGORY_DOCS]
    if args.limit:
        tickets = tickets[:args.limit]
    mode = "LLM" if os.environ.get("ANTHROPIC_API_KEY") else "OFFLINE"
    print("Mode:", mode, "| tickets:", len(tickets))

    kb, assets, stores, sla, vm = KnowledgeBase(), load_assets(), load_stores(), load_sla(), load_version_matrix()
    agent = CaseAgent(kb, assets, stores, sla, vm, auto_approve=True, memory=CaseMemory(args.folder, args.labels))
    print("running case agent ...")
    m, by_chaos, errors, per_ticket = evaluate(agent, tickets, labels)

    print()
    rows = [("Routing accuracy", lambda m: pct(m["correct"], m["n"])),
            ("L2 precision", lambda m: pct(m["tp"], m["tp"] + m["fp"])),
            ("L2 recall", lambda m: pct(m["tp"], m["tp"] + m["fn"])),
            ("Retrieval recall@10", lambda m: pct(m["rec_hit"], m["rec_tot"])),
            ("Retrieval top-1 doc hit", lambda m: pct(m["top1"], m["n"])),
            ("Grounding pass (L1)", lambda m: pct(m["grounded"], m["l1"]))]
    for label, fn in rows:
        print("%-28s%s" % (label, fn(m)))

    print("\nRouting accuracy by chaos_type:")
    for k in sorted(by_chaos):
        print("  %-18s%d/%d" % (k, by_chaos[k][0], by_chaos[k][1]))

    print("\nFirst 8 routing errors (id, expected, got, subject):")
    for e in errors[:8]:
        print("  ", e)

    out = args.output or ROOT / "results" / ("eval_%s_%s.json" % (
        mode.lower(), datetime.datetime.now().strftime("%Y%m%d-%H%M%S")))
    saved = save_results(out, args, mode, m, by_chaos, errors, per_ticket)
    print("\nResults saved to:", saved, "(+ readable report:", saved.with_suffix(".md").name + ")")


if __name__ == "__main__":
    main()
