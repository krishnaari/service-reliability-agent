"""Similar-issue retrieval over field repair logs.

Each repair log is indexed as symptom + diagnosis. Given a new symptom, the
retriever returns past repairs with what was done and whether the fix held.
Locally this is BM25; in production the same interface sits on vector
embeddings (Amazon Titan / Cohere on Bedrock) in the cloud database with a
keyword leg for hybrid search.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from . import db

TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "and", "on", "of", "in", "to", "a", "at", "no", "for", "after", "is", "past", "one"}


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@dataclass
class RepairHit:
    repair_id: str
    node_id: str
    opened_ts: str
    symptom: str
    root_cause_category: str
    action_category: str
    action_taken: str
    fix_effective: int | None
    score: float


class RepairRetriever:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.bm25 = BM25Okapi([tokenize(f"{r['symptom']} {r['diagnosis']}") for r in rows]) if rows else None

    @classmethod
    def from_db(cls, con, before_ts: str | None = None) -> "RepairRetriever":
        sql = """SELECT r.*, f.fix_effective FROM repair_log r
                 LEFT JOIN fix_outcome f ON f.repair_id = r.repair_id"""
        params: tuple = ()
        if before_ts:
            sql += " WHERE r.opened_ts < ?"
            params = (before_ts,)
        return cls(db.query(con, sql, params))

    def search(self, text: str, k: int = 5, exclude_repair: str | None = None) -> list[RepairHit]:
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(tokenize(text))
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        hits = []
        for i in ranked:
            r = self.rows[i]
            if scores[i] <= 0 or r["repair_id"] == exclude_repair:
                continue
            hits.append(RepairHit(r["repair_id"], r["node_id"], r["opened_ts"], r["symptom"],
                                  r["root_cause_category"], r["action_category"], r["action_taken"],
                                  r.get("fix_effective"), round(float(scores[i]), 3)))
            if len(hits) == k:
                break
        return hits


def predict_root_cause(hits: list[RepairHit]) -> str | None:
    """Score-weighted vote over the retrieved repairs."""
    votes: dict[str, float] = {}
    for h in hits:
        votes[h.root_cause_category] = votes.get(h.root_cause_category, 0) + h.score
    return max(votes, key=votes.get) if votes else None


def best_fix(hits: list[RepairHit], root_cause: str) -> str | None:
    """Among similar repairs with this root cause, prefer the action whose fixes held most often."""
    stats: dict[str, list[int]] = {}
    for h in hits:
        if h.root_cause_category == root_cause:
            held = 1 if h.fix_effective is None else h.fix_effective
            stats.setdefault(h.action_category, []).append(held)
    if not stats:
        return None
    return max(stats, key=lambda a: (sum(stats[a]) / len(stats[a]), len(stats[a])))
