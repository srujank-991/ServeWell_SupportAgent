"""Loads tickets, labels, assets, stores and SLA data from the data folder."""
import csv
import glob
import json
import os

from servewell_agent.config import DATA_DIR


def read_csv(rel_path):
    with open(os.path.join(DATA_DIR, rel_path), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_assets():
    """Returns dict: asset_id -> row."""
    return {row["asset_id"]: row for row in read_csv("data/assets.csv")}


def load_stores():
    """Returns dict: store_id -> row."""
    return {row["store_id"]: row for row in read_csv("data/stores.csv")}


def load_sla():
    """Returns dict: (priority, category) -> row."""
    return {(r["priority"], r["category"]): r for r in read_csv("data/sla_matrix.csv")}


def load_version_matrix():
    """Returns list of rows from kb/system-specs/version-matrix.csv."""
    return read_csv("kb/system-specs/version-matrix.csv")


def load_ticket(ticket_id):
    """Find INC-xxxxx.json in tickets/train or tickets/raw."""
    for folder in ("train", "raw", "test"):
        path = os.path.join(DATA_DIR, "tickets", folder, ticket_id + ".json")
        if os.path.exists(path):
            return load_ticket_file(path)
    raise FileNotFoundError("Ticket not found: " + ticket_id)


def load_ticket_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_all_tickets(folder="train"):
    """Load every ticket json in tickets/<folder>/ (works for new test folders too)."""
    tickets = []
    pattern = os.path.join(DATA_DIR, "tickets", folder, "*.json")
    for path in sorted(glob.glob(pattern)):
        tickets.append(load_ticket_file(path))
    return tickets


def load_labels(filename="train_labels.json"):
    """Returns dict: ticket_id -> label."""
    with open(os.path.join(DATA_DIR, "labels", filename), encoding="utf-8") as f:
        return {x["ticket_id"]: x for x in json.load(f)}
