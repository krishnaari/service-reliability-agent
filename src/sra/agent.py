"""Service Reliability Agent: LangChain tool-calling agent on AWS Bedrock.

Two backends behind one `ask()` function:
- bedrock : LangChain `create_agent` with ChatBedrockConverse (a Bedrock foundation model)
            choosing among the read-only tools.
- offline : a deterministic planner that calls the same tools in a fixed plan
            per intent, so the project runs and is testable with no AWS account.

Every request is screened by guardrails and written to agent_interaction.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime

from . import db, tools
from .config import AWS_REGION, BEDROCK_MODEL_ID, llm_backend
from .guardrails import extract_node_ids, is_injection

SYSTEM_PROMPT = """You are the Service Reliability Agent for a broadband access network.
You help three groups:
- Customer operations: which nodes put the most customers at risk, so they can act before customers call.
- Network planning: which vulnerable nodes need a fix versus a node split.
- Field technicians: a node's issue history, and how similar issues were resolved and whether the fix held.

Rules:
- Use the tools for every fact. Never invent node IDs, counts or scores.
- Cite node IDs, scores and customer counts exactly as the tools return them.
- Recommend; never claim work was dispatched or completed.
- Keep answers short: a one-line conclusion, then bullet points."""


def _bedrock_agent():
    from langchain.agents import create_agent
    from langchain_aws import ChatBedrockConverse

    if not BEDROCK_MODEL_ID:
        raise RuntimeError("Set BEDROCK_MODEL_ID to a Bedrock model or inference profile id")
    model = ChatBedrockConverse(model=BEDROCK_MODEL_ID, region_name=AWS_REGION, temperature=0)
    return create_agent(model, tools=tools.ALL_TOOLS, system_prompt=SYSTEM_PROMPT)


def _ask_bedrock(question: str) -> tuple[str, list[str]]:
    result = _bedrock_agent().invoke({"messages": [{"role": "user", "content": question}]})
    called = [tc["name"] for m in result["messages"] for tc in getattr(m, "tool_calls", []) or []]
    return result["messages"][-1].content, called


def _fmt_nodes(rows: list[dict]) -> str:
    return "\n".join(f"- {r['node_id']} ({r['region_id']}): score {r['score']}, {r['customers_at_risk']} customers, "
                     f"{r['recommendation']} because {r['drivers']}" for r in rows)


def _ask_offline(question: str) -> tuple[str, list[str]]:
    q = question.lower()
    called: list[str] = []

    def call(t, **kw):
        called.append(t.name)
        return t.invoke(kw)

    nodes = extract_node_ids(question)
    region = next((r for r in ["R-EAST", "R-WEST", "R-NORTH", "R-SOUTH"] if r.lower() in q or r[2:].lower() + " region" in q), "")

    if nodes:
        node = nodes[0]
        prof = call(tools.get_node_profile, node_id=node)
        if "error" in prof:
            return prof["error"], called
        hist = call(tools.get_node_history, node_id=node)
        tel = call(tools.get_node_telemetry, node_id=node, days=30)
        v, s = prof["vulnerability"] or {}, hist["summary"]
        lines = [f"{node} serves {prof['node']['customers_served']} customers; score {v.get('score')} ({v.get('risk_tier')} risk), recommendation: {v.get('recommendation')}.",
                 f"- History: {s['outage_count']} outages, {s['call_count']} trouble calls, {s['repair_count']} repairs ({s['repeat_repairs']} repeats)",
                 f"- Last 30 days: peak utilization {tel['avg_peak_utilization_pct']}%, SNR {tel['avg_snr_db']} dB, uncorrectables {tel['avg_uncorrectable_cw_pct']}%"]
        for r in hist["repairs"][:3]:
            held = {1: "held", 0: "did not hold", None: "too recent to judge"}[r["fix_effective"]]
            lines.append(f"- {r['opened_ts'][:10]}: {r['root_cause_category']} -> {r['action_category']} ({held})")
        if hist["repairs"]:
            sim = call(tools.find_similar_repairs, symptom=hist["repairs"][0]["root_cause_category"].replace("_", " "), k=5)
            if sim["recommended_fix"]:
                lines.append(f"- Best track record for {sim['likely_root_cause']} on similar repairs: {sim['recommended_fix']}")
        return "\n".join(lines), called

    if any(w in q for w in ["symptom", "similar", "how was", "how to fix", "resolve", "technician", "seeing"]):
        sim = call(tools.find_similar_repairs, symptom=question, k=5)
        lines = [f"Likely root cause: {sim['likely_root_cause']}; fix with the best track record: {sim['recommended_fix']}."]
        for h in sim["similar_repairs"][:3]:
            held = {1: "held", 0: "did not hold", None: "too recent"}[h["fix_effective"]]
            lines.append(f"- {h['repair_id']} on {h['node_id']}: {h['action_taken']} ({held})")
        return "\n".join(lines), called

    rec = "split" if "split" in q else "fix" if " fix" in f" {q}" else ""
    rows = call(tools.list_vulnerable_nodes, region_id=region, recommendation=rec, top_n=5)
    if not rows:
        return "No nodes match that filter.", called
    total = sum(r["customers_at_risk"] for r in rows)
    head = f"Top {len(rows)} vulnerable nodes{' to ' + rec if rec else ''}{' in ' + region if region else ''}, covering {total} customers:"
    return head + "\n" + _fmt_nodes(rows), called


def ask(question: str, user_role: str = "customer_ops", con=None) -> dict:
    t0 = time.perf_counter()
    backend = llm_backend()
    if is_injection(question):
        answer, called = "Request blocked by input guardrails.", []
    elif backend == "bedrock":
        answer, called = _ask_bedrock(question)
    else:
        answer, called = _ask_offline(question)
    ms = int((time.perf_counter() - t0) * 1000)
    con = con or tools._con()
    con.execute("INSERT INTO agent_interaction VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), datetime.now().isoformat(sep=" ", timespec="seconds"), user_role,
                 question, json.dumps(called), answer, backend, ms))
    con.commit()
    return {"answer": answer, "tools_called": called, "backend": backend, "latency_ms": ms}
