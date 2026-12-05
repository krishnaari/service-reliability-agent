# Architecture and design decisions

## Production deployment on AWS

| Layer | Service | Notes |
|---|---|---|
| Landing | Amazon S3 | One prefix per source system, partitioned by load date |
| Ingestion and data quality | Scheduled jobs | Validate, conform, and load into the cloud database; reject a batch if more than 2% of rows fail checks |
| Target store | Cloud database (PostgreSQL-compatible) | Core model, scores, embeddings, eval store and audit, all in one place |
| Embeddings | Amazon Bedrock (Titan Text Embeddings) | Repair-log symptom and diagnosis text, refreshed as repairs close |
| Reasoning | Amazon Bedrock (foundation model) | Called through LangChain `ChatBedrockConverse`; temperature 0 |
| Agent runtime | Containerized service behind an internal API | LangChain `create_agent` with read-only tools |
| Identity and access | IAM roles per component | The agent role can read only the serving tables and views |
| Observability | CloudWatch metrics and logs, `agent_interaction` table | Latency, tool usage and answers for every request |
| Evaluation | CI on every change, plus a nightly job | Results written per node to `eval_result`; build fails under threshold |

## Decisions

### ADR-1: One combined target database
**Context.** Six source systems with different keys and refresh rates.
**Decision.** Conform every source to `node_id` and load it into one cloud database. The agent and dashboards then read one consistent model.
**Consequence.** Node-level joins are simple, and the eval store sits next to the data it evaluates.

### ADR-2: Deterministic scoring, LLM for explanation
**Context.** Operations needs to trust and audit why a node was flagged.
**Decision.** Compute the score and the fix / split / monitor call in code, with documented weights and thresholds. The LLM explains and combines tool results.
**Consequence.** Recommendations can be reproduced and tuned, and there are no invented numbers.

### ADR-3: Fix versus split
- **Split** when peak utilization stays at or above 80% on a node serving at least 400 customers, and plant health is good. The problem is capacity, not equipment.
- **Fix** when SNR is below 32 dB, uncorrectable codewords are at or above 0.8%, power alarms average at least 0.8 a day, or the node has repeat repairs.
- **Monitor** otherwise.

### ADR-4: Evals from repair logs, stored by node
**Context.** Hand-labeled test sets go stale, and field engineering already records the ground truth.
**Decision.** Build eval cases from repair logs in a holdout window after each scoring date. Store every result with its `node_id`.
**Consequence.** Evals refresh themselves as repairs close, and each node keeps a record of how the agent and past fixes performed on it.

### ADR-5: Read-only tools and audit
The agent cannot write, dispatch or change anything. Tools use parameterized SQL with bounded limits. Inputs pass an injection screen, and every request is logged with the tools it called.

## Scaling notes
- Pre-aggregate telemetry to daily grain, and keep raw telemetry in the landing zone.
- Re-score nightly. For storm events, re-score hourly for the affected hubs.
- Use hybrid retrieval (vector plus keyword) for repair logs, because technicians' notes mix jargon and part numbers.
