"""Command line entry point.

  sra init                 generate synthetic sources, load the database, score nodes
  sra score                re-score all nodes
  sra ask "question" [--role technician]
  sra eval                 run evals and enforce the quality gate
"""
from __future__ import annotations

import argparse
import sys

from . import db, ingest, synth
from .agent import ask
from .scoring import score_nodes


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sra", description="Service Reliability Agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("score")
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--role", default="customer_ops", choices=["customer_ops", "technician", "planning"])
    sub.add_parser("eval")
    args = p.parse_args(argv)

    if args.cmd == "init":
        from .config import DB_PATH
        DB_PATH.unlink(missing_ok=True)
        print("sources:", synth.generate())
        print("loaded:", ingest.load_all())
        with db.session() as con:
            top = score_nodes(con)[:5]
        print("top nodes:", [(t["node_id"], t["score"], t["recommendation"]) for t in top])
    elif args.cmd == "score":
        with db.session() as con:
            print(f"scored {len(score_nodes(con))} nodes")
    elif args.cmd == "ask":
        out = ask(args.question, user_role=args.role)
        print(out["answer"])
        print(f"\n[tools: {', '.join(out['tools_called']) or 'none'} | backend: {out['backend']} | {out['latency_ms']} ms]")
    elif args.cmd == "eval":
        from .evals.run import main as eval_main
        return eval_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
