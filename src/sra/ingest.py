"""Load source-system extracts into the target cloud database.

Steps per source: read -> validate (data quality rules) -> load core table.
Then derive fix_outcome from the repair logs: a fix "held" if the same node
had no repair for the same root cause within 30 days.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from . import db
from .config import RAW_DIR

LOAD_ORDER = [
    ("node", "node_inventory.csv"),
    ("equipment", "equipment_inventory.csv"),
    ("service_interruption", "service_interruptions.csv"),
    ("outage", "outages.csv"),
    ("trouble_call", "trouble_calls.csv"),
    ("node_telemetry_daily", "telemetry_daily.csv"),
]


class DataQualityError(ValueError):
    pass


def _read(path: Path) -> list[dict]:
    if path.suffix == ".jsonl":
        return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    with path.open() as f:
        return list(csv.DictReader(f))


def _check(table: str, rows: list[dict], node_ids: set[str]) -> list[dict]:
    """Reject the batch on structural problems; drop and count bad rows otherwise."""
    if not rows:
        raise DataQualityError(f"{table}: empty extract")
    good, bad = [], 0
    for r in rows:
        if table != "node" and r.get("node_id") not in node_ids:
            bad += 1
            continue
        if "start_ts" in r and r["end_ts"] < r["start_ts"]:
            bad += 1
            continue
        good.append(r)
    if bad / len(rows) > 0.02:
        raise DataQualityError(f"{table}: {bad} of {len(rows)} rows failed checks")
    return good


def _insert(con, table: str, rows: list[dict]) -> None:
    cols = [c for c in rows[0] if c != "region_id" or table != "node"]
    sql = f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    con.executemany(sql, [[(r[c] if r[c] != "" else None) for c in cols] for r in rows])


def derive_fix_outcomes(con) -> int:
    repairs = db.query(con, "SELECT repair_id, node_id, opened_ts, root_cause_category, action_category FROM repair_log ORDER BY opened_ts")
    by_key = defaultdict(list)
    for r in repairs:
        by_key[(r["node_id"], r["root_cause_category"])].append(r)
    last_ts = max(r["opened_ts"] for r in repairs)
    rows = []
    for group in by_key.values():
        for i, r in enumerate(group):
            opened = datetime.fromisoformat(r["opened_ts"])
            if datetime.fromisoformat(last_ts) - opened < timedelta(days=30):
                continue  # not enough follow-up time to judge the fix yet
            nxt = group[i + 1] if i + 1 < len(group) else None
            repeat = int(bool(nxt) and datetime.fromisoformat(nxt["opened_ts"]) - opened <= timedelta(days=30))
            rows.append((r["repair_id"], r["node_id"], r["action_category"], r["root_cause_category"], repeat, 1 - repeat))
    con.executemany("INSERT OR REPLACE INTO fix_outcome VALUES (?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def load_all(raw_dir: Path = RAW_DIR, con=None) -> dict[str, int]:
    own = con is None
    con = con or db.connect()
    db.create_schema(con)
    ref = json.loads((raw_dir / "regions.json").read_text())
    _insert(con, "region", ref["regions"])
    _insert(con, "hub", ref["hubs"])
    counts: dict[str, int] = {}
    node_ids: set[str] = set()
    for table, fname in LOAD_ORDER:
        rows = _check(table, _read(raw_dir / fname), node_ids)
        _insert(con, table, rows)
        counts[table] = len(rows)
        if table == "node":
            node_ids = {r["node_id"] for r in rows}
    repairs = _check("repair_log", _read(raw_dir / "field_repair_logs.jsonl"), node_ids)
    _insert(con, "repair_log", repairs)
    counts["repair_log"] = len(repairs)
    counts["fix_outcome"] = derive_fix_outcomes(con)
    con.commit()
    if own:
        con.close()
    return counts
