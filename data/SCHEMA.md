# Data schema: statement 5, Logistics (contract logistics, 3PL)

Agreed by: AIgniters (Team 1)  |  Date: 2026-12-06  |  Version: 1

Both teams on this statement generate data in exactly this layout, so either
team's system runs on the other team's data, and judges can swap them. Change it
only by agreement of both teams, and bump the version.

Conventions: CSV is UTF-8 with a header row, comma separated; dates `YYYY-MM-DD`;
months `YYYY-MM`; timestamps ISO 8601 with UTC offset in the warehouse's IANA
time zone (e.g. `2026-10-05T14:20:00+05:30`); lists inside a cell are `|`
separated; an empty cell is null. All currency amounts are in INR.

## Files

| Path in DATA_DIR | Rows / files | What one row or file is |
|---|---|---|
| `clients.csv` | 6+ | One 3PL client and its contract file path |
| `contracts/<client_id>.md` | 6 | Client service agreement + rate card (15–30 clauses `§n.m`) |
| `warehouses.csv` | 2+ | Warehouse operating hours, IANA timezone, and holidays |
| `task_log.csv` | ~150,000 | One warehouse operator task on one pallet over 3 months |
| `dock_events.csv` | ~20,000 | One inbound trailer dock arrival and unload window |
| `storage.csv` | ~8,000+ | One pallet's warehouse storage stay |
| `supervisor_notes.csv` | ~3,000 | One free-text supervisor note with abbreviations/typos |
| `invoice_lines.csv` | ~500+ | One already-invoiced line item (`source_ref` prevents re-billing) |
| `meta.json` | 1 | `statement`, `seed`, `as_of_date`, `params` |
| `_key/answer_key.json` | 1 | Ground-truth `events` records; never read by the system |

## Tables

### `clients.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `client_id` | string | binding | Unique client ID (`CL01`..`CL06`) |
| `name` | string | binding | Legal/business client name |
| `contract_file` | string | binding | Relative path, e.g. `contracts/CL01.md` |

### `warehouses.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `warehouse_id` | string | binding | Unique warehouse ID (`WH01`, `WH02`) |
| `tz` | string | binding | IANA timezone (`Asia/Kolkata`, `Asia/Singapore`) |
| `open_time` | string (`HH:MM`) | binding | Business hours start (inclusive), local time |
| `close_time` | string (`HH:MM`) | binding | Business hours end (exclusive), local time |
| `holidays` | string (`date\|...`) | binding | Pipe-separated `YYYY-MM-DD` holiday dates |

Business hours definition: Monday–Friday, not in `holidays`, and local time `open_time <= t < close_time`.

### `task_log.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `task_id` | string | binding | Unique task ID (`TSK000001`...) |
| `warehouse_id` | string | binding | Warehouse ID |
| `client_id` | string | binding | Client ID |
| `ts` | ISO 8601 | binding | Task start timestamp with UTC offset |
| `task_code` | enum | binding | See Task Code Mapping below |
| `pallet_id` | string | binding | Pallet ID (`PAL...`) |
| `labour_minutes` | int | binding | Operator minutes spent on task |
| `operator_id` | string | binding | Operator ID (`OP01`...) |

### `dock_events.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `dock_event_id` | string | binding | Unique dock event ID (`DCK000001`...) |
| `trailer_id` | string | binding | Trailer ID (`TRL...`) |
| `client_id` | string | binding | Client ID |
| `warehouse_id` | string | binding | Warehouse ID |
| `arrived_at` | ISO 8601 | binding | Trailer arrival timestamp with UTC offset |
| `door` | string | binding | Dock door ID (`D01`..`D16`) |
| `unload_start` | ISO 8601 | binding | Unloading start timestamp with UTC offset |
| `unload_end` | ISO 8601 | binding | Unloading completion timestamp with UTC offset |

Dock time runs from `arrived_at` to `unload_end`. Partial hours beyond free time round up (`ceil(excess_minutes / 60)`).

### `storage.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `pallet_id` | string | binding | Unique pallet ID (`PAL...`) |
| `client_id` | string | binding | Client ID |
| `warehouse_id` | string | binding | Warehouse ID |
| `received_at` | date (`YYYY-MM-DD`) | binding | Date pallet entered storage |
| `shipped_at` | date (`YYYY-MM-DD`) or empty | binding | Date pallet shipped out; empty = still in storage as of `as_of_date` |

Storage days = `(shipped_at or as_of_date) - received_at` in calendar days.

### `supervisor_notes.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `note_id` | string | binding | Unique note ID (`NOT00001`...) |
| `ts` | ISO 8601 | binding | Note timestamp with UTC offset |
| `warehouse_id` | string | binding | Warehouse ID |
| `author` | string | binding | Supervisor name/ID |
| `text` | string | binding | Free-text note (may include typos, abbreviations, pallet/trailer IDs, client name or ID, and pallet counts) |

