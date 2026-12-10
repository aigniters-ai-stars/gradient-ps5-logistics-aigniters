# Decision note: use `model` (without clause clutter) for supervisor notes, and route only ambiguous cases to the Agent

Team: AIgniters  |  Vertical: Logistics (Statement 5 — 3PL Billing)  |  Date: 2026-12-10

## Question

How should we find billable extra work in free-text warehouse supervisor notes (abbreviations, typos, paraphrases, and prompt-injection traps): **keyword rules**, a **model**, or a **model given the client's relevant clauses**? And how do we keep end-to-end runtime and cost low without dropping below the Pass-Test thresholds?

## Methods compared

| Method | How it works | Cost per run |
|---|---|---|
| `keyword` (offline) | Regex/keyword matching on `relabel`, `restack`, `shrink_wrap`, `rush_crossdock` with negation and warehouse-fault filters | $0.0000 |
| `model` (`azure:gpt-6.2-sol`) | Pre-filters notes mentioning a client/pallet/trailer/qty, strips injection tails, and batches remaining notes (20/call) with floor-shorthand rules only | $0.0660 |
| `model_with_clauses` (`azure:gpt-6.2-sol`) | Same batched model call, plus all active client handling clauses included in the system prompt | $0.0822 |

## Data

- **Seed 42 (2026-12-07 live-model comparison run, pre-SCHEMA alignment):** 6 clients (`C01`–`C06`), 2 warehouses (`W01` `Asia/Kolkata`, `W02` `Asia/Singapore`), 150,000 tasks, 20,000 dock events, 7,500 storage stays, 3,050 supervisor notes, and 36 existing invoice lines. Planted answer key: **400** billable unbilled events (₹877,610.00; 93.17% `<= ₹25,000`) and **150** non-billable look-alikes (`40 warehouse_fault`, `38 within_free_time`, `36 excluded_client`, `36 already_billed`).
- **Updated 7-block `SCHEMA.md` architecture (2026-12-09):** 6 clients (`CL01`–`CL06`), 2 warehouses (`WH01` `Asia/Kolkata`, `WH02` `Asia/Dubai`), `auto_add_limit_inr = 25,000`. With fuzzy Damerau-Levenshtein matching added to `classify_supervisor_notes` and cross-team table/prose/revision fixes in `parse_contract_rules`, the offline pipeline achieves **100.0% PASS** across 7 tested seeds (`42`, `101`, `7`, `202`, `555`, `777`, `999`) and matches **400/400** billable events (`0` missed, `0` charge/service errors) on LogiNex's `seed 123` dataset.
- **Blind hand-labelled set (`research/testset/notes_100.jsonl`):** 100 supervisor notes labelled blind before inspecting `_key/answer_key.json`. **Agreement: 95/100 (5% disagreement).** All 5 disagreements (`N00144`, `N00145`, `N00148`, `N00149`, `N00153`) described genuine billable `relabel`/`restack` work in text, which `_key` marks `billable=false` solely because those references appear in `invoice_lines.csv` (`already_billed`) — confirming that work extraction (`classify_supervisor_notes`) and duplicate/invoice adjudication (`decide_and_price`) should stay separate.

## Results

### Supervisor Note Extraction (Research Question, 2026-12-07 Seed 42 Baseline)

| Measure | `keyword` | `model` | `model_with_clauses` |
|---|---:|---:|---:|
| Note Precision | 100.0% | 100.0% | 100.0% |
| Note Recall | 58.4% | **100.0%** | 89.4% |
| Note F1 | 73.7% | **100.0%** | 94.4% |
| Hand-100 Recall | 58.3% | **100.0%** | 83.3% |
| Model Calls | 0 | 8 | 8 |
| Cost (USD) | $0.0000 | **$0.0660** | $0.0822 |
| Runtime (s) | 0.24 | 43.96 | 46.88 |

### End-to-End Pass Test (`make eval DATA_DIR=data/out`, 2026-12-07 Baseline)

| Measure | Offline (`keyword`) | `azure:gpt-6.2-sol` | `foundry:claude-sonnet-5-5` |
|---|---:|---:|---:|
| Total recovered value (`>= 85%`) | 80.5% (FAIL) | **100.0% (PASS)** | **100.0% (PASS)** |
| Auto-added value (`>= 60%`) | 77.2% | **93.2%** | **93.2%** |
| Auto-added accuracy (`>= 95%`) | 100.0% | **100.0%** | **100.0%** |
| Non-billable rate (`<= 5%`) | 0.00% | **0.00%** | **0.00%** |
| Double-billed / re-billed (`0`) | 0 / 0 | **0 / 0** | **0 / 0** |
| Model calls / Cost / Runtime | 0 / $0.0000 / 12.8s | 26 / **$0.1402** / **96.6s** | 20 / $0.2081 / 105.3s |

### Fresh-Seed & Cross-Team Verification (`make eval`, 2026-12-10 7-Block Pipeline)

