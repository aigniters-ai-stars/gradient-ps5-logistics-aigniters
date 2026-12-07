# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-07 16:51 UTC
- Note: no model configured (MODEL_PROVIDER unset): ran offline keyword baseline

| Pass-Test Measure | current |
|---|---|
| Planted unbilled value (INR) | 877,610.00 |
| Lines added (total / auto / analyst) | 354 / 353 / 1 |
| Recovered value total (>= 85%) | 80.5% (INR 706,885.00) |
| Recovered value auto-added (>= 60%) | 77.2% (INR 677,740.00) |
| Auto-added accuracy (>= 95%) | 100.0% |
| Non-billable line rate (<= 5%) | 0.00% |
| Double-billed events (0) | 0 |
| Already-billed violations (0) | 0 |
| Lines with evidence (100%) | 100.0% |
| Missing clause/event citations (0) | 0 |
| Model calls | 0 |
| Cost (USD) | $0.0000 |
| Runtime (s) | 13.44 |
| Pass test | FAIL |

## Tagged Edge Cases

| Tag | current |
|---|---|
| `minimum_charge` | 51/51 |
| `business_hours` | 55/55 |
| `warehouse_fault` | 40/40 |
| `same_event_twice` | 8/8 |
| `rate_change` | 63/71 |
| `injection` | 5/7 |
