"""Thin wrapper around the Anthropic API. Returns None when no API key is set,
so the rest of the code can fall back to offline (rules-only) mode."""
import json
import os

from servewell_agent.config import MODEL, ROUTING_MAX_TOKENS
from servewell_agent.audit import log

LLM_ATTEMPTS = 2   # one retry: an unusable reply (~1 in 5 for guidance) rarely happens twice in a row


def llm_available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def parse_json_reply(text):
    """Return (dict, None) or (None, why it failed). Tolerates ```json fences and text around the object."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return None, "no JSON object in reply"
    try:
        return json.loads(text[start:end + 1]), None
    except json.JSONDecodeError as e:
        pos = start + e.pos
        return None, "JSON parse error: %s; near: %r" % (e.msg, text[max(0, pos - 80):pos + 40])


def ask_json(system_prompt, user_prompt, max_tokens=ROUTING_MAX_TOKENS):
    """Ask the model for a JSON answer. Returns a dict, or None if every attempt fails.
    Each failure is printed and written to the audit log, so a fallback is never silent."""
    if not llm_available():
        return None
    import anthropic
    client = anthropic.Anthropic()   # the SDK itself already retries rate limits and 5xx errors
    for attempt in range(1, LLM_ATTEMPTS + 1):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=max_tokens,
                # Haiku 5.5 thinks by default and thinking tokens count toward max_tokens, which used up
                # both budgets before any JSON was written. These are short structured tasks: no thinking.
                thinking={"type": "disabled"},
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
        except anthropic.APIError as e:
            why, text = "API error: %s: %s" % (type(e).__name__, str(e)[:200]), ""
        else:
            # Newer models can return a thinking block before the answer, so join only the text blocks.
            text = "".join(b.text for b in response.content if b.type == "text")
            answer, why = parse_json_reply(text)
            if response.stop_reason == "max_tokens":
                why = "reply cut off at max_tokens=%d (raise the limit in config.py)" % max_tokens
            if answer is not None and response.stop_reason != "max_tokens":
                return answer
        print("WARNING: LLM attempt %d/%d unusable: %s" % (attempt, LLM_ATTEMPTS, why))
        log("llm_reply_unusable", {"attempt": attempt, "of": LLM_ATTEMPTS, "why": why,
                                   "prompt": system_prompt[:60], "reply_start": text[:300]})
    return None
