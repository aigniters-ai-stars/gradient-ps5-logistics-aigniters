# Decision note: use `model` (without clause clutter) for supervisor notes, and route only ambiguous cases to the Agent

Team: AIgniters  |  Vertical: Logistics (Statement 5 — 3PL Billing)  |  Date: 2026-12-07

## Question

How should we find billable extra work in free-text warehouse supervisor notes (abbreviations, typos, paraphrases, and prompt-injection traps): **keyword rules**, a **model**, or a **model given the client's relevant clauses**? And how do we keep end-to-end runtime and cost low without dropping below the Pass-Test thresholds?

## Methods compared

| Method | How it works | Cost per run |
|---|---|---|
| `keyword` (offline) | Regex/keyword matching on `relabel`, `restack`, `shrink_wrap`, `rush_crossdock` with negation and warehouse-fault filters | $0.0000 |
| `model` (`azure:gpt-6.2-sol`) | Pre-filters notes mentioning a client/pallet/trailer/qty, strips injection tails, and batches remaining notes (20/call) with floor-shorthand rules only | $0.0660 |
| `model_with_clauses` (`azure:gpt-6.2-sol`) | Same batched model call, plus all active client handling clauses included in the system prompt | $0.0822 |

## Data

- **Seed 42 (`data/out`, Loginex-aligned schema):** 6 clients (`C01`–`C06`), 2 warehouses (`W01` `Asia/Kolkata`, `W02` `Asia/Singapore`), 150,000 tasks, 20,000 dock events, 7,500 storage stays, 3,050 supervisor notes, and 36 existing invoice lines. Planted answer key: **400** billable unbilled events (₹877,610.00; 93.17% `<= ₹25,000`) and **150** non-billable look-alikes (`40 warehouse_fault`, `38 within_free_time`, `36 excluded_client`, `36 already_billed`).
- **Blind hand-labelled set (`research/testset/notes_100.jsonl`):** 100 supervisor notes labelled blind before inspecting `_key/answer_key.json`. **Agreement: 95/100 (5% disagreement).** All 5 disagreements (`N00144`, `N00145`, `N00148`, `N00149`, `N00153`) described genuine billable `relabel`/`restack` work in text, which `_key` marks `billable=false` solely because those references appear in `invoice_lines.csv` (`already_billed`) — confirming that work extraction (Stage 3) and duplicate/invoice adjudication (Stage 4) should stay separate.

## Results

### Supervisor Note Extraction (Research Question, Seed 42)

| Measure | `keyword` | `model` | `model_with_clauses` |
|---|---:|---:|---:|
| Note Precision | 100.0% | 100.0% | 100.0% |
| Note Recall | 58.4% | **100.0%** | 89.4% |
| Note F1 | 73.7% | **100.0%** | 94.4% |
| Hand-100 Recall | 58.3% | **100.0%** | 83.3% |
| Model Calls | 0 | 8 | 8 |
| Cost (USD) | $0.0000 | **$0.0660** | $0.0822 |
| Runtime (s) | 0.24 | 43.96 | 46.88 |

### End-to-End Pass Test (`make eval DATA_DIR=data/out`)

| Measure | Offline (`keyword`) | `azure:gpt-6.2-sol` | `foundry:claude-sonnet-5-5` |
|---|---:|---:|---:|
| Total recovered value (`>= 85%`) | 80.5% (FAIL) | **100.0% (PASS)** | **100.0% (PASS)** |
| Auto-added value (`>= 60%`) | 77.2% | **93.2%** | **93.2%** |
| Auto-added accuracy (`>= 95%`) | 100.0% | **100.0%** | **100.0%** |
| Non-billable rate (`<= 5%`) | 0.00% | **0.00%** | **0.00%** |
| Double-billed / re-billed (`0`) | 0 / 0 | **0 / 0** | **0 / 0** |
| Model calls / Cost / Runtime | 0 / $0.0000 / 12.8s | 26 / **$0.1402** / **96.6s** | 20 / $0.2081 / 105.3s |

## Decision

Choose **`model`** (`note_method: model`) as the default for `find_billable_events`, paired with deterministic rule adjudication in `decide_and_price` and the tool-using `Agent` loop on injection/ambiguous cases:
1. **`model` beat `model_with_clauses` on both recall (`100.0%` vs. `89.4%`) and cost (`$0.0660` vs. `$0.0822`).** Including 24 rate-card clauses inside the note-classification prompt added prompt noise and caused the model to become overly conservative on valid notes. Keeping Stage 3 focused purely on *what work happened* and Stage 4 (`decide_and_price`) focused on *contract clauses, exclusions, and invoice deduplication* gave 100% end-to-end recovery.
2. **`keyword` alone is insufficient (`80.5%` on Seed 42, `78.9%` on Seed 101)** because it misses typos (`relabld`) and paraphrases (`skids tipped`, `hot transfer`, `re-ticketed`), though it remains a reliable zero-cost fallback when offline or if `ModelError` occurs.
3. We would revisit `model_with_clauses` only if a future contract introduced note-specific work definitions that could not be separated from rate-card adjudication.
4. *Stage merge note:* Stages 5 and 6 (`add invoice lines within limits` and `report recovered revenue`) are combined into `blocks/route_and_report` because both operate in a single pass over the adjudicated `decisions` list without additional model calls.

## What failed and what we fixed

- **Markdown bold breaking parser:** `clauses`-style contracts formatted `- **Free allowance:** 2` with `**` before `:`, causing `parse_contract_rules` to parse `free_allowance=0` and inflate `dock_events` candidates to 3,471 lines. Stripping markdown markers (`**`, `` ` ``) and stopping `###` chunks at `- §` / prose `§` lines fixed it immediately.
- **UTC date shift in DuckDB:** `CAST(ts AS VARCHAR)` converted `+05:30` ISO timestamps to UTC, shifting early-morning local timestamps back one day (`2026-10-15T01:30+05:30` -> `2026-10-14`). Converting with `TRY_CAST(ts AS TIMESTAMPTZ) AT TIME ZONE w.tz` preserved the exact local warehouse date.
- **LLM misinterpreting floor shorthand (`94.2%` -> `100.0%`):** In our first live run, `gpt-6.2-sol` marked `"needed relabeling"` and `"needed shrink_wrap ... film missing"` as `billable_work=false` (thinking "needed" meant unperformed or missing-film = warehouse fault). Clarifying 3PL floor shorthand and explicit warehouse-fault criteria lifted recovery from `94.2%` to `100.0%`.
- **Agent latency/cost bottleneck (`358s / $0.43` -> `108s / $0.14`):** Step tracing (`runs/*.json`) revealed `decide_and_price` spent `287.25s` and `110` model calls running the multi-step Agent on 20 unambiguous warehouse-fault notices. Skipping the Agent on clear single-clause fault notices (`skip_clear_faults_in_agent=true`) cut total calls by **78%**, cost by **68%**, and runtime by **70%**.

## Open questions

- Does `load_logistics_kpi` (`~13s` writing `20,000` dock rows and `7,500` storage rows row-by-row) get significantly faster (`< 3s`) by computing dock durations directly in DuckDB SQL?
- How does `make eval` perform on a second team's fresh unseen data folder at mid-point?
