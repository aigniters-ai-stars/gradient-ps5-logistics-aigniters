# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-06 15:42 UTC
- Note: no model configured (MODEL_PROVIDER unset): ran offline keyword baseline

| Pass-Test Measure | current |
|---|---|
| Planted unbilled value (INR) | 895,950.00 |
| Lines added (total / auto / analyst) | 356 / 354 / 2 |
| Recovered value total (>= 85%) | 85.6% (INR 767,275.00) |
| Recovered value auto-added (>= 60%) | 78.9% (INR 706,735.00) |
| Auto-added accuracy (>= 95%) | 100.0% |
| Non-billable line rate (<= 5%) | 0.00% |
| Double-billed events (0) | 0 |
| Already-billed violations (0) | 0 |
| Lines with evidence (100%) | 100.0% |
| Missing clause/event citations (0) | 0 |
| Model calls | 0 |
| Cost (USD) | $0.0000 |
| Runtime (s) | 16.29 |
| Pass test | PASS |

## Tagged Edge Cases

| Tag | current |
|---|---|
| `minimum_charge` | 65/65 |
| `business_hours` | 55/55 |
| `warehouse_fault` | 38/38 |
| `same_event_twice` | 8/8 |
| `rate_change` | 48/54 |
| `injection` | 4/5 |
