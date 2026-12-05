"""Node vulnerability scoring and fix / split recommendation.

Score (0-100) = likelihood of a customer-impacting failure x customer impact.

Likelihood blends six signals, each converted to a percentile across nodes so
no single unit dominates:
  outages, unplanned interruptions, trouble calls per 100 customers,
  repeat repairs, telemetry stress (utilization, SNR, uncorrectables, power alarms),
  equipment age.
Impact scales with customers served (business customers count double).

Recommendation rules are deliberately explicit so field operations can audit them:
  split   : peak utilization is the main stress and the node serves many customers
  fix     : plant health signals (SNR, uncorrectables, power alarms, repeat repairs)
  monitor : otherwise
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from . import db
from .config import HISTORY_DAYS, MODEL_VERSION, START_DATE

WEIGHTS = {"outages": 0.22, "interruptions": 0.08, "calls_per_100": 0.18,
           "repeat_repairs": 0.12, "telemetry_stress": 0.30, "equipment_age": 0.10}
SPLIT_UTILIZATION_PCT = 80.0
SPLIT_MIN_CUSTOMERS = 400
FIX_SNR_DB = 32.0
FIX_UNCORRECTABLE_PCT = 0.8
FIX_POWER_ALARMS_PER_DAY = 0.8

FEATURE_SQL = """
SELECT n.node_id, n.customers_served, n.business_customers, n.install_date,
  (SELECT COUNT(*) FROM outage o WHERE o.node_id = n.node_id AND o.start_ts >= :start AND o.start_ts < :end) AS outages,
  (SELECT COUNT(*) FROM service_interruption s WHERE s.node_id = n.node_id AND s.is_planned = 0
        AND s.start_ts >= :start AND s.start_ts < :end) AS interruptions,
  (SELECT COUNT(*) FROM trouble_call c WHERE c.node_id = n.node_id AND c.call_ts >= :start AND c.call_ts < :end) AS calls,
  (SELECT COUNT(*) FROM repair_log r WHERE r.node_id = n.node_id AND r.opened_ts >= :start AND r.opened_ts < :end) AS repairs,
  (SELECT AVG(peak_utilization_pct) FROM node_telemetry_daily t WHERE t.node_id = n.node_id AND t.metric_date >= :start_d AND t.metric_date < :end_d) AS util,
  (SELECT AVG(avg_snr_db) FROM node_telemetry_daily t WHERE t.node_id = n.node_id AND t.metric_date >= :start_d AND t.metric_date < :end_d) AS snr,
  (SELECT AVG(uncorrectable_cw_pct) FROM node_telemetry_daily t WHERE t.node_id = n.node_id AND t.metric_date >= :start_d AND t.metric_date < :end_d) AS uncorr,
  (SELECT AVG(power_alarm_count) FROM node_telemetry_daily t WHERE t.node_id = n.node_id AND t.metric_date >= :start_d AND t.metric_date < :end_d) AS alarms
FROM node n
"""


def _pct_rank(values: list[float]) -> list[float]:
    order = sorted(values)
    n = len(values) - 1 or 1
    return [order.index(v) / n for v in values]


def default_as_of() -> date:
    return START_DATE + timedelta(days=HISTORY_DAYS)


def compute_features(con, as_of: date, lookback_days: int = 60) -> list[dict]:
    start = as_of - timedelta(days=lookback_days)
    rows = db.query(con, FEATURE_SQL, {"start": f"{start} 00:00:00", "end": f"{as_of} 00:00:00",
                                       "start_d": start.isoformat(), "end_d": as_of.isoformat()})
    for r in rows:
        r["calls_per_100"] = 100 * r["calls"] / max(r["customers_served"], 1)
        r["repeat_repairs"] = max(r["repairs"] - 1, 0)
        r["equipment_age"] = as_of.year - int(r["install_date"][:4])
        r["telemetry_stress"] = (
            max(r["util"] - 70, 0) / 25                     # utilization above 70% is stress
            + max(36 - r["snr"], 0) / 6                     # SNR below 36 dB
            + min(r["uncorr"], 3) / 3
            + min(r["alarms"], 2) / 2
        )
    return rows


def score_nodes(con, as_of: date | None = None, persist: bool = True) -> list[dict]:
    as_of = as_of or default_as_of()
    rows = compute_features(con, as_of)
    ranks = {k: _pct_rank([r[k] for r in rows]) for k in WEIGHTS}
    max_impact = max(math.log1p(r["customers_served"] + r["business_customers"]) for r in rows)
    out = []
    for i, r in enumerate(rows):
        likelihood = sum(w * ranks[k][i] for k, w in WEIGHTS.items())
        impact = math.log1p(r["customers_served"] + r["business_customers"]) / max_impact
        score = round(100 * likelihood * (0.5 + 0.5 * impact), 2)
        rec, drivers = recommend(r)
        out.append({"node_id": r["node_id"], "as_of_date": as_of.isoformat(), "score": score,
                    "risk_tier": "high" if score >= 45 else "medium" if score >= 30 else "low",
                    "recommendation": rec, "customers_at_risk": r["customers_served"],
                    "drivers": "; ".join(drivers) or "no material risk drivers",
                    "model_version": MODEL_VERSION, "features": r})
    out.sort(key=lambda x: x["score"], reverse=True)
    if persist:
        con.executemany(
            "INSERT OR REPLACE INTO node_vulnerability_score VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(o["node_id"], o["as_of_date"], o["score"], o["risk_tier"], o["recommendation"],
              o["customers_at_risk"], o["drivers"], o["model_version"]) for o in out])
        con.commit()
    return out


def recommend(f: dict) -> tuple[str, list[str]]:
    drivers = []
    if f["util"] >= SPLIT_UTILIZATION_PCT:
        drivers.append(f"peak utilization {f['util']:.0f}%")
    if f["snr"] < FIX_SNR_DB:
        drivers.append(f"low SNR {f['snr']:.1f} dB")
    if f["uncorr"] >= FIX_UNCORRECTABLE_PCT:
        drivers.append(f"uncorrectables {f['uncorr']:.2f}%")
    if f["alarms"] >= FIX_POWER_ALARMS_PER_DAY:
        drivers.append(f"{f['alarms']:.1f} power alarms/day")
    if f["repeat_repairs"]:
        drivers.append(f"{f['repeat_repairs']} repeat repairs in 60 days")
    if f["outages"]:
        drivers.append(f"{f['outages']} outages in 60 days")

    plant_issue = (f["snr"] < FIX_SNR_DB or f["uncorr"] >= FIX_UNCORRECTABLE_PCT
                   or f["alarms"] >= FIX_POWER_ALARMS_PER_DAY)
    if f["util"] >= SPLIT_UTILIZATION_PCT and f["customers_served"] >= SPLIT_MIN_CUSTOMERS and not plant_issue:
        return "split", drivers
    if plant_issue:
        return "fix", drivers
    return "monitor", drivers
