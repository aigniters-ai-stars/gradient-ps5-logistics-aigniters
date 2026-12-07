# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-07 17:27 UTC
- Note: no model configured (MODEL_PROVIDER unset): ran offline keyword baseline

| Pass-Test Measure | current |
|---|---|
| Planted unbilled value (INR) | 2,852,210.00 |
| Lines added (total / auto / analyst) | 400 / 379 / 21 |
| Recovered value total (>= 85%) | 100.0% (INR 2,852,210.00) |
| Recovered value auto-added (>= 60%) | 79.9% (INR 2,278,555.00) |
| Auto-added accuracy (>= 95%) | 100.0% |
| Non-billable line rate (<= 5%) | 0.00% |
| Double-billed events (0) | 0 |
| Already-billed violations (0) | 0 |
| Lines with evidence (100%) | 100.0% |
| Missing clause/event citations (0) | 0 |
| Model calls | 0 |
| Cost (USD) | $0.0000 |
| Runtime (s) | 13.52 |
| Pass test | PASS |

## Tagged Edge Cases

| Tag | current |
|---|---|
| `minimum_charge` | 80/80 |
| `business_hours` | 60/60 |
| `warehouse_fault` | 40/40 |
| `same_event_twice` | 26/26 |
| `rate_change` | 234/234 |
| `injection` | 11/11 |
