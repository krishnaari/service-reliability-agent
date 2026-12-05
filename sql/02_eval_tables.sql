-- =====================================================================
-- Evaluation store. Evals are built from field repair logs and recorded
-- at node level, so planners and technicians can look back at how the
-- agent and past fixes performed on a specific node.
-- =====================================================================

-- One row per eval case, derived from repair logs (repair_id is null for
-- node-level cases where field engineering logged no repair in the window).
CREATE TABLE IF NOT EXISTS eval_case (
    case_id              VARCHAR(24)  PRIMARY KEY,
    node_id              VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    repair_id            VARCHAR(20)  REFERENCES repair_log(repair_id),
    eval_type            VARCHAR(24)  NOT NULL,   -- similar_fix_retrieval, node_recommendation
    query_text           VARCHAR(800) NOT NULL,   -- what the agent sees (symptom + diagnosis)
    expected_root_cause  VARCHAR(32),
    expected_action      VARCHAR(32),
    case_date            DATE         NOT NULL
);

-- One row per eval run (CI run, nightly run, or model change).
CREATE TABLE IF NOT EXISTS eval_run (
    run_id           VARCHAR(36)  PRIMARY KEY,
    started_ts       TIMESTAMP    NOT NULL,
    backend          VARCHAR(16)  NOT NULL,       -- offline, bedrock
    model_id         VARCHAR(80),
    model_version    VARCHAR(16)  NOT NULL,
    passed_gate      SMALLINT     NOT NULL
);

-- One row per run, case and metric.
CREATE TABLE IF NOT EXISTS eval_result (
    run_id       VARCHAR(36)  NOT NULL REFERENCES eval_run(run_id),
    case_id      VARCHAR(24)  NOT NULL,
    node_id      VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    metric       VARCHAR(32)  NOT NULL,
    value        DECIMAL(8,4) NOT NULL,
    detail       VARCHAR(400),
    PRIMARY KEY (run_id, case_id, metric)
);

-- One row per repair: did the fix hold? (no repeat repair on the node within 30 days)
CREATE TABLE IF NOT EXISTS fix_outcome (
    repair_id            VARCHAR(20)  PRIMARY KEY REFERENCES repair_log(repair_id),
    node_id              VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    action_category      VARCHAR(32)  NOT NULL,
    root_cause_category  VARCHAR(32)  NOT NULL,
    repeat_within_30d    SMALLINT     NOT NULL,
    fix_effective        SMALLINT     NOT NULL
);
