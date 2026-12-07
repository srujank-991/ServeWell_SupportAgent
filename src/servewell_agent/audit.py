"""Append-only audit log (JSON lines). Every decision and action is written here."""
import datetime
import json

from servewell_agent.config import AUDIT_LOG


def log(event, data):
    line = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "event": event, "data": data}
    with open(AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
