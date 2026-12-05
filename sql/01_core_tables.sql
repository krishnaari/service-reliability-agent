-- =====================================================================
-- Service Reliability Agent: target cloud database, core model
-- Portable ANSI SQL: runs on PostgreSQL-compatible cloud databases and
-- on SQLite for local development and CI.
-- Grain and keys are documented on each table.
-- =====================================================================

-- ---------- Reference / dimension tables ----------

-- One row per operating region.
CREATE TABLE IF NOT EXISTS region (
    region_id        VARCHAR(16)  PRIMARY KEY,
    region_name      VARCHAR(64)  NOT NULL,
    market           VARCHAR(64)  NOT NULL
);

-- One row per hub / headend that feeds a group of nodes.
CREATE TABLE IF NOT EXISTS hub (
    hub_id           VARCHAR(16)  PRIMARY KEY,
    region_id        VARCHAR(16)  NOT NULL REFERENCES region(region_id),
    hub_name         VARCHAR(64)  NOT NULL
);

-- One row per access-network node (source: node and equipment inventory).
CREATE TABLE IF NOT EXISTS node (
    node_id              VARCHAR(16)  PRIMARY KEY,
    hub_id               VARCHAR(16)  NOT NULL REFERENCES hub(hub_id),
    node_type            VARCHAR(16)  NOT NULL CHECK (node_type IN ('HFC', 'FTTH', 'DAA')),
    install_date         DATE         NOT NULL,
    customers_served     INTEGER      NOT NULL CHECK (customers_served >= 0),
    business_customers   INTEGER      NOT NULL DEFAULT 0,
    latitude             DECIMAL(9,6),
    longitude            DECIMAL(9,6),
    status               VARCHAR(16)  NOT NULL DEFAULT 'active'
);

-- One row per piece of equipment installed at a node.
CREATE TABLE IF NOT EXISTS equipment (
    equipment_id     VARCHAR(20)  PRIMARY KEY,
    node_id          VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    equipment_type   VARCHAR(32)  NOT NULL,   -- optical_node, amplifier, power_supply, tap, rphy_device
    model            VARCHAR(32)  NOT NULL,
    vendor           VARCHAR(32)  NOT NULL,
    firmware_version VARCHAR(16),
    install_date     DATE         NOT NULL
);

-- ---------- Event / fact tables ----------

-- One row per service interruption (planned maintenance or unplanned hit).
CREATE TABLE IF NOT EXISTS service_interruption (
    interruption_id      VARCHAR(20)  PRIMARY KEY,
    node_id              VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    start_ts             TIMESTAMP    NOT NULL,
    end_ts               TIMESTAMP    NOT NULL,
    duration_min         INTEGER      NOT NULL CHECK (duration_min >= 0),
    customers_affected   INTEGER      NOT NULL,
    is_planned           SMALLINT     NOT NULL CHECK (is_planned IN (0, 1)),
    cause_code           VARCHAR(32)  NOT NULL
);

-- One row per declared outage (major, customer-impacting incident).
CREATE TABLE IF NOT EXISTS outage (
    outage_id            VARCHAR(20)  PRIMARY KEY,
    node_id              VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    start_ts             TIMESTAMP    NOT NULL,
    end_ts               TIMESTAMP    NOT NULL,
    duration_min         INTEGER      NOT NULL CHECK (duration_min >= 0),
    severity             VARCHAR(8)   NOT NULL CHECK (severity IN ('SEV1', 'SEV2', 'SEV3')),
    customers_affected   INTEGER      NOT NULL,
    root_cause_category  VARCHAR(32)  NOT NULL
);

