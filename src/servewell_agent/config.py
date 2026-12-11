"""Settings for the ServeWell IT support agent. Change values here."""
import os
from pathlib import Path

# Project root (this file lives in <root>/src/servewell_agent/config.py).
ROOT = Path(__file__).resolve().parents[2]

# Load ANTHROPIC_API_KEY from this project's .env (a key already set in the shell wins).
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass  # python-dotenv not installed: export ANTHROPIC_API_KEY in the shell instead

# Default: ProvidedData/ inside this project. An empty SERVEWELL_DATA (e.g. "SERVEWELL_DATA=" in .env) counts as unset.
DATA_DIR = Path(os.environ.get("SERVEWELL_DATA") or ROOT / "ProvidedData")

# Stage-by-stage debug output (prompts, evidence, excerpts). Off by default; --verbose turns it on.
VERBOSE = os.environ.get("SERVEWELL_VERBOSE") == "1"


def vprint(*args):
    if VERBOSE:
        print(*args)

# LLM settings. The key is read from the ANTHROPIC_API_KEY environment variable.
# If there is no key, the agent runs in "offline" mode (no LLM, rules only).
MODEL = "claude-haiku-5-5"
# max_tokens is a ceiling, not a cost: you pay only for tokens actually generated.
ROUTING_MAX_TOKENS = 300    # routing JSON {routing, confidence, reason}: measured 130-160 tokens
GUIDANCE_MAX_TOKENS = 1536  # guidance JSON (steps + summary): measured 580-781 tokens; 300 truncated it

# Actions with routing confidence at or below this need a human to approve them; above it they run automatically.
HUMAN_REVIEW_THRESHOLD = 0.65

# Retrieval settings
TOP_K = 10                # chunks retrieved (guidance uses the best 5 step-chunks)
MAX_CHUNKS_PER_DOC = 0    # max chunks from one doc in the top K (0 = no cap); value set after measuring
MIN_RETRIEVAL_SCORE = 20.0 # below this the agent says "I don't have a runbook for this"
CATEGORY_BOOST = 1.5      # chunks from the ticket's own category score higher

# Pilot categories (ticket category -> kb file name prefixes that belong to it)
CATEGORY_DOCS = {
    "POS": ["runbooks/pos-", "faq/pos-faq", "system-specs/foodtech-pos", "system-specs/orbitpos"],
    "Printers": ["runbooks/printer-", "runbooks/pos-printer-integration", "faq/printers-faq",
                 "system-specs/epson-printer", "system-specs/star-printer"],
}

# Output files
AUDIT_LOG = Path(os.environ.get("SERVEWELL_AUDIT_LOG") or ROOT / "audit_log.jsonl")
