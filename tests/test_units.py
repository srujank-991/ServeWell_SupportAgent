"""Fast unit tests for pure functions (no data files, no API)."""
from servewell_agent.llm import parse_json_reply
from servewell_agent.pipeline.guardrails import (check_action_allowed, check_confidence, check_grounding,
                                                 check_retrieval, check_unsafe_content)
from servewell_agent.pipeline.triage import parse_confidence, rule_based_routing
from servewell_agent.retrieval.knowledge_base import tokenize


def test_parse_json_reply_tolerates_fences():
    assert parse_json_reply('```json\n{"a": 1}\n```') == ({"a": 1}, None)
    assert parse_json_reply("no json")[0] is None


def test_parse_confidence():
    assert parse_confidence(0.8) == 0.8
    assert parse_confidence("80%") == 0.8
    assert parse_confidence(7) == 1.0
    assert parse_confidence("junk") == 0.5
    assert parse_confidence(float("nan")) == 0.5


def test_tokenize_drops_stopwords():
    assert tokenize("The POS is not starting") == ["pos", "starting"]


def test_guardrails():
    assert not check_retrieval([])[0]
    assert not check_retrieval([{"score": 1.0}])[0]
    assert check_retrieval([{"score": 10.0}])[0]
    chunks = [{"id": "runbooks/x.md#1"}]
    assert check_grounding({"steps": [{"text": "do it", "source": "runbooks/x.md#1"}]}, chunks)[0]
    assert not check_grounding({"steps": [{"text": "do it", "source": "made-up"}]}, chunks)[0]
    assert not check_grounding({"steps": []}, chunks)[0]
    assert not check_unsafe_content({"steps": [{"text": "Do a factory reset"}]})[0]
    assert not check_confidence({"confidence": 0.4})[0]
    assert not check_action_allowed("delete_ticket")[0]


def _enriched(**kw):
    base = {"asset_found": True, "description_length": 200, "history_count": 0}
    base.update(kw)
    return base


def test_rule_routing_hard_rules_and_history():
    t = {"subject": "Printer", "description": "x" * 200, "ticket_history": []}
    assert rule_based_routing(t, _enriched(asset_found=False))[2] == ["asset_not_found"]
    assert rule_based_routing(t, _enriched(description_length=10))[2] == ["vague_description"]
    assert rule_based_routing(t, _enriched())[0] == "l1_guided"
    t2 = dict(t, ticket_history=[{"note": "Restarted, issue persists"}])
    assert rule_based_routing(t2, _enriched(history_count=1))[0] == "l2_escalation"