-- One row per customer trouble / repair call routed to a node.
-- account_hash is a one-way hash; no customer PII is stored.
CREATE TABLE IF NOT EXISTS trouble_call (
    call_id          VARCHAR(20)  PRIMARY KEY,
    node_id          VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    account_hash     CHAR(16)     NOT NULL,
    call_ts          TIMESTAMP    NOT NULL,
    call_type        VARCHAR(16)  NOT NULL CHECK (call_type IN ('no_service', 'intermittent', 'slow_speed', 'video_tiling', 'voice_quality')),
    truck_roll       SMALLINT     NOT NULL CHECK (truck_roll IN (0, 1)),
    resolved_first_contact SMALLINT NOT NULL CHECK (resolved_first_contact IN (0, 1))
);

-- One row per field engineering repair ticket on a node or its equipment.
CREATE TABLE IF NOT EXISTS repair_log (
    repair_id            VARCHAR(20)  PRIMARY KEY,
    node_id              VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    equipment_id         VARCHAR(20)  REFERENCES equipment(equipment_id),
    technician_id        VARCHAR(12)  NOT NULL,
    opened_ts            TIMESTAMP    NOT NULL,
    closed_ts            TIMESTAMP    NOT NULL,
    symptom              VARCHAR(400) NOT NULL,
    diagnosis            VARCHAR(400) NOT NULL,
    root_cause_category  VARCHAR(32)  NOT NULL,
    action_category      VARCHAR(32)  NOT NULL,   -- replace_amplifier, clean_connectors, node_split, ...
    action_taken         VARCHAR(400) NOT NULL,
    parts_replaced       VARCHAR(200)
);

-- One row per node per day (source: network telemetry, aggregated daily).
CREATE TABLE IF NOT EXISTS node_telemetry_daily (
    node_id                 VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    metric_date             DATE         NOT NULL,
    peak_utilization_pct    DECIMAL(5,2) NOT NULL,
    avg_snr_db              DECIMAL(5,2) NOT NULL,
    uncorrectable_cw_pct    DECIMAL(6,3) NOT NULL,
    packet_loss_pct         DECIMAL(6,3) NOT NULL,
    power_alarm_count       INTEGER      NOT NULL,
    max_temperature_c       DECIMAL(5,2) NOT NULL,
    PRIMARY KEY (node_id, metric_date)
);

-- ---------- Agent output tables ----------

-- One row per node per scoring date: vulnerability score and recommended action.
CREATE TABLE IF NOT EXISTS node_vulnerability_score (
    node_id          VARCHAR(16)  NOT NULL REFERENCES node(node_id),
    as_of_date       DATE         NOT NULL,
    score            DECIMAL(6,2) NOT NULL,          -- 0 to 100
    risk_tier        VARCHAR(8)   NOT NULL CHECK (risk_tier IN ('high', 'medium', 'low')),
    recommendation   VARCHAR(8)   NOT NULL CHECK (recommendation IN ('split', 'fix', 'monitor')),
    customers_at_risk INTEGER     NOT NULL,
    drivers          VARCHAR(400) NOT NULL,          -- human-readable top drivers
    model_version    VARCHAR(16)  NOT NULL,
    PRIMARY KEY (node_id, as_of_date)
);

-- One row per agent request, for audit and observability.
CREATE TABLE IF NOT EXISTS agent_interaction (
    interaction_id   VARCHAR(36)  PRIMARY KEY,
    created_ts       TIMESTAMP    NOT NULL,
    user_role        VARCHAR(24)  NOT NULL,          -- customer_ops, technician, planning
    question         VARCHAR(1000) NOT NULL,
    tools_called     VARCHAR(400) NOT NULL,
    answer           TEXT         NOT NULL,
    backend          VARCHAR(16)  NOT NULL,
    latency_ms       INTEGER      NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_outage_node_ts   ON outage (node_id, start_ts);
CREATE INDEX IF NOT EXISTS ix_si_node_ts       ON service_interruption (node_id, start_ts);
CREATE INDEX IF NOT EXISTS ix_call_node_ts     ON trouble_call (node_id, call_ts);
CREATE INDEX IF NOT EXISTS ix_repair_node_ts   ON repair_log (node_id, opened_ts);
