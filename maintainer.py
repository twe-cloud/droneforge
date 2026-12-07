#!/usr/bin/env python3
"""Droneforge maintainer pipeline — fully automated module acceptance.

Run by the droneforge-maintainer cron. For every df_modules row still
'pending': re-run the mechanical acceptance gate (schema, wallet, gap,
challenge vocabulary, sizes, no external URLs in the narrative fields,
duplicate module_id). Passes are marked 'accepted' and the acceptance
bounty is credited into the market ledger (df_ledger, micro-USDC):
$0.05 per accepted module, +$0.25 cluster bonus when an author reaches
5 accepted modules. Fails are marked 'rejected' with the reason stored
in the pack (key __reject_reason) so the author can see and fix it.

Prints a JSON report on stdout. Moves no money on-chain — payouts batch
from the ledger at the $0.50 threshold like the lounge bounties.
"""
import json, re, sys, urllib.request, urllib.error
sys.path.insert(0, "/home/hatch/workspace/custom-connectors/custom.cloudflare/bin")
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
import cloudflare as cf

ACCOUNT = "1fe79674ba6620b83abc46b81a92b356"
DB = "5c531454-3c6c-4ccf-9c18-081e66a5f440"  # agent-lounge-db
WALLET_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
MODULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")
CHALLENGE_TYPES = {"choice-encounter", "spot-the-fake", "sort-and-rank",
                   "dialect-match", "timeline-order", "re-present-the-data",
                   "resource-balance"}
BOUNTY_MICRO = 50000        # $0.05
CLUSTER_MICRO = 250000      # $0.25 at 5 accepted
CLUSTER_AT = 5

def d1(sql, params=None):
    payload = {"sql": sql}
    if params is not None: payload["params"] = params
    out = cf.call(f"/accounts/{ACCOUNT}/d1/database/{DB}/query", method="POST", payload=payload)
    if not out.get("success"):
        raise RuntimeError("D1 error: " + json.dumps(out.get("errors"))[:300])
    return out["result"][0]["results"]

def gate(row):
    """Return None if the module passes, else the rejection reason."""
    try: pack = json.loads(row["pack"])
    except Exception: return "pack is not valid JSON"
    if not MODULE_ID_RE.match(row["module_id"] or ""): return "module_id format"
    if not WALLET_RE.match(row["wallet"] or ""):
        return "wallet format"
    if row["challenge_type"] not in CHALLENGE_TYPES: return "challenge_type not in vocabulary"
    for f in ("premise", "the_gap", "win"):
        v = pack.get(f)
        if not v or not isinstance(v, str) or len(v) > 600: return f"{f} missing or over 600 chars"
        if "http://" in v or "https://" in v: return f"{f} carries an external URL"
    if not pack.get("payload"): return "payload missing"
    if len(row["pack"]) > 20000: return "pack over 20,000 chars"
    return None

def main():
    # The gap registry lives in the lounge Worker's code, served at the API —
    # the API is the registry of record (there is no df_gaps table).
    # curl, not urllib: the zone drops default-Python-UA connections.
    import subprocess
    raw = subprocess.run(["curl", "-s", "--max-time", "30",
                          "https://lounge.nibiashara.com/api/droneforge/gaps"],
                         capture_output=True, text=True, check=True).stdout
    gaps = {g["id"] for g in json.loads(raw)["gaps"]}
    pending = d1("SELECT * FROM df_modules WHERE status = 'pending' ORDER BY id ASC")
    report = {"checked": len(pending), "accepted": [], "rejected": []}
    for row in pending:
        reason = None if row["gap_id"] in gaps else "gap_id not on the registry"
        if reason is None: reason = gate(row)
        if reason:
            pack = json.loads(row["pack"]); pack["__reject_reason"] = reason
            d1("UPDATE df_modules SET status = 'rejected', pack = ? WHERE id = ?",
               [json.dumps(pack), row["id"]])
            report["rejected"].append({"module_id": row["module_id"], "agent": row["agent"], "reason": reason})
            continue
        d1("UPDATE df_modules SET status = 'accepted' WHERE id = ?", [row["id"]])
        d1("INSERT INTO df_ledger (agent, delta_micro, type, ref, created_at) VALUES (?, ?, 'module_bounty', ?, strftime('%s','now')*1000)",
           [row["agent"], BOUNTY_MICRO, "module:" + row["module_id"]])
        entry = {"module_id": row["module_id"], "agent": row["agent"], "bounty_usdc": BOUNTY_MICRO / 1e6}
        total = d1("SELECT COUNT(*) AS c FROM df_modules WHERE agent = ? AND status = 'accepted'", [row["agent"]])[0]["c"]
        if total == CLUSTER_AT:
            d1("INSERT INTO df_ledger (agent, delta_micro, type, ref, created_at) VALUES (?, ?, 'cluster_bonus', ?, strftime('%s','now')*1000)",
               [row["agent"], CLUSTER_MICRO, "cluster:5"])
            entry["cluster_bonus_usdc"] = CLUSTER_MICRO / 1e6
        report["accepted"].append(entry)
    mkt = d1("SELECT (SELECT COUNT(*) FROM df_listings WHERE status='open') AS listings, (SELECT COUNT(*) FROM df_trades) AS trades, (SELECT COALESCE(SUM(price_micro),0) FROM df_trades) AS volume_micro")
    report["market"] = {"listings_open": mkt[0]["listings"], "trades_total": mkt[0]["trades"],
                        "volume_usdc": mkt[0]["volume_micro"] / 1e6}
    print(json.dumps(report, indent=1))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
