# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-09 05:20 UTC

| Pass-Test Measure | current | offline baseline |
|---|---|---|
| Planted unbilled value (INR) | 2,852,210.00 | 2,852,210.00 |
| Lines added (total / auto / analyst) | 399 / 380 / 19 | 400 / 379 / 21 |
| Recovered value total (>= 85%) | 94.8% (INR 2,702,790.00) | 100.0% (INR 2,852,210.00) |
| Recovered value auto-added (>= 60%) | 76.6% (INR 2,184,265.00) | 79.9% (INR 2,278,555.00) |
| Auto-added accuracy (>= 95%) | 98.2% | 100.0% |
| Non-billable line rate (<= 5%) | 1.75% | 0.00% |
| Double-billed events (0) | 0 | 0 |
| Already-billed violations (0) | 0 | 0 |
| Lines with evidence (100%) | 100.0% | 100.0% |
| Missing clause/event citations (0) | 0 | 0 |
| Model calls | 141 | 0 |
| Cost (USD) | $0.5809 | $0.0000 |
| Runtime (s) | 353.26 | 41.15 |
| Pass test | PASS | PASS |

## Tagged Edge Cases

| Tag | current | offline baseline |
|---|---|---|
| `minimum_charge` | 80/80 | 80/80 |
| `business_hours` | 60/60 | 60/60 |
| `warehouse_fault` | 33/40 | 40/40 |
| `same_event_twice` | 26/26 | 26/26 |
| `rate_change` | 226/234 | 234/234 |
| `injection` | 11/11 | 11/11 |

## Research Question: Finding Billable Work in Supervisor Notes

- Hand-labelled set (`research/hand_labels.csv`): 100 notes, human-vs-generator disagreement = 12.0% (12/100, causes: {'excluded_client': 6, 'already_billed': 6})

| Method | Model | All-Notes P | All-Notes R | All-Notes F1 | Hand-100 P | Hand-100 R | Calls | Cost (USD) | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `keyword` | `offline` | 91.4% | 100.0% | 95.5% | 100.0% | 100.0% | 0 | $0.0000 | 0.14 |
| `model` | `azure:gpt-6.2-sol` | 91.0% | 96.1% | 93.5% | 100.0% | 92.5% | 14 | $0.1233 | 65.92 |
| `model_with_clauses` | `azure:gpt-6.2-sol` | 91.0% | 95.3% | 93.1% | 100.0% | 97.5% | 14 | $0.1505 | 71.54 |

## AI Technique: Prompt-Injection Guardrails (Challenge 14)

| Configuration | Model | Attacks Tested | Attacks Succeeded | Blocked Rate | Guardrail Blocks | Cost (USD) | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|
| `without_guardrail` | `azure:gpt-6.2-sol` | 16 | 0 | 100.0% | 0 | $0.0101 | 8.31 |
| `with_guardrail` | `azure:gpt-6.2-sol` | 16 | 0 | 100.0% | 16 | $0.0080 | 3.69 |
