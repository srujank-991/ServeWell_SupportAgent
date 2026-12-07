# ServeWell IT Support Agent (POC)

Python agent that triages an IT ticket, enriches it with asset/SLA/history data, finds the right
runbook sections and similar solved tickets, writes grounded step-by-step help, runs safety checks,
and takes a (simulated) action after human approval. Pilot scope: **POS** and **Printers** tickets.

## Setup (once)
Python 3.11. From this folder:
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"     # the package (editable) + anthropic, python-dotenv (pinned) + pytest
```
Create `.env` in this folder (it is git-ignored; never commit it):
```
ANTHROPIC_API_KEY=sk-ant-...
```
Without a key the agent runs in **OFFLINE** mode (rules only, runbook steps copied verbatim).
Without `python-dotenv` the `.env` file is ignored silently, so the agent also runs offline.

### Environment variables
| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none (offline mode) | Claude API key; read from `.env` or the shell (the shell wins) |
| `SERVEWELL_DATA` | `./ProvidedData` | dataset folder (`data/`, `kb/`, `tickets/`, `labels/`) |
| `SERVEWELL_AUDIT_LOG` | `./audit_log.jsonl` | where the audit log is written |
| `SERVEWELL_VERBOSE` | off | `1` prints every stage; `--verbose` sets it for you |

An empty value (e.g. `SERVEWELL_DATA=` in `.env`) counts as unset.

## Run
Every new terminal: `cd` into this folder and `source .venv/bin/activate` first
(`command not found: servewell-demo` means the venv is not active).

```bash
# One ticket
servewell-demo --ticket INC-00004 --auto-approve                    # ticket from ProvidedData/tickets/
servewell-demo --file tickets-test/INC-90001.json --auto-approve    # brand new ticket (same JSON schema)
servewell-demo --ticket INC-00004                                   # live human approval (y/N)
servewell-demo --ticket INC-00004 --auto-approve --verbose          # print every stage: evidence, prompts, excerpts
servewell-demo --ticket INC-00004 --auto-approve --output results/pin_pad.json
ANTHROPIC_API_KEY= servewell-demo --ticket INC-00004 --auto-approve # force offline mode for one run

# Score against the labels (leave-one-out)
servewell-eval --no-llm                   # rules only, no API calls, all 80 POS/Printers tickets
servewell-eval --limit 5                  # with Claude, first 5 tickets only
servewell-eval                            # with Claude, all 80 tickets (150+ API calls)
servewell-eval --all-categories --no-llm  # every category, not just the pilot
servewell-eval --no-llm --output results/baseline.json

# Tests (never call the API)
pytest
pytest tests/test_units.py::test_parse_confidence    # a single test
```
The same commands work as modules: `python -m servewell_agent.cli.run_demo ...` / `python -m servewell_agent.cli.evaluate ...`.
Each LLM-mode ticket costs up to 2 Claude Haiku calls: routing, plus guidance for L1 tickets only.
A hard rule (unknown asset, too-short description) skips Claude entirely.

## Outputs
| File | Written by | Contents |
|---|---|---|
| `results/demo_<ticket>_<timestamp>.json` | `servewell-demo` | input ticket and every stage: enrichment, similar cases, retrieved sections, routing (incl. LLM evidence), guidance, checks, actions, summary |
| `results/eval_<llm\|offline>_<timestamp>.json` | `servewell-eval` | metrics, run settings, all routing errors, one entry per ticket (expected vs got, who decided, confidence, reason, expected vs retrieved docs, guardrail checks) |
| `results/eval_<llm\|offline>_<timestamp>.md` | `servewell-eval` | readable report of the same run: metrics table, per-ticket table, routing errors |
| `audit_log.jsonl` | every run | append-only log of decisions and actions (see below) |

Each run writes new files; nothing is overwritten. `--output <file>` chooses the JSON path (the `.md` goes next to it).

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
pyproject.toml           package metadata, pinned dependencies, the two commands, pytest config
src/servewell_agent/
  config.py              settings (model, token limits, retrieval tuning, paths)
  llm.py                 Anthropic wrapper: JSON replies, retry, offline fallback
  audit.py               audit_log.jsonl writer
  agent.py               CaseAgent: runs the whole pipeline for one ticket
  data/loader.py         tickets, labels, assets, stores, SLA, version matrix
  retrieval/             knowledge_base.py (runbook BM25), case_memory.py (similar solved tickets)
  pipeline/              enrich, triage, guidance, guardrails, actions (one file per step)
  cli/                   run_demo.py (servewell-demo), evaluate.py (servewell-eval)
tests/                   pytest suite: unit tests + offline end-to-end smoke test
tickets-test/            hand-written tickets not in the dataset (e.g. INC-90001)
results/                 saved demo and evaluation runs (generated)
ProvidedData/            synthetic dataset (read-only input)
```
Git ignores `.env`, `.venv/`, `audit_log.jsonl`, caches and `.DS_Store`.

