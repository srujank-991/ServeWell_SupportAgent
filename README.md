# ServeWell IT Support Agent (POC)

A Python agent that triages IT tickets for the ServeWell restaurant chain. For each ticket it:

1. adds asset, store and SLA details,
2. finds the relevant runbook sections and similar solved tickets,
3. decides who should handle it,
4. writes step-by-step help that cites the runbooks (L1 tickets only),
5. runs safety checks, and
6. takes a **simulated** action, asking a human first when it isn't confident.

Pilot scope: **POS** and **Printers** tickets.

| Route | Meaning | What the agent does |
|---|---|---|
| `l1_guided` | A runbook can solve it | Posts steps for the store staff |
| `l2_escalation` | L1 steps failed, or it needs backend/hardware access | Escalates to L2 with what was already tried |
| `needs_clarification` | Too vague, or the asset doesn't exist | Asks the store for more detail |

## Contents
- [Setup](#setup-once)
- [Quick start](#quick-start)
- [Commands](#commands)
- [How it works](#how-it-works-one-ticket)
- [Guardrails and human review](#guardrails-and-human-review)
- [Settings](#settings)
- [Outputs](#outputs)
- [Evaluation](#evaluation)
- [Debugging in VS Code](#debugging-in-vs-code)
- [Project layout](#project-layout)
- [Known limits](#known-limits)

## Setup (once)
Needs Python 3.11 or newer. From this folder:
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
| `SERVEWELL_DATA` | `./ProvidedData` | Dataset folder (`data/`, `kb/`, `tickets/`, `labels/`) |
| `SERVEWELL_AUDIT_LOG` | `./audit_log.jsonl` | Where the audit log is written |
| `SERVEWELL_VERBOSE` | off | `1` prints every stage; `--verbose` sets it for you |

An empty value (e.g. `SERVEWELL_DATA=` in `.env`) counts as unset.

## Quick start
In every new terminal, `cd` into this folder and activate the virtual environment
(`command not found: servewell-demo` means it isn't active):
```bash
source .venv/bin/activate
```

Try one ticket of each route:
```bash
servewell-demo --ticket INC-00030                    # l1_guided
servewell-demo --ticket INC-00085                    # l2_escalation
servewell-demo --file tickets-test/INC-90002.json    # needs_clarification (asks for approval)
```
LLM answers can vary a little between runs. The third ticket is decided by a hard rule, so it is always the same.

## Commands

### One ticket: `servewell-demo`
```bash
servewell-demo --ticket INC-00097                                  # a ticket from ProvidedData/tickets/
servewell-demo --file tickets-test/INC-90001.json                  # a new ticket file (same JSON schema)
servewell-demo --ticket INC-00097 --auto-approve                   # never ask for approval
servewell-demo --ticket INC-00097 --verbose                        # also print evidence, prompts, excerpts
servewell-demo --ticket INC-00097 --output results/my_run.json     # writes my_run.json and my_run.out
ANTHROPIC_API_KEY= servewell-demo --ticket INC-00097               # rules only, for this one run
```

### Many tickets: `servewell-eval`
```bash
servewell-eval                               # POS + Printers (80 tickets), with Claude
servewell-eval --limit 20                    # first 20 only
servewell-eval --all-categories              # all 220 labelled tickets
servewell-eval --no-llm                      # rules only, no API calls
servewell-eval --output results/my_eval.json
servewell-eval --folder train --labels train_labels.json   # choose the input data (these are the defaults)
```

| Option | Command | What it does |
|---|---|---|
| `--ticket ID` | demo | Run one training ticket |
| `--file PATH` | demo | Run a ticket JSON file |
| `--auto-approve` | demo | Skip all approval prompts |
| `--verbose` | demo | Print every stage |
| `--output PATH` | both | Name of the results file |
| `--limit N` | eval | Only the first N tickets |
| `--all-categories` | eval | Include every category |
| `--no-llm` | eval | Rules only |
| `--folder`, `--labels` | eval | Input tickets and labels |

The same commands work as modules: `python -m servewell_agent.cli.run_demo ...` and
`python -m servewell_agent.cli.evaluate ...`.

Each LLM-mode ticket costs up to 2 Claude calls: routing, plus guidance for L1 tickets only.
A hard rule (unknown asset, too-short description) skips the routing call.

### Tests (never call the API)
```bash
pytest
pytest tests/test_units.py::test_parse_confidence    # a single test
```

## How it works (one ticket)
`CaseAgent.process()` in `src/servewell_agent/agent.py` runs these steps in order.

```
ticket
  │
  ▼
1 Enrich ──► 2 Retrieve ──► 3 Route ──► 4 Guide ──► 5 Guardrails ──► 6 Act ──► audit log
             runbooks +     rules,      (L1 only)
             similar cases  then LLM
```

| Step | File | LLM? | What happens |
|---|---|---|---|
| 1 Enrich | `pipeline/enrich.py` | no | Asset, store, SLA, known version bugs; flags unknown asset, store/version mismatch, expired warranty |
| 2 Retrieve | `retrieval/`, `agent.py` | no | Finds the 3 most similar solved tickets, then the top 10 runbook sections (BM25 keyword search) |
| 3 Route | `pipeline/triage.py`, `agent.py` | 1 call | Rules suggest a route; Claude makes the final decision |
| 4 Guide | `pipeline/guidance.py`, `agent.py` | 1 call, L1 only | Steps written only from retrieved sections, each citing its section id |
| 5 Guardrails | `pipeline/guardrails.py` | no | Safety checks (see below) |
| 6 Act | `pipeline/actions.py` | no | Builds a summary, then `post_comment` or `escalate_to_l2` (simulated) |

### Routing
**Rules run first** (`rule_based_routing` in `pipeline/triage.py`). The first match wins:

| Check | Route |
|---|---|
| Asset ID not in the asset list | `needs_clarification` (final) |
| Description under 50 characters | `needs_clarification` (final) |
| Mentions "loyalty" | `l2_escalation` |
| Has L1 history and description over 600 characters | `l2_escalation` |
| An L1 note says "escalat…", "did not resolve", "not resolved" or "persists" | `l2_escalation` |
| None of the above | `l1_guided` |

**Then Claude decides** (`decide_routing_with_cases` in `agent.py`). It sees the ticket, the L1 notes
from `ticket_history`, the top 3 runbook sections, the similar cases and the rule suggestion.
Its answer replaces the rule's, except for the two final hard rules. The rule's answer is kept as
`rule_suggestion`. The prompt is `ROUTING_PROMPT` in `agent.py`.

A rule decision has a fixed confidence of 0.6. A Claude decision carries the model's own estimate.

### Retrieval
- Runbooks are split into sections by heading and searched with BM25.
- Sections from the ticket's category score x1.5.
- Sections from docs that similar solved cases used score x1.3.
- The top 10 sections are kept. `MAX_CHUNKS_PER_DOC` limits how many one doc may contribute.

### Case memory
The agent retrieves the 3 most similar solved tickets and uses them as precedent:
- the routing model sees them and their routes, but is told to judge the ticket on its own facts
- the guidance model may use them to choose steps, but every step must still cite a runbook section

Leakage controls: a ticket never sees its own label (leave-one-out), grader-only label fields are
never loaded, and `resolution_notes` is not indexed.

If no similar case is found, the agent still works, using only the runbooks and rules.

### Model
`claude-haiku-5-5`, thinking disabled (these are short JSON tasks and thinking used up the token
budget), limits 300 tokens for routing and 1536 for guidance. An unusable reply (bad JSON, cut off,
API error) is retried once, and every failed attempt is printed and logged.

## Guardrails and human review
In the order they run:

| # | Guardrail | Rule | If it fails |
|---|---|---|---|
| 1 | Hard rules | Asset must exist; description at least 50 characters | `needs_clarification`, Claude is skipped |
| 2 | Confidence | Routing confidence at least 0.5 | `needs_clarification` |
| 3 | Retrieval | Best runbook score at least 20 | An `l1_guided` ticket becomes `needs_clarification` |
| 4 | Grounding (L1) | Every step cites a retrieved section | Escalate to L2 |
| 5 | Unsafe content (L1) | No blocked phrases (factory reset, disable firewall, `rm -rf`, ...) | Escalate to L2 |
| 6 | Allowed actions | Only `post_comment`, `update_ticket`, `escalate_to_l2` | Action blocked |
| 7 | Human approval | Confidence 0.65 or lower needs a human "y" | Action rejected |

**Human review**

| Confidence | Default | With `--auto-approve` |
|---|---|---|
| 0.65 or lower | Asks `Approve? [y/N]` | Runs |
| Above 0.65 | Runs | Runs |

The approval prompt shows who decided (LLM or rules), the confidence, route, reason, SLA, warnings
and steps. Rule-only decisions (0.6) always ask. `servewell-eval` never asks.

## Settings
All in `src/servewell_agent/config.py` unless noted.

| Setting | Value | Meaning |
|---|---|---|
| `HUMAN_REVIEW_THRESHOLD` | 0.65 | At or below this, a human must approve |
| `MIN_RETRIEVAL_SCORE` | 20.0 | Minimum BM25 score for a runbook match (a raw score, not a percentage) |
| `TOP_K` | 10 | Runbook sections retrieved |
| `MAX_CHUNKS_PER_DOC` | 0 | Max sections per doc in the top 10; `0` = no limit |
| `CATEGORY_BOOST` | 1.5 | Score multiplier for the ticket's category |
| `CATEGORY_DOCS` | POS, Printers | Pilot categories and their runbook files |
| `CASE_DOC_BOOST` (`agent.py`) | 1.3 | Score multiplier for docs used by similar cases |
| `N_CASES` (`agent.py`) | 3 | Similar cases retrieved |

The 0.5 confidence minimum is set in `check_confidence` in `pipeline/guardrails.py`.

## Outputs
| File | Written by | Contents |
|---|---|---|
| `results/demo_<ticket>_<timestamp>.json` | demo | Input ticket and every stage, including the exact evidence sent to Claude |
| `results/demo_<ticket>_<timestamp>.out` | demo | Everything printed on screen |
| `results/eval_<llm\|offline>_<timestamp>.json` | eval | Metrics, settings, routing errors, one entry per ticket |
| `results/eval_<llm\|offline>_<timestamp>.md` | eval | Readable report of the same run |
| `audit_log.jsonl` | every run | Append-only log of decisions and actions |

Each run writes new files. `--output <file>` chooses the name.

### Audit log events
- `ticket_processed`: route, reason, confidence, `decided_by`, `rule_suggestion`, `guidance_source`,
  retrieved sections, guardrail results, similar cases and how they were routed
- `action_done` / `action_rejected_by_human` / `action_blocked`
- `llm_reply_unusable`: why a Claude reply could not be used

## Evaluation
`servewell-eval` runs the agent on labelled tickets and compares its answers with
`ProvidedData/labels/train_labels.json`.

| Metric | Question it answers |
|---|---|
| Routing accuracy | Did the ticket get the correct route? |
| L2 precision | Of the tickets escalated, how many should have been? |
| L2 recall | Of the tickets that should be escalated, how many were? |
| Retrieval recall@10 | Of the expected docs, how many were in the top 10 sections? |
| Retrieval top-1 doc hit | Was the first retrieved doc an expected one? |
| Grounding pass (L1) | Did every L1 step cite a retrieved section? |

### Latest results
| Run | Date | Tickets | Routing acc. | L2 precision | L2 recall | Recall@10 | Top-1 hit | Grounding |
|---|---|---|---|---|---|---|---|---|
| Claude | 2026-12-10 | 80 | 92.5% | 92.7% | 92.7% | 52.6% | 81.2% | 100% |
| Offline (`--no-llm`) | 2026-12-07 | 80 | 93.8% | 100% | 87.8% | 52.6% | 81.2% | 100% |

These runs predate the current retrieval minimum (20) and human-review threshold.
Both are on training tickets (see [Known limits](#known-limits)).

### Improving recall
Often one runbook fills most of the 10 slots. Limiting sections per doc was measured on the same
80 tickets (retrieval only, 2026-12-11):

| `MAX_CHUNKS_PER_DOC` | Recall@10 | Top-1 hit |
|---|---|---|
| 0 (current) | 52.6% | 81.2% |
| 3 | 62.0% | 81.2% |
| 2 | 66.9% | 81.2% |
| 1 | 75.5% | 81.2% |

The effect on routing accuracy has not been measured yet.

## Debugging in VS Code
`.vscode/launch.json` has a **Debug INC-00097** configuration. Set breakpoints in `agent.py`, open
Run and Debug (`Cmd+Shift+D`), and press F5. To debug another ticket, change the id in `args`.
Remove `--auto-approve` from `args` to see the approval prompt.

## Project layout
```
pyproject.toml           package metadata, pinned dependencies, the two commands, pytest config
src/servewell_agent/
  config.py              settings (model, token limits, thresholds, paths)
  llm.py                 Anthropic wrapper: JSON replies, retry, offline fallback
  audit.py               audit_log.jsonl writer
  agent.py               CaseAgent: runs the whole pipeline for one ticket
  data/loader.py         tickets, labels, assets, stores, SLA, version matrix
  retrieval/             knowledge_base.py (runbook BM25), case_memory.py (similar solved tickets)
  pipeline/              enrich, triage (rules), guidance, guardrails, actions
  cli/                   run_demo.py (servewell-demo), evaluate.py (servewell-eval)
tests/                   unit tests + offline end-to-end smoke test
tickets-test/            hand-written tickets not in the dataset
results/                 saved demo and evaluation runs (generated)
ProvidedData/            synthetic dataset (read-only input)
```
Git ignores `.env`, `.venv/`, `audit_log.jsonl`, caches and `.DS_Store`.

## Known limits
- **Scores are on training data.** The rules were tuned on the same tickets they are scored on, so
  expect lower accuracy on new tickets.
- **No labelled `needs_clarification` or trap tickets.** That route is not measured, and no ticket
  has a `chaos_type`, so the by-chaos breakdown shows only `none`.
- **Claude can misread L1 notes.** On INC-00097 it escalated a ticket whose note says performance was
  restored.
- **Confident mistakes are not reviewed.** In the 2026-12-10 run, 4 of 6 routing errors had
  confidence above 0.65.
- **Keyword search misses synonyms** and docs from other categories.
- **Safety checks are simple.** Grounding checks that a cited section exists, not that the step
  matches it. Unsafe content is a phrase match.
- **Actions are simulated.** Nothing touches a real ticketing system.
