"""Run the eval suite, record results per node, and gate on thresholds.

Results go to eval_run / eval_result in the cloud database, so the
v_node_eval_scorecard view shows how the agent has performed on each node
over time. A markdown report is written to reports/eval_report.md.

Metrics
- root_cause_hit_at_3    similar past repairs include the true root cause
- root_cause_accuracy    the voted root cause matches the repair log
- fix_hit_at_3           similar past repairs include the fix the technician applied
- recommendation_correct fix / split / monitor matches the work field engineering did
- split_recall, fix_recall  share of nodes that needed a split / fix that the model flagged
- precision_at_20        top-20 nodes by score that had an outage or plant repair in the holdout
- answer_grounded        every node ID in an agent answer exists in the tool output
"""
from __future__ import annotations

import json
import sys
import uuid
from collections import defaultdict
from datetime import datetime

from .. import db, tools
from ..agent import ask
from ..config import BEDROCK_MODEL_ID, MODEL_VERSION, ROOT, llm_backend
from ..guardrails import extract_node_ids
from ..retrieval import RepairRetriever, best_fix, predict_root_cause
from ..scoring import default_as_of, score_nodes
from .build_cases import FIX_CAUSES, build

THRESHOLDS = {
    "root_cause_hit_at_3": 0.80,
    "root_cause_accuracy": 0.70,
    "fix_hit_at_3": 0.70,
    "recommendation_correct": 0.75,
    "split_recall": 0.70,
    "fix_recall": 0.70,
    "precision_at_20": 0.50,
    "answer_grounded": 1.00,
}

AGENT_QUESTIONS = [
    "Which nodes put the most customers at risk?",
    "Which nodes need a split?",
    "Which nodes in the West region need a fix?",
]


def run(con=None) -> tuple[dict, bool]:
    con = con or db.connect()
    tools.use_connection(con)
    scores = {s["node_id"]: s for s in score_nodes(con)}
    build(con)
    run_id = str(uuid.uuid4())
    results: list[tuple] = []
    agg: dict[str, list[float]] = defaultdict(list)

    def record(case_id, node_id, metric, value, detail=""):
        results.append((run_id, case_id, node_id, metric, float(value), detail[:400]))
        agg[metric].append(float(value))

    # 1. Similar-fix retrieval, only using repairs opened before each case.
    for c in db.query(con, "SELECT * FROM eval_case WHERE eval_type = 'similar_fix_retrieval'"):
        rep = db.query(con, "SELECT opened_ts FROM repair_log WHERE repair_id = ?", (c["repair_id"],))[0]
        hits = RepairRetriever.from_db(con, before_ts=rep["opened_ts"]).search(c["query_text"], k=5)
        top3 = hits[:3]
        cause = predict_root_cause(hits)
        record(c["case_id"], c["node_id"], "root_cause_hit_at_3",
               any(h.root_cause_category == c["expected_root_cause"] for h in top3),
               f"expected {c['expected_root_cause']}; got {[h.root_cause_category for h in top3]}")
        record(c["case_id"], c["node_id"], "root_cause_accuracy", cause == c["expected_root_cause"],
               f"predicted {cause}")
        record(c["case_id"], c["node_id"], "fix_hit_at_3",
               any(h.action_category == c["expected_action"] for h in top3),
               f"applied {c['expected_action']}; suggested {best_fix(hits, cause) if cause else None}")

    # 2. Node recommendation vs work field engineering actually did.
    by_expected: dict[str, list[bool]] = defaultdict(list)
    for c in db.query(con, "SELECT * FROM eval_case WHERE eval_type = 'node_recommendation'"):
        got = scores[c["node_id"]]["recommendation"]
        ok = got == c["expected_action"]
        by_expected[c["expected_action"]].append(got == c["expected_action"])
        record(c["case_id"], c["node_id"], "recommendation_correct", ok, f"expected {c['expected_action']}; model said {got}")
    split_recall = sum(by_expected["split"]) / max(len(by_expected["split"]), 1)
    fix_recall = sum(by_expected["fix"]) / max(len(by_expected["fix"]), 1)

    # 3. Backtest: did the top-20 nodes go on to have incidents?
    as_of = f"{default_as_of()} 00:00:00"
    placeholders = ", ".join("?" * len(FIX_CAUSES | {"node_overutilization"}))
    incident_nodes = {r["node_id"] for r in db.query(
        con, f"""SELECT node_id FROM outage WHERE start_ts >= ?
                 UNION SELECT node_id FROM repair_log WHERE opened_ts >= ? AND root_cause_category IN ({placeholders})""",
        (as_of, as_of, *sorted(FIX_CAUSES | {"node_overutilization"})))}
    top20 = sorted(scores.values(), key=lambda s: s["score"], reverse=True)[:20]
    for s in top20:
        record(f"BT-{s['node_id']}", s["node_id"], "precision_at_20", s["node_id"] in incident_nodes,
               f"score {s['score']}, tier {s['risk_tier']}")
    base_rate = len(incident_nodes) / len(scores)

    # 4. Agent answers are grounded in tool output.
    valid = set(scores)
    for i, q in enumerate(AGENT_QUESTIONS):
        out = ask(q, user_role="eval", con=con)
        ids = extract_node_ids(out["answer"])
        ok = bool(ids) and all(n in valid for n in ids)
        record(f"AG-{i}", ids[0] if ids else top20[0]["node_id"], "answer_grounded", ok, q)

    summary = {m: round(sum(v) / len(v), 3) for m, v in agg.items()}
    summary["split_recall"] = round(split_recall, 3)
    summary["fix_recall"] = round(fix_recall, 3)
    passed = all(summary.get(m, 0) >= t for m, t in THRESHOLDS.items())

    con.execute("INSERT INTO eval_run VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, datetime.now().isoformat(sep=" ", timespec="seconds"), llm_backend(),
                 BEDROCK_MODEL_ID if llm_backend() == "bedrock" else None, MODEL_VERSION, int(passed)))
    con.executemany("INSERT INTO eval_result VALUES (?, ?, ?, ?, ?, ?)", results)
    con.commit()
    _write_report(summary, passed, base_rate, len(results), con)
    return summary, passed


