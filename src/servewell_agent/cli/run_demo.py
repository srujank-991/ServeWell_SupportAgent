"""Run the case-memory agent on one ticket and print every stage.
  servewell-demo --ticket INC-00162 --auto-approve
  servewell-demo --file my_new_ticket.json --auto-approve
  servewell-demo --ticket INC-00162 --auto-approve --verbose   # also print prompts/evidence per stage
  servewell-demo --ticket INC-00162 --auto-approve --output my_run.json
Every run is saved as a new JSON file (default: results/demo_<ticket>_<timestamp>.json),
plus a .out file with the same name holding everything printed to the console.
"""
import argparse
import datetime
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

# Must be set before config is imported (config reads it once at import time).
if "--verbose" in sys.argv:
    os.environ["SERVEWELL_VERBOSE"] = "1"

from servewell_agent.config import MODEL, ROOT
from servewell_agent.data.loader import load_ticket, load_ticket_file, load_assets, load_stores, load_sla, load_version_matrix
from servewell_agent.retrieval.knowledge_base import KnowledgeBase
from servewell_agent.agent import CaseAgent
from servewell_agent.llm import llm_available


class Tee:
    """Write everything printed to several streams (the console and the .out file)."""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for s in self.streams:
            s.write(text)
        return len(text)

    def flush(self):
        for s in self.streams:
            s.flush()


def save_result(path, ticket, trace, llm_mode, auto_approve):
    """Write the input ticket and every stage of the run to a JSON file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stages = dict(trace)
    stages["checks"] = [{"name": n, "passed": ok, "message": msg} for n, ok, msg in trace["checks"]]
    report = {
        "run_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "mode": "LLM" if llm_mode else "OFFLINE",
        "model": MODEL if llm_mode else None,
        "auto_approve": auto_approve,
        "ticket": ticket,
        "result": stages,       # enriched, similar_cases, retrieved, routing (incl. LLM evidence), guidance, actions, summary
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False, default=str)
    return path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ticket", help="ticket id, e.g. INC-00162")
    p.add_argument("--file", help="path to a ticket json file (new data)")
    p.add_argument("--auto-approve", action="store_true", help="skip the human approval prompt")
    p.add_argument("--verbose", action="store_true", help="print every stage: prompts, evidence, excerpts")
    p.add_argument("--output", help="JSON file to save the run to (default: results/demo_<ticket>_<timestamp>.json)")
    args = p.parse_args()
    if not (args.ticket or args.file):
        p.error("give --ticket or --file")

    ticket = load_ticket_file(args.file) if args.file else load_ticket(args.ticket)
    out = Path(args.output or ROOT / "results" / ("demo_%s_%s.json" % (
        ticket["ticket_id"], datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))))
    log_path = out.with_suffix(".out")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as log_file, redirect_stdout(Tee(sys.stdout, log_file)):
        run(args, ticket, out)
        print("Console output saved to:", log_path)


def run(args, ticket, out):
    """Process one ticket, print every stage and save the JSON result."""
    print("Mode:", "LLM (Claude)" if llm_available() else "OFFLINE (rules only, no API key)")
    print("\n=== INPUT TICKET (full JSON) ===")
    print(json.dumps(ticket, indent=2, ensure_ascii=False))

    agent = CaseAgent(KnowledgeBase(), load_assets(), load_stores(), load_sla(), load_version_matrix(), args.auto_approve)
    trace = agent.process(ticket)

    print("\n=== SIMILAR SOLVED CASES (own label excluded) ===")
    for c in trace["similar_cases"]:
        print("  %s  score %-6s routed %-18s %s" % (c["id"], c["score"], c["routing"], c["subject"][:50]))
    print("  docs used by these cases (boosted in retrieval):", trace["boosted_docs"])

    print("\n=== ENRICHMENT ===")
    e = trace["enriched"]
    print("Asset found:", e["asset_found"], "| Store:", (e["store"] or {}).get("store_name"), "| Warnings:", e["warnings"])
    print("\n=== RETRIEVED RUNBOOK SECTIONS ===")
    for r in trace["retrieved"]:
        print("  %-55s score %s" % (r["id"], r["score"]))
    print("\n=== ROUTING ===")
    routing = {k: v for k, v in trace["routing"].items() if k != "evidence"}
    print(routing)
    print("\n=== GUARDRAIL CHECKS ===")
    for name, ok, msg in trace["checks"]:
        print("  [%s] %s: %s" % ("PASS" if ok else "FAIL", name, msg))
    print("\n=== ACTIONS ===")
    print(trace["action_results"])
    print("\n=== SUMMARY ===")
    print(trace["summary"])

    print("\nResults saved to:", save_result(out, ticket, trace, llm_available(), args.auto_approve))


if __name__ == "__main__":
    main()
