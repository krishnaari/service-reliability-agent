"""Agent tools. Read-only, parameterized SQL only: the model never writes SQL.

Each tool returns compact JSON-serializable data so answers stay grounded in
what the tools returned.
"""
from __future__ import annotations

from langchain_core.tools import tool

from . import db
from .retrieval import RepairRetriever, best_fix, predict_root_cause
from .scoring import default_as_of

_CON = None


def _con():
    global _CON
    if _CON is None:
        _CON = db.connect()
    return _CON


def use_connection(con) -> None:
    """Point the tools at a specific connection (tests, evals)."""
    global _CON
    _CON = con


@tool
def list_vulnerable_nodes(region_id: str = "", recommendation: str = "", top_n: int = 10) -> list[dict]:
    """List the most vulnerable nodes by score, highest first. Optionally filter by
    region_id (e.g. R-EAST) and recommendation ('split', 'fix', 'monitor')."""
    sql = """SELECT s.node_id, h.region_id, s.score, s.risk_tier, s.recommendation,
                    s.customers_at_risk, s.drivers
             FROM node_vulnerability_score s
             JOIN node n ON n.node_id = s.node_id JOIN hub h ON h.hub_id = n.hub_id
             WHERE s.as_of_date = ?"""
    params: list = [default_as_of().isoformat()]
    if region_id:
        sql += " AND h.region_id = ?"
        params.append(region_id.upper())
    if recommendation:
        sql += " AND s.recommendation = ?"
        params.append(recommendation.lower())
    sql += " ORDER BY s.score DESC LIMIT ?"
    params.append(max(1, min(int(top_n), 50)))
    return db.query(_con(), sql, tuple(params))


@tool
def get_node_profile(node_id: str) -> dict:
    """Node details, equipment list and current vulnerability score."""
    con = _con()
    node = db.query(con, "SELECT n.*, h.region_id FROM node n JOIN hub h ON h.hub_id = n.hub_id WHERE node_id = ?", (node_id,))
    if not node:
        return {"error": f"unknown node {node_id}"}
    return {
        "node": node[0],
        "equipment": db.query(con, "SELECT equipment_id, equipment_type, model, firmware_version, install_date FROM equipment WHERE node_id = ?", (node_id,)),
        "vulnerability": (db.query(con, "SELECT score, risk_tier, recommendation, drivers FROM node_vulnerability_score WHERE node_id = ? ORDER BY as_of_date DESC LIMIT 1", (node_id,)) or [None])[0],
    }


@tool
def get_node_history(node_id: str) -> dict:
    """Issue history for a node: totals plus recent outages and repairs with the
    fix applied and whether it held. Use this for frequent-offender questions."""
    con = _con()
    summary = db.query(con, "SELECT * FROM v_node_issue_history WHERE node_id = ?", (node_id,))
    if not summary:
        return {"error": f"unknown node {node_id}"}
    return {
        "summary": summary[0],
        "recent_outages": db.query(con, "SELECT start_ts, duration_min, severity, customers_affected, root_cause_category FROM outage WHERE node_id = ? ORDER BY start_ts DESC LIMIT 5", (node_id,)),
        "repairs": db.query(con, """SELECT r.repair_id, r.opened_ts, r.root_cause_category, r.action_category, r.action_taken, f.fix_effective
                                    FROM repair_log r LEFT JOIN fix_outcome f ON f.repair_id = r.repair_id
                                    WHERE r.node_id = ? ORDER BY r.opened_ts DESC LIMIT 10""", (node_id,)),
    }


@tool
def get_node_telemetry(node_id: str, days: int = 30) -> dict:
    """Average and worst telemetry for a node over the last N days."""
    rows = db.query(_con(), """SELECT metric_date, peak_utilization_pct, avg_snr_db, uncorrectable_cw_pct, power_alarm_count
                               FROM node_telemetry_daily WHERE node_id = ? AND metric_date < ?
                               ORDER BY metric_date DESC LIMIT ?""",
                    (node_id, default_as_of().isoformat(), max(1, min(int(days), 90))))
    if not rows:
        return {"error": f"no telemetry for {node_id}"}
    avg = lambda k: round(sum(r[k] for r in rows) / len(rows), 2)
    return {"days": len(rows), "avg_peak_utilization_pct": avg("peak_utilization_pct"),
            "max_peak_utilization_pct": max(r["peak_utilization_pct"] for r in rows),
            "avg_snr_db": avg("avg_snr_db"), "min_snr_db": min(r["avg_snr_db"] for r in rows),
            "avg_uncorrectable_cw_pct": avg("uncorrectable_cw_pct"),
            "power_alarms_total": sum(r["power_alarm_count"] for r in rows)}


@tool
def find_similar_repairs(symptom: str, k: int = 5) -> dict:
    """Find past field repairs with similar symptoms, the fix applied and whether it
    held, plus the likely root cause and the fix with the best track record."""
    hits = RepairRetriever.from_db(_con()).search(symptom, k=max(1, min(int(k), 10)))
    cause = predict_root_cause(hits)
    return {"likely_root_cause": cause, "recommended_fix": best_fix(hits, cause) if cause else None,
            "similar_repairs": [h.__dict__ for h in hits]}


@tool
def get_fix_effectiveness(root_cause_category: str = "") -> list[dict]:
    """How often each fix held (no repeat repair within 30 days), by root cause."""
    sql = "SELECT * FROM v_fix_effectiveness"
    if root_cause_category:
        return db.query(_con(), sql + " WHERE root_cause_category = ? ORDER BY effectiveness_rate DESC", (root_cause_category,))
    return db.query(_con(), sql + " ORDER BY root_cause_category, effectiveness_rate DESC")


ALL_TOOLS = [list_vulnerable_nodes, get_node_profile, get_node_history,
             get_node_telemetry, find_similar_repairs, get_fix_effectiveness]