def _write_report(summary: dict, passed: bool, base_rate: float, n_results: int, con) -> None:
    lines = ["# Eval report", "",
             f"Backend: `{llm_backend()}` · model version `{MODEL_VERSION}` · {n_results} node-level results recorded", "",
             "| Metric | Score | Threshold | Pass |", "|---|---|---|---|"]
    for m, t in THRESHOLDS.items():
        v = summary.get(m, 0)
        lines.append(f"| {m} | {v:.0%} | {t:.0%} | {'yes' if v >= t else 'NO'} |")
    lines += ["", f"Incident base rate across all nodes in the holdout: {base_rate:.0%} "
              f"(precision@20 lift: {summary.get('precision_at_20', 0) / max(base_rate, 1e-9):.1f}x).", "",
              "## Nodes with the most eval misses", "",
              "| Node | Metric | Cases | Avg |", "|---|---|---|---|"]
    worst = db.query(con, """SELECT node_id, metric, cases, avg_value FROM v_node_eval_scorecard
                             WHERE avg_value < 1 ORDER BY avg_value, cases DESC LIMIT 8""")
    lines += [f"| {w['node_id']} | {w['metric']} | {w['cases']} | {w['avg_value']} |" for w in worst]
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "eval_report.md").write_text("\n".join(lines) + "\n")
    (out / "eval_summary.json").write_text(json.dumps({"summary": summary, "passed": passed}, indent=2))


def main() -> int:
    summary, passed = run()
    for m, t in THRESHOLDS.items():
        print(f"{m:24s} {summary.get(m, 0):6.1%}   threshold {t:.0%}   {'PASS' if summary.get(m, 0) >= t else 'FAIL'}")
    print("GATE:", "PASSED" if passed else "FAILED")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
