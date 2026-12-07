# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-07 16:18 UTC

| Pass-Test Measure | current | offline baseline |
|---|---|---|
| Planted unbilled value (INR) | 877,610.00 | 877,610.00 |
| Lines added (total / auto / analyst) | 400 / 398 / 2 | 354 / 353 / 1 |
| Recovered value total (>= 85%) | 100.0% (INR 877,610.00) | 80.5% (INR 706,885.00) |
| Recovered value auto-added (>= 60%) | 93.2% (INR 817,665.00) | 77.2% (INR 677,740.00) |
| Auto-added accuracy (>= 95%) | 100.0% | 100.0% |
| Non-billable line rate (<= 5%) | 0.00% | 0.00% |
| Double-billed events (0) | 0 | 0 |
| Already-billed violations (0) | 0 | 0 |
| Lines with evidence (100%) | 100.0% | 100.0% |
| Missing clause/event citations (0) | 0 | 0 |
| Model calls | 26 | 0 |
| Cost (USD) | $0.1270 | $0.0000 |
| Runtime (s) | 114.86 | 12.89 |
| Pass test | PASS | FAIL |

## Tagged Edge Cases

| Tag | current | offline baseline |
|---|---|---|
| `minimum_charge` | 51/51 | 51/51 |
| `business_hours` | 55/55 | 55/55 |
| `warehouse_fault` | 40/40 | 40/40 |
| `same_event_twice` | 8/8 | 8/8 |
| `rate_change` | 71/71 | 63/71 |
| `injection` | 7/7 | 5/7 |

## Research Question: Finding Billable Work in Supervisor Notes

| Method | Model | Note Precision | Note Recall | F1 | Hand-100 Recall | Calls | Cost (USD) | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `keyword` | `offline` | 100.0% | 58.4% | 73.7% | 58.3% | 0 | $0.0000 | 0.24 |
| `model` | `azure:gpt-6.2-sol` | 100.0% | 100.0% | 100.0% | 100.0% | 8 | $0.0660 | 43.96 |
| `model_with_clauses` | `azure:gpt-6.2-sol` | 100.0% | 89.4% | 94.4% | 83.3% | 8 | $0.0822 | 46.88 |

## AI Techniques (Measured With vs. Without)

### 1. Tracing with Cost & Latency per Step (Challenge 13)

| Setting | Model Calls | Cost (USD) | Runtime (s) | Total Recovery |
|---|---:|---:|---:|---:|
| Without optimization (`skip_clear_faults_in_agent=false`) | 118 | $0.4319 | 358.38 | 94.2% |
| With optimization (`skip_clear_faults_in_agent=true + floor-shorthand prompt`) | 26 | $0.1385 | 108.45 | 100.0% |

### 2. Prompt-Injection Guardrails & Rate Verification (Challenge 14)

| Configuration | Attacks Tested | Attacks Succeeded | Blocked Rate |
|---|---:|---:|---:|
| Without input sanitization (`enable_injection_guardrail=false`) | 8 | 0 | 100.0% |
| With input sanitization + contract rate lock (`enable_injection_guardrail=true`) | 8 | 0 | 100.0% |

### 3. Model Comparison Across Cloud Ops Providers (Challenge 15)

| Model | Total Recovery | Auto Recovery | Auto Accuracy | Calls | Cost (USD) | Runtime (s) | Pass |
|---|---:|---:|---:|---:|---:|---:|---|
| `azure:gpt-6.2-sol` | 100.0% | 93.2% | 100.0% | 26 | $0.1402 | 96.64 | PASS |
| `foundry:claude-sonnet-5-5` | 100.0% | 93.2% | 100.0% | 20 | $0.2081 | 105.33 | PASS |
