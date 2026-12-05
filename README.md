# Service Reliability Agent

**An AI agent that helps a telecom operator fix network problems before customers feel them.**

Broadband access networks are made up of thousands of nodes, each serving hundreds of homes and businesses. Reliability data about those nodes is spread across separate systems: service interruptions, declared outages, customer trouble and repair calls, field engineering repair logs, node and equipment inventory, and network telemetry. Teams usually find out a node is failing only after customers start calling, and technicians arrive on site without the node's repair history or any record of what fixed the same problem elsewhere. The Service Reliability Agent brings all of these sources into one cloud database and scores every node for vulnerability, weighting the risk by how many customers it serves. It then answers questions in plain language through a LangChain agent running on AWS Bedrock. **Customer operations** see which nodes put the most customers at risk and can act proactively. **Network planning** gets a clear call on whether a vulnerable node needs a *fix* or a *node split*. **Field technicians** get the node's history of frequent issues and the resolutions that actually held for similar problems. Evals built from repair logs are recorded at node level, so each fix and each recommendation becomes a reference for the next visit.

> This is a reference implementation built on **synthetic data**. It reflects the architecture of a production agent I designed and delivered, without any employer code, data or system names.

---

## Architecture

```mermaid
flowchart LR
  subgraph SRC["Source systems"]
    direction TB
    S1["Service interruptions"]
    S2["Outages"]
    S3["Trouble / repair calls"]
    S4["Field engineering repair logs"]
    S5["Node & equipment inventory"]
    S6["Network telemetry"]
  end

  subgraph ING["Ingestion, quality & scoring"]
    direction TB
    I1["Landing zone<br/>Amazon S3"]
    I2["Validate · conform · load"]
    M["Vulnerability scoring<br/>fix / split / monitor"]
    E["Evals from repair logs<br/>retrieval · recommendation<br/>backtest · groundedness"]
    I1 --> I2
  end

  subgraph DB["Cloud database · combined target"]
    direction TB
    D1[("Core model<br/>nodes · equipment · outages<br/>interruptions · calls<br/>repair logs · telemetry")]
    D2[("Vulnerability scores")]
    D3[("Repair-log embeddings")]
    D4[("Eval store · fix outcomes<br/>by node")]
  end

  subgraph AI["Agent layer on AWS"]
    direction TB
    G["Guardrails<br/>input screen · read-only tools"]
    A["LangChain agent<br/>tool calling"]
    B["AWS Bedrock<br/>foundation model · Titan embeddings"]
    O["Observability<br/>CloudWatch · audit log"]
    G --> A
    A <--> B
    A --> O
  end

  subgraph USERS["Users"]
    direction TB
    U1["Customer operations"]
    U2["Network planning"]
    U3["Field technicians"]
  end

  SRC --> I1
  I2 --> D1
  M --> D2
  E --> D4
  D1 -.-> M
  D1 -.-> E
  DB == "read-only tools" ==> A
  USERS <--> G
```

**How a request flows**

1. A user asks a question, for example *"Which nodes in the East region need a split?"* or *"Seeing low SNR and drops after rain on N0083. What fixed this before?"*
2. Guardrails screen the input for prompt injection. Every tool is read-only and uses parameterized SQL, so the model never writes SQL.
3. The LangChain agent on Bedrock picks tools: vulnerable-node lists, node profile, node history, telemetry, similar past repairs, and fix effectiveness.
4. The answer cites node IDs, scores and customer counts exactly as the tools return them. Each request is written to `agent_interaction` for audit.
5. Evals run on every change and nightly. Results are stored per node in the eval store and gate releases in CI.

## What it does

| Capability | Who it helps | How |
|---|---|---|
| **Proactive risk ranking** | Customer operations | Scores every node 0 to 100 as failure likelihood times customer impact (business customers count double), so the nodes that would affect the most customers rise to the top |
| **Fix or split call** | Network planning | Explicit, auditable rules. Sustained high utilization on a large, otherwise healthy node means **split**. Low SNR, uncorrectable codewords, power alarms or repeat repairs mean **fix**. Everything else is **monitor** |
| **Frequent-offender tracking** | Planning, technicians | `v_node_issue_history` rolls outages, interruptions, calls, truck rolls, repairs and repeat repairs up to each node |
| **Similar-issue resolution** | Field technicians | Searches past repair logs by symptom and returns the likely root cause and the fix with the best track record |
| **Fix effectiveness** | Technicians, engineering | A fix "held" when the node had no repeat repair for the same cause within 30 days. `v_fix_effectiveness` shows which actions actually work |

