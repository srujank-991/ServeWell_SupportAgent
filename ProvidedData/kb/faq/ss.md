Here are answers to all six, based on the code in `From-claude2/` and what we measured in this session. I've separated what's **built** from what's **planned**, because the panel is grading how well you can defend your choices.

---

### i. Agents, responsibilities, orchestration

**One agent with a fixed pipeline, not several agents working together.** `Agent.process()` in `agent.py` runs six steps in a fixed order. Each step is a plain Python module with a single job:

| Step          | Module          | LLM?                  | Responsibility                                                                  |
| ------------- | --------------- | --------------------- | ------------------------------------------------------------------------------- |
| 1. Enrich     | `enrich.py`     | No                    | Look up the asset, store, SLA and known bugs; flag problems in the data         |
| 2. Retrieve   | `kb.py`         | No                    | BM25 search over runbook sections                                               |
| 3. Route      | `triage.py`     | Yes (1 call)          | Rules suggest a route, then the LLM decides with that suggestion in front of it |
| 4. Guide      | `guidance.py`   | Yes (1 call, L1 only) | Write store-friendly steps that cite their sources                              |
| 5. Guardrails | `guardrails.py` | No                    | Check retrieval, confidence, grounding and unsafe content                       |
| 6. Act        | `actions.py`    | No                    | Simulated actions behind an approval gate, with an audit log                    |

`CaseAgent` (`agent_cases.py`) is a variant that adds **case memory**: it finds the 3 most similar solved tickets and uses them as precedent to boost related documents and inform routing. It excludes the ticket's own label (leave-one-out) and never loads the label fields meant for graders.

**Why not multiple agents:** triage is a linear process with a known order of steps. A fixed pipeline is predictable, easy to debug, and gives every decision a place in the trace. Several agents would add coordination problems without improving accuracy at this scale.

### ii. RAG structure and grounding

- **Indexing:** every `.md` file under `kb/` (runbooks, FAQs, SOPs, system specs) is split at `##` and `###` headings. Sections under 40 characters are dropped. Each section is indexed together with its file path and heading, so a descriptive filename such as `printer-wrong-output` counts as evidence.
- **Search:** BM25 over the ticket's subject, subcategory, description and system version, with a ×1.5 boost for documents in the ticket's category (a soft preference, not a filter). It returns the top 10 sections.
- **Grounding:**
  1. A **retrieval check**: if the best score is below the threshold, the agent asks for clarification instead of guessing.
  2. `usable_chunks()` keeps only sections that contain steps, dropping overview, symptoms and escalation sections.
  3. The LLM must use **only** the excerpts it's given, and every step must cite an excerpt ID.
  4. The **grounding check** rejects any step that cites a section that wasn't retrieved. A failure sends the ticket to L2.
- **Known weaknesses:**
  - Ranking is by section, so one runbook can fill all 10 slots. On our 2-ticket evaluation, recall@10 was 11%.
  - The grounding check confirms a citation exists, not that the step follows its source. In INC-90001, step 5 said "tell L2" where the runbook said "go to Resolution Step 2", and the check still passed.

### iii. Structured data, and tools vs. reasoning

- **Data:** `assets.csv`, `stores.csv`, `sla_matrix.csv` and `version-matrix.csv` are loaded into memory once. `enrich.py` does exact lookups: asset found or not, asset's store vs. ticket's store, version mismatch, expired warranty, SLA by priority and category, known bugs for the version, and ticket history.
- **There's no telemetry in the dataset**, so none is used. In production, live device status (is the printer online, POS heartbeat) would be another enrichment lookup.
- **Where the line sits:** anything with a definite answer is **code**. The LLM never looks up an asset or SLA; it's given the results. The LLM is used only where judgment is needed: weighing ambiguous evidence for routing, and rewriting runbook steps in plain language.
- **No LLM tool calling.** The model doesn't decide what to look up; every lookup runs every time. That makes the pipeline cheaper and repeatable, and the model can't skip a check.

### iv. Actions, human-in-the-loop, guardrails