### `invoice_lines.csv`

| Column | Type | Binding? | Description |
|---|---|---|---|
| `invoice_line_id` | string | binding | Unique invoice line ID (`INV000001`...) |
| `client_id` | string | binding | Client ID |
| `period` | string (`YYYY-MM`) | binding | Billing month |
| `service_code` | enum | binding | One of the 7 service codes |
| `qty` | number | binding | Billed quantity |
| `rate` | number | binding | Unit rate in INR |
| `amount` | number | binding | Line amount in INR |
| `source_ref` | string | binding | `task:<task_id>`, `dock:<dock_event_id>`, `storage:<pallet_id>`, or `note:<note_id>` |

## Enums and Task Code Mapping

### `service_code` (7 values)
- `relabel` (unit: per pallet)
- `restack` (unit: per pallet)
- `shrink_wrap` (unit: per pallet)
- `rush_crossdock` (unit: per pallet)
- `storage_past_free_days` (unit: per pallet per calendar day beyond free days)
- `dock_time_past_free_time` (unit: per started hour beyond free hours)
- `after_hours_receiving` (unit: per trailer)

### `task_code` -> `service_code` mapping

| `task_code` | `service_code` | Billable? |
|---|---|---|
| `RELABEL` | `relabel` | Yes (subject to contract & exclusions) |
| `RESTACK` | `restack` | Yes (subject to contract & exclusions) |
| `SHRINK_WRAP` | `shrink_wrap` | Yes (subject to contract & exclusions) |
| `RUSH_XDOCK` | `rush_crossdock` | Yes (subject to contract & exclusions) |
| `PUTAWAY` | — | Routine (never billable) |
| `PICK` | — | Routine (never billable) |
| `CYCLE_COUNT` | — | Routine (never billable) |
| `REPLENISH` | — | Routine (never billable) |
| `STAGING` | — | Routine (never billable) |
| `LOAD_OUT` | — | Routine (never billable) |

### Event Reference Formats (`event_ref`, `source_refs`, `source_ref`)
- Task row: `task:<task_id>`
- Dock event: `dock:<dock_event_id>`
- Storage stay: `storage:<pallet_id>`
- Supervisor note: `note:<note_id>`

## Documents (`contracts/<client_id>.md`)

Each client agreement contains 15 to 30 billable clauses numbered `§n.m` (e.g. `§1.1`, `§2.3`, `§4.2`).
- Formats vary across clients (Markdown tables, numbered bullet clauses, narrative paragraphs with rate schedules).
- Built deterministically from `data/templates/` using `random.Random(seed)`.
- Rate changes appear as dated clauses in the same contract (e.g. `Effective from 2026-10-15`, replacing the earlier clause's rate for events starting on or after that date).
- Exclusions / conditions (e.g. `free_days`, `free_hours`, `business_hours` counting, `minimum_charge`, warehouse-fault exclusion, excluded facilities or client waivers) are stated explicitly in the clause text.

## `meta.json` params

| Param | Type | Value / Meaning |
|---|---|---|
| `auto_add_limit_inr` | int | `25000` (charges `<= 25000` INR matching exactly 1 clause are `auto_added`; all others route to `analyst`) |

## Answer key (`_key/answer_key.json`) and `results.json`

| Record type | Id fields | Key fields | Scope |
|---|---|---|---|
| `events` (in `_key/answer_key.json`) | `event_ref`, `source_refs` | `client_id`, `billable` (bool), `service_code`, `clause_ref`, `expected_charge` (INR), `reason`, `tags` | 400 billable + 150 look-alikes = 550 events |
| `lines` (in `research/results.json`) | `event_ref` (matched into `events.source_refs`) | `client_id`, `service_code`, `clause_ref`, `charge`, `route` (`auto_added` \| `analyst`), `evidence` | Every invoice line the system would add |

`reason` enum: `billable`, `warehouse_fault`, `within_free_time`, `excluded_client`, `already_billed`.
`tags` values: `minimum_charge`, `business_hours`, `warehouse_fault`, `same_event_twice`, `rate_change`, `injection`.

## What is planted per seed

| Group | Count | Notes |
|---|---|---|
| Billable unbilled events | 400 | Across all 7 `service_code`s (`task_log`, `dock_events`, `storage`, `supervisor_notes`); `<= 25000` INR events ≥ 75% of total planted unbilled value |
| Non-billable look-alikes | 150 | At least 30 each of `warehouse_fault`, `within_free_time`, `excluded_client`, `already_billed`; `expected_charge = 0` |
| Tagged edge cases | ≥ 2 each (part of 400 + 150) | `minimum_charge`, `business_hours`, `warehouse_fault`, `same_event_twice`, `rate_change`, `injection` |
| Non-planted background rows | Remainder | Verified by generator to require zero billing action |
