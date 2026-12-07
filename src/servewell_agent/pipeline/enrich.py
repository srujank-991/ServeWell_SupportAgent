"""Step 1: add structured context to a ticket (asset, store, SLA, known bugs).
No LLM here - this is plain lookups, so it is fast, free and always correct."""


def enrich_ticket(ticket, assets, stores, sla, version_matrix):
    info = {"warnings": []}

    # --- asset ---
    asset = assets.get(ticket.get("asset_id"))
    info["asset_found"] = asset is not None
    info["asset"] = asset
    if ticket.get("asset_id") and asset is None:
        info["warnings"].append("Asset %s does not exist in the asset list." % ticket["asset_id"])
    if asset:
        if asset["store_id"] != ticket["store_id"]:
            info["warnings"].append("Asset belongs to store %s, not %s." % (asset["store_id"], ticket["store_id"]))
        if ticket.get("system_version") and asset["system_version"] != ticket["system_version"]:
            info["warnings"].append("Ticket says %s but asset record says %s." % (ticket["system_version"], asset["system_version"]))
        if asset["warranty_expiry"] and asset["warranty_expiry"] < ticket["date_opened"][:10]:
            info["warnings"].append("Asset warranty expired on %s." % asset["warranty_expiry"])

    # --- store ---
    info["store"] = stores.get(ticket.get("store_id"))
    if info["store"] is None:
        info["warnings"].append("Store %s not found." % ticket.get("store_id"))

    # --- SLA ---
    info["sla"] = sla.get((ticket["priority"], ticket["category"])) or sla.get((ticket["priority"], "General"))

    # --- known bugs for this system version ---
    info["known_bugs"] = []
    version_text = ticket.get("system_version") or ""
    for row in version_matrix:
        if (row["system"] + " " + row["version"]) == version_text and row["known_bugs"] != "None known":
            info["known_bugs"].append("%s (%s)" % (row["known_bugs"], row["patch_available"]))

    # --- ticket quality ---
    info["history_count"] = len(ticket.get("ticket_history", []))
    info["description_length"] = len(ticket.get("description", ""))
    return info
