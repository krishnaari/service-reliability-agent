"""Synthetic source-system extracts for a cable/fiber access network.

Writes one file per source system to data/raw/, shaped like the real feeds:
  node_inventory.csv, equipment_inventory.csv, service_interruptions.csv,
  outages.csv, trouble_calls.csv, field_repair_logs.jsonl, telemetry_daily.csv

Each node has a hidden state (healthy, overloaded, degraded_plant, aging_power)
that drives its telemetry, calls, outages and repairs, so the scoring model and
evals have real signal to find. The hidden state is never written to the
database; evals derive ground truth from later repair logs, as in production.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

from .config import HISTORY_DAYS, HOLDOUT_DAYS, RAW_DIR, START_DATE

REGIONS = [("R-EAST", "East", "Coastal"), ("R-WEST", "West", "Mountain"),
           ("R-NORTH", "North", "Lakes"), ("R-SOUTH", "South", "Piedmont")]
STATES = {"healthy": 0.62, "overloaded": 0.14, "degraded_plant": 0.16, "aging_power": 0.08}

# Root cause -> (state that causes it, [(action_category, action text, probability the fix holds)])
FIXES = {
    "node_overutilization": [("node_split", "Performed node split: segmented service group and rebalanced customers onto new node", 0.95),
                             ("add_capacity", "Added downstream channels and rebalanced modems", 0.6)],
    "ingress_noise": [("replace_tap", "Replaced damaged tap and terminated open ports", 0.85),
                      ("clean_connectors", "Re-terminated loose connector and sealed against ingress", 0.6)],
    "amplifier_failure": [("replace_amplifier", "Replaced failed line extender amplifier and balanced levels", 0.92),
                          ("adjust_levels", "Re-balanced amplifier input and output levels", 0.45)],
    "connector_corrosion": [("replace_connectors", "Replaced corroded hardline connectors and applied weather sealing", 0.9),
                            ("clean_connectors", "Cleaned corroded connector and re-tightened", 0.5)],
    "power_supply_failure": [("replace_power_supply", "Replaced node power supply module", 0.9),
                             ("replace_batteries", "Replaced standby batteries in power supply cabinet", 0.65)],
    "fiber_cut": [("splice_fiber", "Spliced damaged fiber after third-party dig", 0.97)],
    "firmware_bug": [("firmware_upgrade", "Upgraded node firmware to vendor fixed release", 0.93)],
}
CAUSES_BY_STATE = {
    "overloaded": ["node_overutilization"],
    "degraded_plant": ["ingress_noise", "amplifier_failure", "connector_corrosion"],
    "aging_power": ["power_supply_failure"],
}
RANDOM_CAUSES = ["fiber_cut", "firmware_bug"]

SYMPTOMS = {
    "node_overutilization": ["Slow speeds in evening peak across many modems on node",
                             "Customers report buffering every night 7 to 11 pm, no plant faults found",
                             "Peak downstream utilization above 90 percent, speed complaints rising"],
    "ingress_noise": ["Intermittent service, upstream noise spikes and low SNR on node",
                      "Modems dropping offline intermittently, noise floor elevated in return path",
                      "Upstream ingress detected, pixelation and drops in rain"],
    "amplifier_failure": ["Multiple customers no service downstream of amplifier",
                          "Low downstream levels past amplifier, modems offline",
                          "Amplifier alarm and service loss on one leg of the node"],
    "connector_corrosion": ["Intermittent drops and high uncorrectable codewords after rain",
                            "Low SNR and rising uncorrectables, worse in wet weather",
                            "Signal degradation on hardline, intermittent outages"],
    "power_supply_failure": ["Node offline during utility power blip, standby did not hold",
                             "Power supply alarm and node outage, battery runtime low",
                             "Repeated power alarms, node drops when utility power fluctuates"],
    "fiber_cut": ["Complete loss of service on node, optical receive power zero",
                  "Node down, construction crew reported digging nearby"],
    "firmware_bug": ["Node reboots randomly, modems re-register in bulk",
                     "Node crashes after maintenance window, known vendor issue"],
}
DIAGNOSIS = {
    "node_overutilization": "Service group over capacity at peak; plant healthy",
    "ingress_noise": "Ingress entering return path at damaged tap or open port",
    "amplifier_failure": "Amplifier module failed; no output past device",
    "connector_corrosion": "Water intrusion and corrosion at hardline connector",
    "power_supply_failure": "Power supply module or batteries failed under load",
    "fiber_cut": "Fiber damaged between hub and node",
    "firmware_bug": "Known firmware defect causing reboots",
}


def _ts(day: int, rnd: random.Random) -> datetime:
    base = datetime.combine(START_DATE, datetime.min.time())
    return base + timedelta(days=day, minutes=rnd.randint(0, 1439))


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def generate(out_dir: Path = RAW_DIR, n_nodes: int = 160, seed: int = 7) -> dict[str, int]:
    rnd = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    days = HISTORY_DAYS + HOLDOUT_DAYS

    nodes, equipment, interruptions, outages, calls, repairs, telemetry = [], [], [], [], [], [], []
    hubs = [(f"HUB-{r[0][2:]}-{i}", r[0]) for r in REGIONS for i in range(1, 4)]
    counters = {"eq": 0, "si": 0, "out": 0, "call": 0, "rep": 0}

    for i in range(1, n_nodes + 1):
        state = rnd.choices(list(STATES), weights=list(STATES.values()))[0]
        hub_id, region_id = rnd.choice(hubs)
        node_id = f"N{i:04d}"
        customers = rnd.randint(480, 900) if state == "overloaded" else rnd.randint(120, 520)
        install_year = rnd.randint(2004, 2012) if state in ("degraded_plant", "aging_power") else rnd.randint(2010, 2023)
        nodes.append({
            "node_id": node_id, "hub_id": hub_id, "region_id": region_id,
            "node_type": rnd.choice(["HFC", "HFC", "DAA", "FTTH"]) if state == "healthy" else "HFC",
            "install_date": f"{install_year}-{rnd.randint(1, 12):02d}-15",
            "customers_served": customers, "business_customers": int(customers * rnd.uniform(0.03, 0.12)),
            "latitude": round(35.0 + rnd.uniform(-1.5, 1.5), 6), "longitude": round(-80.8 + rnd.uniform(-1.5, 1.5), 6),
            "_state": state,
        })
        node_eq = []
        for etype, model, vendor in [("optical_node", "ON-4400", "VendorA"), ("amplifier", "LE-870", "VendorB"),
                                     ("amplifier", "LE-870", "VendorB"), ("power_supply", "PS-90", "VendorC")]:
            counters["eq"] += 1
            eq = {"equipment_id": f"EQ{counters['eq']:06d}", "node_id": node_id, "equipment_type": etype,
                  "model": model, "vendor": vendor, "firmware_version": f"{rnd.randint(3, 5)}.{rnd.randint(0, 9)}",
                  "install_date": f"{install_year + rnd.randint(0, 6)}-06-01"}
            equipment.append(eq)
            node_eq.append(eq)

        # Daily telemetry and daily event draws.
        p_outage = {"healthy": 0.002, "overloaded": 0.008, "degraded_plant": 0.014, "aging_power": 0.012}[state]
        call_rate = {"healthy": 0.004, "overloaded": 0.016, "degraded_plant": 0.014, "aging_power": 0.008}[state]
        p_repair = {"healthy": 0.0, "overloaded": 0.03, "degraded_plant": 0.045, "aging_power": 0.03}[state]
        for d in range(days):
            day = START_DATE + timedelta(days=d)
            drift = d / days  # problems get a bit worse over time if unfixed
            telemetry.append({
                "node_id": node_id, "metric_date": day.isoformat(),
                "peak_utilization_pct": round(min(99.0, rnd.uniform(80, 94) + 4 * drift) if state == "overloaded" else rnd.uniform(35, 72), 2),
                "avg_snr_db": round(rnd.uniform(27, 31.5) - 1.5 * drift if state == "degraded_plant" else rnd.uniform(34, 40), 2),
                "uncorrectable_cw_pct": round(rnd.uniform(0.8, 3.0) if state == "degraded_plant" else rnd.uniform(0.0, 0.3), 3),
                "packet_loss_pct": round(rnd.uniform(0.5, 2.0) if state in ("overloaded", "degraded_plant") else rnd.uniform(0, 0.2), 3),
                "power_alarm_count": rnd.choice([0, 1, 1, 2, 3]) if state == "aging_power" else rnd.choice([0] * 12 + [1]),
                "max_temperature_c": round(rnd.uniform(30, 48), 2),
            })
            for _ in range(sum(rnd.random() < call_rate * customers / 100 for _ in range(3))):
                counters["call"] += 1
                ctype = {"overloaded": "slow_speed", "degraded_plant": "intermittent", "aging_power": "no_service"}.get(state, rnd.choice(["intermittent", "slow_speed", "video_tiling", "voice_quality"]))
                calls.append({"call_id": f"C{counters['call']:07d}", "node_id": node_id,
                              "account_hash": hashlib.sha1(f"{node_id}-{rnd.randint(1, customers)}".encode()).hexdigest()[:16],
                              "call_ts": _ts(d, rnd).isoformat(sep=" "), "call_type": ctype,
                              "truck_roll": int(rnd.random() < 0.35), "resolved_first_contact": int(rnd.random() < 0.45)})
            if rnd.random() < p_outage:
                counters["out"] += 1
                start = _ts(d, rnd)
                dur = rnd.randint(45, 480)
                affected = int(customers * rnd.uniform(0.5, 1.0))
                cause = rnd.choice(CAUSES_BY_STATE.get(state, RANDOM_CAUSES))
                outages.append({"outage_id": f"O{counters['out']:06d}", "node_id": node_id,
                                "start_ts": start.isoformat(sep=" "), "end_ts": (start + timedelta(minutes=dur)).isoformat(sep=" "),
                                "duration_min": dur, "severity": "SEV1" if affected > 500 else "SEV2" if affected > 200 else "SEV3",
                                "customers_affected": affected, "root_cause_category": cause})
            if rnd.random() < 0.004:
                counters["si"] += 1
                start = _ts(d, rnd)
                dur = rnd.randint(10, 240)
                planned = int(rnd.random() < 0.5)
                interruptions.append({"interruption_id": f"SI{counters['si']:06d}", "node_id": node_id,
                                      "start_ts": start.isoformat(sep=" "), "end_ts": (start + timedelta(minutes=dur)).isoformat(sep=" "),
                                      "duration_min": dur, "customers_affected": int(customers * rnd.uniform(0.1, 1.0)),
                                      "is_planned": planned, "cause_code": "maintenance" if planned else rnd.choice(["utility_power", "weather", "plant_fault"])})

        # Repairs: state-driven issues, with repeat visits when a fix does not hold.
        d = rnd.randint(0, 20)
        while d < days and p_repair:
            if rnd.random() < p_repair * 6:
                cause = rnd.choice(CAUSES_BY_STATE[state])
                fixed = _add_repair(repairs, counters, rnd, node_id, node_eq, cause, d)
                d += rnd.randint(7, 25) if not fixed else rnd.randint(20, 45)
            else:
                d += 5
        # Random, unpredictable issues can hit any node.
        if rnd.random() < 0.12:
            _add_repair(repairs, counters, rnd, node_id, node_eq, rnd.choice(RANDOM_CAUSES), rnd.randint(0, days - 1))

    files = {
        "node_inventory.csv": [{k: v for k, v in n.items() if not k.startswith("_")} for n in nodes],
        "equipment_inventory.csv": equipment, "service_interruptions.csv": interruptions,
        "outages.csv": outages, "trouble_calls.csv": calls, "telemetry_daily.csv": telemetry,
    }
    for name, rows in files.items():
        _write_csv(out_dir / name, rows)
    with (out_dir / "field_repair_logs.jsonl").open("w") as f:
        for r in sorted(repairs, key=lambda r: r["opened_ts"]):
            f.write(json.dumps(r) + "\n")
    (out_dir / "regions.json").write_text(json.dumps(
        {"regions": [dict(zip(["region_id", "region_name", "market"], r)) for r in REGIONS],
         "hubs": [{"hub_id": h, "region_id": r, "hub_name": f"{h.title()} Headend"} for h, r in hubs]}, indent=2))
    return {k: len(v) for k, v in files.items()} | {"field_repair_logs.jsonl": len(repairs)}


def _add_repair(repairs, counters, rnd, node_id, node_eq, cause, day) -> bool:
    options = FIXES[cause]
    action_cat, action_text, hold_p = rnd.choice(options)
    counters["rep"] += 1
    opened = _ts(day, rnd)
    eq_type = {"amplifier_failure": "amplifier", "power_supply_failure": "power_supply"}.get(cause, "optical_node")
    eq = next((e for e in node_eq if e["equipment_type"] == eq_type), None)
    repairs.append({
        "repair_id": f"R{counters['rep']:06d}", "node_id": node_id,
        "equipment_id": eq["equipment_id"] if eq else None, "technician_id": f"T{rnd.randint(100, 160)}",
        "opened_ts": opened.isoformat(sep=" "), "closed_ts": (opened + timedelta(hours=rnd.randint(2, 30))).isoformat(sep=" "),
        "symptom": rnd.choice(SYMPTOMS[cause]), "diagnosis": DIAGNOSIS[cause],
        "root_cause_category": cause, "action_category": action_cat, "action_taken": action_text,
        "parts_replaced": action_cat.replace("replace_", "") if action_cat.startswith("replace_") else None,
    })
    return rnd.random() < hold_p


if __name__ == "__main__":
    print(generate())