## Evals, captured at node level

Evals are built from **field repair logs**, the ground truth of what was really wrong and what really fixed it. Repairs before the scoring date are history. Repairs in the following 30-day holdout become eval cases.

| Eval | Question it answers | Metric |
|---|---|---|
| Similar-fix retrieval | Given only the technician's symptom, does the agent surface past repairs with the true root cause and the fix that was applied? | `root_cause_hit_at_3`, `root_cause_accuracy`, `fix_hit_at_3` |
| Node recommendation | Did the fix / split / monitor call match the work field engineering later had to do on that node? | `recommendation_correct`, `split_recall`, `fix_recall` |
| Vulnerability backtest | Did the top-20 nodes go on to have outages or plant repairs? | `precision_at_20`, with lift over the base rate |
| Answer groundedness | Does every node in an agent answer exist in the tool output? | `answer_grounded` |

Every result is written to `eval_result` **with its `node_id`**. `v_node_eval_scorecard` shows how the agent has performed on each node across runs, and `fix_outcome` records whether each repair held. Technicians and planners can look up a node's track record before they act. CI fails the build if any metric drops below its threshold.

Latest offline run ([full report](reports/eval_report.md)):

| Metric | Score | Threshold |
|---|---|---|
| root_cause_hit_at_3 | 98% | 80% |
| root_cause_accuracy | 98% | 70% |
| fix_hit_at_3 | 91% | 70% |
| recommendation_correct | 83% | 75% |
| split_recall / fix_recall | 100% / 100% | 70% |
| precision_at_20 | 60% (2.0x lift over 31% base rate) | 50% |
| answer_grounded | 100% | 100% |

*The synthetic repair text is templated, so retrieval scores here run higher than on real field notes. The harness, metrics and gate are the part that carries over.*

## Target data model

All sources land in one combined target **cloud database**. The DDL in [`sql/`](sql) is portable ANSI SQL. It runs on PostgreSQL-compatible cloud databases, and on SQLite for local development and CI.

```mermaid
erDiagram
  REGION ||--o{ HUB : has
  HUB ||--o{ NODE : feeds
  NODE ||--o{ EQUIPMENT : contains
  NODE ||--o{ SERVICE_INTERRUPTION : has
  NODE ||--o{ OUTAGE : has
  NODE ||--o{ TROUBLE_CALL : receives
  NODE ||--o{ REPAIR_LOG : repaired_by
  EQUIPMENT ||--o{ REPAIR_LOG : involves
  NODE ||--o{ NODE_TELEMETRY_DAILY : reports
  NODE ||--o{ NODE_VULNERABILITY_SCORE : scored
  REPAIR_LOG ||--|| FIX_OUTCOME : evaluated
  REPAIR_LOG ||--o{ EVAL_CASE : sources
  EVAL_RUN ||--o{ EVAL_RESULT : produces
  NODE ||--o{ EVAL_RESULT : tracked_at
```

| Table | Grain | Source |
|---|---|---|
| `region`, `hub` | One row per region / headend | Inventory |
| `node` | One row per access node: type, install date, customers and business customers served, location | Node inventory |
| `equipment` | One row per device at a node: optical node, amplifier, power supply | Equipment inventory |
| `service_interruption` | One row per planned or unplanned interruption | Interruption feed |
| `outage` | One row per declared outage: severity, duration, customers affected, root cause | Outage management |
| `trouble_call` | One row per customer trouble call: type, truck roll, first-contact resolution. Accounts are hashed, with no PII | Call center |
| `repair_log` | One row per field repair: symptom, diagnosis, root cause, action, parts | Field engineering |
| `node_telemetry_daily` | One row per node per day: peak utilization, SNR, uncorrectables, packet loss, power alarms, temperature | Network telemetry |
| `node_vulnerability_score` | One row per node per scoring date: score, tier, recommendation, drivers | Agent |
| `fix_outcome` | One row per repair: did the fix hold for 30 days | Derived from repair logs |
| `eval_case`, `eval_run`, `eval_result` | Eval store, keyed by node | Evals |
| `agent_interaction` | One row per agent request: role, tools called, answer, latency | Agent audit |

