"""Central configuration. Everything is overridable with environment variables."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "sql"
RAW_DIR = Path(os.getenv("SRA_RAW_DIR", ROOT / "data" / "raw"))

# Local dev and CI use SQLite. In production point this at the cloud database
# (any PostgreSQL-compatible endpoint) with a DB-API driver.
DB_PATH = Path(os.getenv("SRA_DB_PATH", ROOT / "data" / "service_reliability.db"))

# Synthetic timeline: 60 days of history, then a 30-day holdout window for evals.
START_DATE = date(2026, 8, 1)
HISTORY_DAYS = 60
HOLDOUT_DAYS = 30

MODEL_VERSION = "vuln-v1.2"

# LLM settings (AWS Bedrock through LangChain).
BEDROCK_MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "")  # set to your Bedrock model or inference profile id
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")


def llm_backend() -> str:
    """'bedrock' when explicitly enabled, otherwise the deterministic offline planner."""
    return os.getenv("SRA_LLM_BACKEND", "offline")
