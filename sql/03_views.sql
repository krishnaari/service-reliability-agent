-- =====================================================================
-- Serving views used by the agent tools and dashboards.
-- =====================================================================

-- Lifetime issue history per node: the "frequent offender" view.
DROP VIEW IF EXISTS v_node_issue_history;
CREATE VIEW v_node_issue_history AS
SELECT
    n.node_id,
    h.region_id,
    n.customers_served,
    COALESCE(o.outage_count, 0)            AS outage_count,
    COALESCE(o.customer_minutes_lost, 0)   AS customer_minutes_lost,
    COALESCE(s.interruption_count, 0)      AS interruption_count,
    COALESCE(c.call_count, 0)              AS call_count,
    COALESCE(c.truck_rolls, 0)             AS truck_rolls,
    COALESCE(r.repair_count, 0)            AS repair_count,
    COALESCE(f.repeat_repairs, 0)          AS repeat_repairs,
    o.last_outage_ts,
    r.last_repair_ts
FROM node n
JOIN hub h ON h.hub_id = n.hub_id
LEFT JOIN (SELECT node_id, COUNT(*) AS outage_count,
                  SUM(duration_min * customers_affected) AS customer_minutes_lost,
                  MAX(start_ts) AS last_outage_ts
           FROM outage GROUP BY node_id) o ON o.node_id = n.node_id
LEFT JOIN (SELECT node_id, COUNT(*) AS interruption_count
           FROM service_interruption WHERE is_planned = 0 GROUP BY node_id) s ON s.node_id = n.node_id
LEFT JOIN (SELECT node_id, COUNT(*) AS call_count, SUM(truck_roll) AS truck_rolls
           FROM trouble_call GROUP BY node_id) c ON c.node_id = n.node_id
LEFT JOIN (SELECT node_id, COUNT(*) AS repair_count, MAX(opened_ts) AS last_repair_ts
           FROM repair_log GROUP BY node_id) r ON r.node_id = n.node_id
LEFT JOIN (SELECT node_id, SUM(repeat_within_30d) AS repeat_repairs
           FROM fix_outcome GROUP BY node_id) f ON f.node_id = n.node_id;

-- Which fixes actually hold, by root cause and action. Technicians use this
-- to pick the fix with the best track record for a similar issue.
DROP VIEW IF EXISTS v_fix_effectiveness;
CREATE VIEW v_fix_effectiveness AS
SELECT root_cause_category,
       action_category,
       COUNT(*)                         AS repairs,
       SUM(fix_effective)               AS held,
       ROUND(1.0 * SUM(fix_effective) / COUNT(*), 3) AS effectiveness_rate
FROM fix_outcome
GROUP BY root_cause_category, action_category;

-- Node-level eval scorecard across all runs.
DROP VIEW IF EXISTS v_node_eval_scorecard;
CREATE VIEW v_node_eval_scorecard AS
SELECT node_id,
       metric,
       COUNT(*)                 AS cases,
       ROUND(AVG(value), 3)     AS avg_value
FROM eval_result
GROUP BY node_id, metric;
