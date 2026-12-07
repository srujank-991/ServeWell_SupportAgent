"""End-to-end smoke test in OFFLINE mode against the provided dataset (no API calls)."""
import pytest

from servewell_agent.config import DATA_DIR

pytestmark = pytest.mark.skipif(not (DATA_DIR / "kb").exists(), reason="ProvidedData not available")


def test_case_agent_offline_pin_pad():
    from servewell_agent.agent import CaseAgent
    from servewell_agent.data.loader import (load_assets, load_sla, load_stores, load_ticket,
                                             load_version_matrix)
    from servewell_agent.retrieval.knowledge_base import KnowledgeBase

    agent = CaseAgent(KnowledgeBase(), load_assets(), load_stores(), load_sla(), load_version_matrix(),
                      auto_approve=True)
    trace = agent.process(load_ticket("INC-00004"))
    assert trace["routing"]["source"] == "rules"
    assert trace["routing"]["routing"] == "l1_guided"
    assert "INC-00004" not in [c["id"] for c in trace["similar_cases"]]   # leave-one-out
    assert trace["retrieved_docs"][0] == "runbooks/pos-pin-pad.md"
    assert all(ok for _, ok, _ in trace["checks"])