- **Allowed actions:** `post_comment`, `update_ticket`, `escalate_to_l2`. Anything else is blocked and logged (`check_action_allowed`).
- **Which action each route triggers:**
  - `l1_guided`: post the steps for store staff.
  - `l2_escalation`: escalate with the reason, asset, SLA and what L1 already tried.
  - `needs_clarification`: post a question to the requester.
- **Human approval:** every action requires a human `y`. `--auto-approve` exists only for evaluation runs. Rejections are logged.
- **Fallbacks are on the safe side:**
  - Routing confidence below 0.5 → `needs_clarification`.
  - No good runbook match → ask, don't guess.
  - Grounding or unsafe-content failure → L2.
  - Unknown asset or very short description → clarification, decided by rules alone.
- **The agent never changes anything itself.** It doesn't restart devices or edit configurations; it writes instructions for people to follow.
- **Unsafe-content list** includes `factory reset`, `rm -rf` and `registry edit`. This conflicts with the runbooks: `printer-wrong-output.md` lists a factory reset as a last resort, and the driver-reinstall runbook includes regedit, so guidance built from those sections will always be sent to L2. That's defensible as the safe choice, but it's a conflict to point out.

### v. Evaluation, guardrails, observability

**Before deployment (built):**
- `evaluate.py` measures routing accuracy, **L2 escalation recall** (the main metric, because a missed escalation is the costly mistake), precision, retrieval recall@10, top-1 document hit and grounding pass rate.
- Example of a data-driven change: the history-notes rule raised L2 recall on training data from 84 to 98 of 143 tickets, with no new false escalations. On INC-00006 it changed the rule-based suggestion from `l1_guided` to `l2_escalation`.
- **Limits:**
  - There's no held-out test set, and the rules were tuned on the training data, so the numbers are optimistic.
  - The trap tickets have no `chaos_type` field in the labels, so results can't be broken down by trap type.
  - The LLM gives slightly different answers between runs (3 runs gave 5, 6 and 7 steps), so scores need several runs.

**Observability (built):** every ticket writes a trace (enrichment, retrieved sections and scores, each check's result, route and its source: rules or LLM) to `audit_log.jsonl`, along with each action's outcome (done, rejected or blocked). `ask_json` now warns when a reply is cut off at `max_tokens`. That problem was hiding behind a silent fallback until this session.

**Planned for production:**
- Log the prompt, response, model ID, token count and latency for every LLM call.
- Run in **shadow mode** first (the agent recommends, people decide, and both are compared).
- Track how often L2 sends a ticket back, step completion rates, and drift in confidence and retrieval scores.
- Build a held-out test set from new tickets.

### vi. Key trade-offs

| Decision          | Choice                                                    | Why                                                                                                                                       | Cost                                                                   |
| ----------------- | --------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| **Model**         | Claude Haiku 5.5, thinking **off**                        | Short, structured JSON tasks; fast and cheap. With thinking on, the reasoning used up the whole token budget and every reply was cut off. | Less reasoning on hard tickets; Sonnet is the upgrade path for routing |
| **Token limits**  | 300 for routing, 1536 for guidance                        | Measured: 130–160 and 580–781 tokens. The limit is a ceiling, so extra room costs nothing                                                 |                                                                        |
| **Framework**     | None, plain Python                                        | Fully visible, no hidden prompts or retries, easy to explain line by line                                                                 | No built-in tracing, retries or parallel runs                          |
| **Retrieval**     | BM25, no embeddings                                       | Error codes and model numbers (E-402, TM-T88VI) need exact matches; no extra infrastructure; scores are explainable                       | No synonyms; section-level ranking hurts recall                        |
| **Routing**       | Rules first, LLM decides with the rule suggestion visible | Rules are free, repeatable and work offline; the LLM handles ambiguity and explains its choice                                            | Rules are tuned to the training data                                   |
| **Autonomy line** | The agent advises, people act                             | Wrong steps at a busy restaurant are costly; every action is gated, logged and limited to 3 types                                         | Slower than automatic fixes                                            |
| **When in doubt** | Escalate or ask                                           | Missed escalations cost more than extra ones                                                                                              | More L2 load and clarification requests                                |

---

If the panel will read this, I can publish it as a shareable page.