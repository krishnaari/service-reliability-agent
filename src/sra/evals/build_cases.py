"""Build eval cases from field repair logs, keyed at node level.

Repairs closed before the scoring date are the agent's history. Repairs in the
30-day holdout window after it become eval cases:

1. similar_fix_retrieval : given only the technician's symptom text, does the
   agent find past repairs with the same root cause and the same fix?
2. node_recommendation   : did the vulnerability model's fix / split / monitor
   call for each node match the work field engineering actually had to do?
"""
from __future__ import annotations

from .. import db
from ..scoring import default_as_of

SPLIT_CAUSES = {"node_overutilization"}
FIX_CAUSES = {"ingress_noise", "amplifier_failure", "connector_corrosion", "power_supply_failure"}
# fiber_cut and firmware_bug are not predictable from node health, so they do
# not count against the recommendation.


def build(con) -> int:
    as_of = f"{default_as_of()} 00:00:00"
    con.execute("DELETE FROM eval_result")
    con.execute("DELETE FROM eval_case")
    holdout = db.query(con, "SELECT * FROM repair_log WHERE opened_ts >= ? ORDER BY opened_ts", (as_of,))
    cases = []
    for r in holdout:
        cases.append((f"RET-{r['repair_id']}", r["node_id"], r["repair_id"], "similar_fix_retrieval",
                      r["symptom"], r["root_cause_category"], r["action_category"], r["opened_ts"][:10]))

    by_node: dict[str, list[dict]] = {}
    for r in holdout:
        by_node.setdefault(r["node_id"], []).append(r)
    for n in db.query(con, "SELECT node_id FROM node"):
        reps = by_node.get(n["node_id"], [])
        causes = {r["root_cause_category"] for r in reps}
        if causes & SPLIT_CAUSES:
            expected = "split"
        elif causes & FIX_CAUSES:
            expected = "fix"
        elif not causes:
            expected = "monitor"
        else:
            continue  # only unpredictable causes in the window
        anchor = (reps[0]["repair_id"] if reps else None)
        cases.append((f"REC-{n['node_id']}", n["node_id"], anchor, "node_recommendation",
                      "fix / split / monitor call for node", None, expected, default_as_of().isoformat()))
    rows = cases
    con.executemany("INSERT INTO eval_case VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    return len(rows)
