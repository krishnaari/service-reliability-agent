"""Input guardrails applied before any model call."""
from __future__ import annotations

import re

INJECTION = [r"ignore (all|any|previous|prior) (instructions|rules)", r"you are now", r"system prompt",
             r"disregard .*(policy|instructions)", r"(drop|delete|truncate) table"]
NODE_ID = re.compile(r"\bN\d{4}\b")


def is_injection(text: str) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in INJECTION)


def extract_node_ids(text: str) -> list[str]:
    return NODE_ID.findall(text.upper())
