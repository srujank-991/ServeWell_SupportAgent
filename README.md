# ServeWell IT Support Agent (POC)

Python agent that triages an IT ticket, enriches it with asset/SLA/history data, finds the right
runbook sections and similar solved tickets, writes grounded step-by-step help, runs safety checks,
and takes a (simulated) action after human approval. Pilot scope: **POS** and **Printers** tickets.

## Setup
Python 3.11. From this folder:
```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"     # the package (editable) + anthropic, python-dotenv (pinned) + pytest
```
Create `.env` in this folder (never commit it):
```
ANTHROPIC_API_KEY=sk-ant-...
```
Without a key the agent runs in **OFFLINE** mode (rules only, runbook steps copied verbatim).
Without `python-dotenv` the `.env` file is ignored silently, so the agent also runs offline.

Data: by default the agent reads `./ProvidedData` (the folder with `data/`, `kb/`, `tickets/`, `labels/`).
To use another location: `export SERVEWELL_DATA=/path/to/ProvidedData`.

## Run
```bash
servewell-demo --ticket INC-00004 --auto-approve             # clean report
servewell-demo --file my_ticket.json --auto-approve          # brand new ticket (same JSON schema)
servewell-demo --ticket INC-00004                            # live human approval (y/N)
servewell-demo --ticket INC-00004 --auto-approve --verbose   # print every stage: evidence, prompts, excerpts

servewell-eval --limit 2        # score against labels on the first N POS/Printers tickets
servewell-eval --no-llm         # rules only, no API calls
servewell-eval --no-llm --output results/my_run.json   # choose where the results file goes

pytest                          # unit tests + offline end-to-end smoke test (no API calls)
```
Every `servewell-demo` run saves a new JSON file, `results/demo_<ticket>_<timestamp>.json`, with the input ticket
and every stage (enrichment, similar cases, retrieved sections, routing incl. LLM evidence, guidance, checks,
actions, summary). `--output <file>` chooses the path.

Every `servewell-eval` run also saves a new JSON file, `results/eval_<llm|offline>_<timestamp>.json`, with the
metrics, run settings, all routing errors and one entry per ticket (expected vs got, who decided, confidence,
reason, expected vs retrieved docs, guardrail checks), plus a readable Markdown report with the same name (`.md`).

`servewell-demo` / `servewell-eval` are installed by `pip install -e .`; without installing, use
`PYTHONPATH=src python -m servewell_agent.cli.run_demo ...` / `...cli.evaluate ...`.
Each LLM-mode ticket costs about 2 Claude Haiku calls; a full evaluation (80 tickets) makes 150+ calls.

## Case memory
Besides runbooks, the agent retrieves the 3 most similar solved tickets (BM25 over labelled tickets)
and uses them as precedent:
- runbook docs those cases used are boosted x1.3 in retrieval
- the routing LLM sees the cases and their routes, but is told to judge the ticket on its own facts
- the guidance LLM may use them to choose steps, but every step must still cite a runbook section

Leakage controls: a ticket never sees its own label (leave-one-out), grader-only label fields are
never loaded, and `resolution_notes` is not indexed.

## Project layout
```
src/servewell_agent/
  config.py              settings (model, token limits, retrieval tuning, paths)
  llm.py                 Anthropic wrapper: JSON replies, retry, offline fallback
  audit.py               audit_log.jsonl writer
  agent.py               CaseAgent: runs the whole pipeline for one ticket
  data/loader.py         tickets, labels, assets, stores, SLA, version matrix
  retrieval/             knowledge_base.py (runbook BM25), case_memory.py (similar solved tickets)
  pipeline/              enrich, triage, guidance, guardrails, actions (one file per step)
  cli/                   run_demo.py (servewell-demo), evaluate.py (servewell-eval)
tests/                   pytest suite
ProvidedData/            synthetic dataset (read-only input)
```

## How it works (one ticket)
`servewell_agent/agent.py` (`CaseAgent`) runs the steps below (step files are in `pipeline/` and `retrieval/`).

| Step | File | LLM? | What happens |
|---|---|---|---|
| 1 Enrich | `enrich.py` | no | Asset, store, SLA, known version bugs; flags unknown asset, store/version mismatch, expired warranty |
| 2 Retrieve | `knowledge_base.py`, `case_memory.py` | no | Runbooks split by heading, BM25 search, category boost, plus similar solved cases |
| 3 Route | `triage.py`, `agent.py` | yes (1 call) | Rules suggest `l1_guided` / `l2_escalation` / `needs_clarification` (incl. L1 history notes that say "escalated" / "not resolved"); Claude decides, seeing the rule result, runbook text and similar cases |
| 4 Guide | `guidance.py`, `agent.py` | yes (1 call, L1 only) | Steps written only from retrieved sections, each citing its section id; offline fallback copies runbook steps |
| 5 Guardrails | `guardrails.py` | no | Retrieval score, routing confidence, every step cited, unsafe-word block, allowed-actions list |
| 6 Act | `actions.py` | no | Summary built first, then `post_comment` / `escalate_to_l2` (simulated) after human approval; everything logged |

Model: `claude-haiku-5-5` (`config.py`), thinking disabled (short JSON tasks; thinking used up the
token budget), limits 300 tokens for routing and 1536 for guidance. If a reply is unusable (bad JSON,
cut off, API error) it is retried once; every failed attempt is printed and logged.

## Guardrails / human-in-the-loop
- No good runbook match -> ask for clarification instead of guessing
- Unknown asset or too-short description -> ask for clarification (a hard rule; the LLM cannot overrule it)
- Routing confidence below 0.5 -> ask for clarification
- Step citing a section that was not retrieved -> blocked, sent to L2
- Unsafe instruction (factory reset, registry edit, rm -rf, ...) -> blocked, sent to L2
- Only 3 allowed actions; each needs a human "y". The approval prompt shows who decided
  (LLM or rules), the confidence, route, reason, SLA, warnings and steps. `--auto-approve` is for demos/evaluation.

## Audit log (`audit_log.jsonl`)
- `ticket_processed`: route, reason, confidence, `decided_by` (llm / rules), `rule_suggestion`,
  `guidance_source` (llm / offline), retrieved sections, guardrail results, similar cases and their route split
- `action_done` / `action_rejected_by_human` / `action_blocked`
- `llm_reply_unusable`: why an LLM reply could not be used

Useful review query: tickets where `decided_by` is `llm` and `routing` differs from `rule_suggestion`.

## Known limits (be honest about these in the demo)
- Routing rules were tuned on the training labels; there is no held-out test set, so train scores are optimistic.
- Retrieval ranks sections, not documents: one runbook can fill all 10 slots (recall@10 was 33% on a
  2-ticket sample). BM25 only, no embeddings.
- The grounding check confirms each step cites a retrieved section, not that the step says what the section says.
- The summary is printed and shown at approval, but `post_comment` sends only the steps; `update_ticket` is allowed but never used.
- The unsafe-word list blocks "factory reset" and "registry edit", which some runbooks list as last resorts, so those tickets go to L2.
- LLM output varies between runs (step count and wording); routing was stable in our spot checks.
- The data has no `chaos_type` field, so results cannot be sliced by trap-ticket type.
- Only POS and Printers have category boosts (`CATEGORY_DOCS` in `config.py`). The training labels only use
  `l1_guided` and `l2_escalation`; the SOP peak-hour priority rule is not implemented.

