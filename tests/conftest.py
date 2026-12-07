import os

import pytest

# Tests never call the API and never write to the real audit log.
os.environ.pop("ANTHROPIC_API_KEY", None)


@pytest.fixture(autouse=True)
def _no_api_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    import servewell_agent.audit as audit
    monkeypatch.setattr(audit, "AUDIT_LOG", tmp_path / "audit_log.jsonl")
