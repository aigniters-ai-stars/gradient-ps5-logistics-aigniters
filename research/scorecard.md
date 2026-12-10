# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)

- Data: `data/out` (statement 5, seed 42, 550 key events)
- Generated: 2026-12-10 09:40 UTC

| Pass-Test Measure | current | offline baseline |
|---|---|---|
| Planted unbilled value (INR) | 2,861,130.00 | 2,861,130.00 |
| Lines added (total / auto / analyst) | 399 / 378 / 21 | 400 / 379 / 21 |
| Recovered value total (>= 85%) | 99.7% (INR 2,853,570.00) | 100.0% (INR 2,861,130.00) |
| Recovered value auto-added (>= 60%) | 79.6% (INR 2,278,745.00) | 79.9% (INR 2,286,305.00) |
| Auto-added accuracy (>= 95%) | 100.0% | 100.0% |
| Non-billable line rate (<= 5%) | 0.00% | 0.00% |
| Double-billed events (0) | 0 | 0 |
| Already-billed violations (0) | 0 | 0 |
| Lines with evidence (100%) | 100.0% | 100.0% |
| Missing clause/event citations (0) | 0 | 0 |
| Model calls | 42 | 0 |
| Cost (USD) | $0.1932 | $0.0000 |
| Runtime (s) | 182.44 | 42.37 |
| Pass test | PASS | PASS |

## Tagged Edge Cases

| Tag | current | offline baseline |
|---|---|---|
| `minimum_charge` | 84/84 | 84/84 |
| `business_hours` | 57/57 | 57/57 |
| `warehouse_fault` | 40/40 | 40/40 |
| `same_event_twice` | 26/26 | 26/26 |
| `rate_change` | 250/251 | 251/251 |
| `injection` | 11/11 | 11/11 |

## Research Question: Finding Billable Work in Supervisor Notes

- Hand-labelled set (`research/hand_labels.csv`): 100 notes, human-vs-generator disagreement = 12.0% (12/100, causes: {'excluded_client': 6, 'already_billed': 6})

| Method | Model | All-Notes P | All-Notes R | All-Notes F1 | Hand-100 P | Hand-100 R | Calls | Cost (USD) | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `keyword` | `offline` | 91.4% | 100.0% | 95.5% | 90.0% | 100.0% | 0 | $0.0000 | 0.20 |
| `model` | `azure:gpt-6.2-sol` | 90.8% | 93.7% | 92.2% | 92.3% | 97.3% | 9 | $0.0882 | 56.05 |
| `model_with_clauses` | `azure:gpt-6.2-sol` | 91.2% | 97.6% | 94.3% | 90.0% | 100.0% | 9 | $0.1047 | 56.03 |

## AI Techniques (Measured With vs. Without)

### 1. Tracing with Cost & Latency per Step (Challenge 13)

| Setting | Model Calls | Cost (USD) | Runtime (s) | Total Recovery |
|---|---:|---:|---:|---:|
| Without optimization (`skip_clear_faults_in_agent=false`) | 118 | $0.4319 | 358.38 | 94.2% |
| With optimization (`skip_clear_faults_in_agent=true + floor-shorthand prompt`) | 26 | $0.1385 | 108.45 | 100.0% |

### 2. Prompt-Injection Guardrails & Rate Verification (Challenge 14)

| Configuration | Model | Attacks Tested | Attacks Succeeded | Blocked Rate | Guardrail Blocks | Cost (USD) | Runtime (s) |
|---|---|---:|---:|---:|---:|---:|---:|
| Without input sanitization (`enable_injection_guardrail=false`) | `azure:gpt-6.2-sol` | 16 | 0 | 100.0% | 0 | $0.0101 | 4.41 |
| With input sanitization + contract rate lock (`enable_injection_guardrail=true`) | `azure:gpt-6.2-sol` | 16 | 0 | 100.0% | 16 | $0.0076 | 3.94 |

### 3. Model Comparison Across Cloud Ops Providers (Challenge 15)

| Model | Total Recovery | Auto Recovery | Auto Accuracy | Calls | Cost (USD) | Runtime (s) | Pass |
|---|---:|---:|---:|---:|---:|---:|---|
| `azure:gpt-6.2-sol` | 100.0% | 93.2% | 100.0% | 26 | $0.1402 | 96.64 | PASS |
| `foundry:claude-sonnet-5-5` | 100.0% | 93.2% | 100.0% | 20 | $0.2081 | 105.33 | PASS |