Serving views: `v_node_issue_history`, `v_fix_effectiveness`, `v_node_eval_scorecard`.

## Quick start

```bash
git clone https://github.com/krishnaari/service-reliability-agent.git
cd service-reliability-agent
pip install -e ".[dev]"

sra init        # generate synthetic sources, load the database, score all nodes
sra eval        # run node-level evals and the quality gate
pytest -q       # unit tests

sra ask "Which nodes put the most customers at risk?"
sra ask "Which nodes need a split?" --role planning
sra ask "Show history for N0083" --role technician
sra ask "Seeing intermittent drops and low SNR after rain, how was this fixed before?" --role technician
```

By default, the agent runs with a deterministic **offline planner** that calls the same tools, so it works without an AWS account. To use a **foundation model on AWS Bedrock** through LangChain:

```bash
export SRA_LLM_BACKEND=bedrock
export AWS_REGION=us-east-1
export BEDROCK_MODEL_ID=<your Bedrock model or inference profile id>
sra ask "Which nodes in the West region need a fix?"
```

Example output:

```
Top 5 vulnerable nodes to split, covering 3611 customers:
- N0041 (R-EAST): score 68.79, 734 customers, split because peak utilization 88%; 1 repeat repairs in 60 days; 1 outages in 60 days
- N0037 (R-SOUTH): score 64.94, 769 customers, split because peak utilization 88%; 1 repeat repairs in 60 days; 1 outages in 60 days
...
[tools: list_vulnerable_nodes | backend: offline | 8 ms]
```

## Repository layout

```
service-reliability-agent/
├── sql/
│   ├── 01_core_tables.sql      # target cloud database: dimensions, facts, agent outputs
│   ├── 02_eval_tables.sql      # eval store and fix outcomes, keyed by node
│   └── 03_views.sql            # node issue history, fix effectiveness, eval scorecard
├── src/sra/
│   ├── synth.py                # synthetic extracts for all six source systems
│   ├── ingest.py               # validate, load, and derive fix outcomes
│   ├── scoring.py              # vulnerability score and fix / split / monitor rules
│   ├── retrieval.py            # similar-issue search over repair logs
│   ├── tools.py                # read-only LangChain tools
│   ├── agent.py                # LangChain create_agent on Bedrock + offline planner
│   ├── guardrails.py           # input screening
│   ├── evals/
│   │   ├── build_cases.py      # eval cases from holdout repair logs
│   │   └── run.py              # metrics, node-level results, CI gate, report
│   └── cli.py                  # sra init | score | ask | eval
├── tests/                      # pytest
├── reports/eval_report.md      # latest eval report
├── docs/architecture.md        # design decisions and production deployment
└── .github/workflows/ci.yml    # tests + eval gate on every push
```

## Design decisions

1. **Score in code, explain with the LLM.** The vulnerability score and the fix or split rules are deterministic and auditable. The model never makes up a number; it explains and connects what the tools return.
2. **Read-only, parameterized tools.** The agent has no write access and never generates SQL. Every request is audited.
3. **Repair logs are the ground truth.** Evals come from what field engineering actually found and did, not from hand-labeled examples, and they refresh as new repairs close.
4. **Evals live with the data, by node.** Storing results per node turns evaluation into an operational asset: a node's eval history is part of its history.
5. **Impact-weighted risk.** Two nodes with the same failure likelihood are not equal. The one serving 800 customers comes first.

More in [docs/architecture.md](docs/architecture.md). A static image of the diagram is in [docs/architecture.svg](docs/architecture.svg).

## Tech stack

AWS Bedrock (foundation models, Titan embeddings) · LangChain · Python · SQL (PostgreSQL-compatible cloud database) · BM25 / vector retrieval · pytest · GitHub Actions

---

Built by [Krishna Ari](https://krishnaari.github.io/KrishnaAri/), AI Architect.