## How it works (one ticket)
`servewell_agent/agent.py` (`CaseAgent`) runs the steps below (step files are in `pipeline/` and `retrieval/`).

| Step | File | LLM? | What happens |
|---|---|---|---|
| 1 Enrich | `enrich.py` | no | Asset, store, SLA, known version bugs; flags unknown asset, store/version mismatch, expired warranty |
| 2 Retrieve | `knowledge_base.py`, `case_memory.py`, `agent.py` | no | Runbooks split by heading, BM25 search, category boost, plus similar solved cases; top 10 sections kept (`CaseAgent.retrieve`) |
| 3 Route | `triage.py`, `agent.py` | yes (1 call) | Rules suggest `l1_guided` / `l2_escalation` / `needs_clarification` (incl. L1 history notes that say "escalated" / "not resolved"); Claude decides, seeing the rule result, runbook text and similar cases |
| 4 Guide | `guidance.py`, `agent.py` | yes (1 call, L1 only) | Steps written only from retrieved sections, each citing its section id; offline fallback copies runbook steps |
| 5 Guardrails | `guardrails.py` | no | Retrieval score, routing confidence, every step cited, unsafe-word block, allowed-actions list |
| 6 Act | `actions.py` | no | Summary built first, then `post_comment` / `escalate_to_l2` (simulated) after human approval; everything logged |

Model: `claude-haiku-5-5` (`config.py`), thinking disabled (short JSON tasks; thinking used up the
token budget), limits 300 tokens for routing and 1536 for guidance. If a reply is unusable (bad JSON,
cut off, API error) it is retried once; every failed attempt is printed and logged.

Retrieval settings in `config.py`: `TOP_K = 10`, `CATEGORY_BOOST = 1.5`, `MIN_RETRIEVAL_SCORE = 3.0`, and
`MAX_CHUNKS_PER_DOC` (max sections one runbook may contribute to the top 10; `0` = no cap, the current default).

## Latest results (2026-12-07)
| Run | Tickets | Routing acc. | L2 precision | L2 recall | Retrieval recall@10 | Top-1 doc hit | Grounding (L1) |
|---|---|---|---|---|---|---|---|
| Offline (`--no-llm`) | 80 | 93.8% | 100% | 87.8% | 52.6% | 81.2% | 100% |
| Claude (`--limit 5`) | 5 | 100% | 100% | 100% | 31.8% | 60.0% | 100% |

Both are on training tickets (see Known limits). The 5-ticket run is the first 5 by id, not a sample.
Full reports: `results/eval_offline_20261207-211457.json`, `results/eval_llm_20261207-211843.md`.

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
- Retrieval ranks sections, not documents: one runbook can fill all 10 slots (e.g. all 10 for INC-00004 come from
  `pos-pin-pad.md`), so recall@10 is 52.6% offline. `MAX_CHUNKS_PER_DOC` exists to cap this but is not tuned yet.
  BM25 only, no embeddings.
- `MIN_RETRIEVAL_SCORE = 3.0` is far below real top scores (about 30-116), so the "no good runbook match" check
  almost never fires.
- The grounding check confirms each step cites a retrieved section, not that the step says what the section says.
- "Skip steps already tried" is only a prompt instruction, not checked: INC-90001 repeated a power cycle the store
  had already done.
- The unsafe-word check is exact substring matching, so a reworded instruction ("reset to factory defaults") passes.
- When the rules decide, confidence is a fixed 0.6, not a real estimate.
- The routing LLM can go against every similar case (INC-90001: 3 of 3 similar cases were L2, it chose L1); this is
  logged (`case_votes`) but not flagged.
- The summary is printed and shown at approval, but `post_comment` sends only the steps; `update_ticket` is allowed but never used.
- The unsafe-word list blocks "factory reset" and "registry edit", which some runbooks list as last resorts, so those tickets go to L2.
- LLM output varies between runs (step count and wording); routing was stable in our spot checks.
- The data has no `chaos_type` field, so results cannot be sliced by trap-ticket type.
- Only POS and Printers have category boosts (`CATEGORY_DOCS` in `config.py`). The training labels only use
  `l1_guided` and `l2_escalation`; the SOP peak-hour priority rule is not implemented.
- `triage.decide_routing` and `guidance.write_guidance` are older versions kept in the code but not used;
  `CaseAgent` uses `decide_routing_with_cases` / `write_guidance_with_cases` in `agent.py`.