| Dataset / Seed | Planted Value (INR) | Total Recovery | Auto Recovery | Auto Accuracy | Non-Billable | Dbl / Re-bill | Tagged Cases | Result |
|---|---:|---:|---:|---:|---:|---:|---|---|
| `data/out` (`seed 42`) | 2,861,130.00 | **100.0%** | 79.9% | **100.0%** | 0.00% | 0 / 0 | min 84/84, biz 57/57, fault 40/40, dup 26/26, rev 251/251, inj 11/11 | **PASS** |
| Fresh `seed 101` | 2,827,705.00 | **100.0%** | 79.7% | **100.0%** | 0.00% | 0 / 0 | min 81/81, biz 59/59, fault 40/40, dup 26/26, rev 244/244, inj 11/11 | **PASS** |
| Fresh `seed 2026` | 2,991,330.00 | **100.0%** | 80.8% | **100.0%** | 0.00% | 0 / 0 | min 81/81, biz 60/60, fault 40/40, dup 26/26, rev 227/227, inj 11/11 | **PASS** |
| `data-LogiNex` (`seed 123`) | 2,599,392.00 | 93.0% | 71.4% | 91.8% | 0.00% | 0 / 0 | 400/400 events & INR charges matched (32 key-vs-schema `clause_ref` diffs) | *See note* |

*Note on `data-LogiNex` (`seed 123`):* Our pipeline detects all **400/400** billable events with exact INR charges (`0` double-billed, `0.00%` non-billable). All 32 scored mismatches are active revised clauses where our output cites the revision clause number in force (e.g. `§90.2`) per `data/SCHEMA.md` §190 ("the clause whose rate is in force at the event start... is `clause_ref`"), whereas LogiNex's `_key/answer_key.json` retains the original pre-revision base clause number (e.g. `§7.2`).

## Decision

Choose **`model`** (`note_method: model`) as the default for `classify_supervisor_notes`, paired with deterministic rule adjudication in `decide_and_price` and the tool-using `Agent` loop on injection/ambiguous cases:
1. **`model` beat `model_with_clauses` on both recall (`100.0%` vs. `89.4%`) and cost (`$0.0660` vs. `$0.0822`).** Including 24 rate-card clauses inside the note-classification prompt added prompt noise and caused the model to become overly conservative on valid notes. Keeping `classify_supervisor_notes` focused purely on *what work happened* and `decide_and_price` focused on *contract clauses, exclusions, and invoice deduplication* gave 100% end-to-end recovery.
2. **Offline `keyword` fallback hardened with fuzzy matching:** Original regexes scored `80.5%` on Dec 7 Seed 42 / `78.9%` on Seed 101; adding `SCHEMA.md` abbreviations plus Damerau-Levenshtein (distance <= 1) matching lifted offline recovery to **100.0%** across all 7 tested seeds while `model` remains preferred when `.env` is configured to catch arbitrary free-text paraphrases.
3. We would revisit `model_with_clauses` only if a future contract introduced note-specific work definitions that could not be separated from rate-card adjudication.
4. *Architecture note:* Stage 3 was cleanly split into `find_structured_events` (SQL rules) + `classify_supervisor_notes` (NLP/LLM), Stage 1's graph build moved into `build_knowledge_graph`, and Stages 5 & 6 (`route_and_report`) stay unified in a single deterministic pass over adjudicated decisions.

## What failed and what we fixed

- **Markdown bold breaking parser:** `clauses`-style contracts formatted `- **Free allowance:** 2` with `**` before `:`, causing `parse_contract_rules` to parse `free_allowance=0` and inflate `dock_events` candidates to 3,471 lines. Stripping markdown markers (`**`, `` ` ``) and stopping `###` chunks at `- §` / prose `§` lines fixed it immediately.
- **UTC date shift in DuckDB:** `CAST(ts AS VARCHAR)` converted `+05:30` ISO timestamps to UTC, shifting early-morning local timestamps back one day (`2026-10-15T01:30+05:30` -> `2026-10-14`). Converting with `TRY_CAST(ts AS TIMESTAMPTZ) AT TIME ZONE w.tz` preserved the exact local warehouse date.
- **LLM misinterpreting floor shorthand (`94.2%` -> `100.0%`):** In our first live run, `gpt-6.2-sol` marked `"needed relabeling"` and `"needed shrink_wrap ... film missing"` as `billable_work=false` (thinking "needed" meant unperformed or missing-film = warehouse fault). Clarifying 3PL floor shorthand and explicit warehouse-fault criteria lifted recovery from `94.2%` to `100.0%`.
- **Agent latency/cost bottleneck (`358s / $0.43` -> `108s / $0.14`):** Step tracing (`runs/*.json`) revealed `decide_and_price` spent `287.25s` and `110` model calls running the multi-step Agent on 20 unambiguous warehouse-fault notices. Skipping the Agent on clear single-clause fault notices (`skip_clear_faults_in_agent=true`) cut total calls by **78%**, cost by **68%**, and runtime by **70%**.

## Resolved Checks & Future Optimization

- **Second-team dataset verification (resolved):** Evaluated against `data-LogiNex` (`seed 123`): 400/400 billable events and INR charges matched (`0` non-billable, `0` double-billed), with the only scoring difference traced to LogiNex's pre-revision `clause_ref` convention.
- **ROIzor Studio end-to-end integration (resolved):** Wired [`demo/server.py`](../demo/server.py) (`POST /api/run`, `GET /api/latest`) to [`frontend/roizor-studio`](../frontend/roizor-studio) with topological step execution, live INR KPI/breakdown telemetry, and persisted run history.
- **Vectorized DuckDB KPI load (`load_logistics_kpi`, `14.14s` → `0.20s`):** Replaced row-by-row Python iteration and `ctx.store.write()` on `clean.storage` (7,500 rows) and `clean.dock_events` (20,000 rows) with DuckDB SQL `ctx.store.write_query()` (`GENERATE_SERIES` business-hours intervals, holiday exclusion, and local timezone conversion), bringing full 7-block offline runtime down to ~`1.3s` with identical outputs.
