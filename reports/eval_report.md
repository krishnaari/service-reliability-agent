# Eval report

Backend: `offline` · model version `vuln-v1.2` · 307 node-level results recorded

| Metric | Score | Threshold | Pass |
|---|---|---|---|
| root_cause_hit_at_3 | 98% | 80% | yes |
| root_cause_accuracy | 98% | 70% | yes |
| fix_hit_at_3 | 91% | 70% | yes |
| recommendation_correct | 83% | 75% | yes |
| split_recall | 100% | 70% | yes |
| fix_recall | 100% | 70% | yes |
| precision_at_20 | 60% | 50% | yes |
| answer_grounded | 100% | 100% | yes |

Incident base rate across all nodes in the holdout: 31% (precision@20 lift: 2.0x).

## Nodes with the most eval misses

| Node | Metric | Cases | Avg |
|---|---|---|---|
| N0012 | recommendation_correct | 1 | 0.0 |
| N0013 | recommendation_correct | 1 | 0.0 |
| N0019 | recommendation_correct | 1 | 0.0 |
| N0021 | recommendation_correct | 1 | 0.0 |
| N0024 | root_cause_accuracy | 1 | 0.0 |
| N0024 | root_cause_hit_at_3 | 1 | 0.0 |
| N0027 | recommendation_correct | 1 | 0.0 |
| N0028 | recommendation_correct | 1 | 0.0 |
