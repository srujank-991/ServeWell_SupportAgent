# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

POC IT-support agent for ServeWell (fictional QSR chain, synthetic dataset in `ProvidedData/`). For one ticket it enriches, retrieves runbook sections and similar solved cases, routes, writes grounded steps, runs guardrails, and takes a simulated action after human approval. Pilot scope is **POS** and **Printers** tickets only. Python 3.11 package `servewell_agent` in a `src/` layout (`pyproject.toml`), pytest suite in `tests/`, no linter config.

## Commands

```bash
source .venv/bin/activate                # venv lives in the project folder
pip install -e ".[dev]"                  # editable install + pinned deps + pytest

pytest                                   # all tests, no API calls (conftest strips ANTHROPIC_API_KEY)
pytest tests/test_units.py::test_parse_confidence    # single test

# One ticket
servewell-demo --ticket INC-00004 --auto-approve
servewell-demo --file tickets-test/INC-90001.json --auto-approve   # unseen ticket, same JSON schema
servewell-demo --ticket INC-00004 --auto-approve --verbose         # print prompts/evidence per stage
servewell-demo --ticket INC-00004                                  # interactive y/N approval

# Evaluation against train labels (leave-one-out)
servewell-eval --no-llm       # rules only, no API calls — use this for quick regression checks
servewell-eval --limit 2      # LLM mode on first N POS/Printers tickets
servewell-eval --all-categories
```

LLM mode costs ~2 Claude calls per ticket; a full eval (~80 tickets) makes 150+ calls, so prefer `--no-llm` or `--limit`.

## Environment / config

- `servewell_agent/config.py` computes `ROOT` as the project root (`parents[2]`) and loads `.env` from there via python-dotenv (shell vars win). `ANTHROPIC_API_KEY` absent → **OFFLINE** mode: rules-only routing, guidance copied verbatim from runbook lines. `llm.ask_json` returns `None` without a key and every caller must handle that fallback.
- Paths: `SERVEWELL_DATA` (default `<root>/ProvidedData`) and `SERVEWELL_AUDIT_LOG` (default `<root>/audit_log.jsonl`); empty values count as unset.
- `SERVEWELL_VERBOSE` is read once at `config` import time; `cli/run_demo.py` sets it from `--verbose` before importing anything.
- All tunables (model `claude-haiku-5-5`, max tokens, `TOP_K`, `MIN_RETRIEVAL_SCORE`, `CATEGORY_BOOST`, `CATEGORY_DOCS`) live in `config.py`. Thinking is explicitly disabled in `llm.py` because thinking tokens exhausted the small JSON budgets.

## Architecture

`servewell_agent/agent.py` `CaseAgent.process()` is the pipeline; stages live in `pipeline/` and `retrieval/`:

1. **Enrich** (`enrich.py`, no LLM) — asset/store/SLA lookups, known bugs from `kb/system-specs/version-matrix.csv`, warnings (unknown asset, store/version mismatch, expired warranty).
2. **Retrieve** — `retrieval/case_memory.CaseMemory` (BM25 over labelled train tickets, top 3) runs first; then `retrieval/knowledge_base.KnowledgeBase` (markdown split on `##`/`###` headings, BM25, category prefix boost) scores *all* chunks, chunks from docs the similar cases used are boosted ×1.3, then truncated to `TOP_K`. Chunk ids are `<doc relpath>#<n>` and are what guidance steps must cite.
3. **Route** — `triage.rule_based_routing` always runs. Signals `asset_not_found` / `vague_description` are hard rules that skip the LLM entirely. Otherwise the LLM (`ROUTING_PROMPT` in `agent.py`) gets runbook text, cases and the rule suggestion and makes the final call. Confidence < 0.5 or failed retrieval check downgrades to `needs_clarification`.
4. **Guide** (L1 only) — `guidance.usable_chunks` drops overview/escalation/symptom sections, known-bug pseudo-chunks are appended, LLM writes steps citing chunk ids; offline fallback is `guidance.offline_steps`.
5. **Guardrails** (`guardrails.py`) — grounding (every step cites a retrieved id) and unsafe-word checks; failure forces `l2_escalation` and drops guidance.
6. **Act** (`actions.py`) — summary built first and shown at the approval prompt; only `ALLOWED_ACTIONS` may run; everything appends to `audit_log.jsonl` via `audit.log` (kept separate so `llm.py` can log without importing `actions`).

Things that span files and are easy to break:
- **Leakage controls**: `CaseMemory` excludes the ticket's own id, never loads grader-only label fields (`evaluator_notes`, `expected_agent_action`, `chaos_correct_behavior`), and never indexes `resolution_notes`. Keep it that way when touching case retrieval or prompts.
- Routing values the code accepts are only `l1_guided`, `l2_escalation`, `needs_clarification` (labels also define `l1_self_service`, `non_it` but train labels only use the first two).
- `triage.decide_routing` and `guidance.write_guidance` are the older non-case versions; `CaseAgent` uses its own `decide_routing_with_cases` / `write_guidance_with_cases` (sharing `guidance.SYSTEM_PROMPT`).
- Routing rules were tuned on the training labels and there is no held-out set, so eval scores are optimistic.
- Before/after refactors, `servewell-eval --no-llm` output should be byte-identical; it is deterministic.
