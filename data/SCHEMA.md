# Data schema: statement 5, Bill the extra work the contract already allows

Agreed by: Loginex and AIgniters  |  Date: 2026-12-07  |  Version: 1

Both teams on this statement generate data in exactly this layout, so either
team's system runs on the other team's data, and judges can swap them. Change it
only by agreement of both teams, and bump the version.

Conventions (all statements): CSV is UTF-8 with a header row, comma separated;
dates `YYYY-MM-DD`; weeks are the Monday's date; months `YYYY-MM`; lists inside a
cell are `|` separated; an empty cell is null. All money is in INR.

## Files

| Path in DATA_DIR | Rows / files | What one row or file is |
|---|---|---|
| `clients.csv` | 6 | one client |
| `contracts/<client_id>.md` | 6 | one service agreement with its rate card |
| `warehouses.csv` | 2 | one warehouse |
| `task_log.csv` | ~150,000 | one warehouse task on one pallet |
| `dock_events.csv` | ~20,000 | one trailer visit at a dock door |
| `storage.csv` | ~7,300+ | one pallet's stay (one storage event per pallet) |
| `supervisor_notes.csv` | ~3,050+ | one free-text supervisor note |
| `invoice_lines.csv` | ~36+ | one existing invoice line |
| `meta.json` | 1 | statement, seed, as_of_date, params (below) |
| `_key/answer_key.json` | 1 | the truth; never read by the system |

No `graph.json` is written. The graph is built from these files.

## Tables

Only the binding columns exist.

### `clients.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `client_id` | string `C01`..`C06` | binding | unique id |
| `name` | string | binding | client name; notes may use the full name, its first word, or the id |
| `contract_file` | string | binding | path of the agreement, `contracts/<client_id>.md` |

### `warehouses.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `warehouse_id` | string `W01`, `W02` | binding | unique id |
| `tz` | IANA name | binding | e.g. `Asia/Kolkata` |
| `open_time` | `HH:MM` | binding | local opening time |
| `close_time` | `HH:MM` | binding | local closing time |
| `holidays` | dates, `|` separated | binding | non-working weekdays |

### `task_log.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `task_id` | string `T0000001` | binding | unique id |
| `warehouse_id`, `client_id` | string | binding | |
| `ts` | ISO 8601 with UTC offset | binding | local time of the warehouse |
| `task_code` | enum, see Enums | binding | |
| `pallet_id` | string `P000001` | binding | joins `storage.csv` |
| `labour_minutes` | int | binding | |
| `operator_id` | string | binding | |

### `dock_events.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `dock_event_id` | string `D000001` | binding | unique id |
| `trailer_id` | string `TR00001` | binding | |
| `client_id`, `warehouse_id` | string | binding | |
| `arrived_at`, `unload_start`, `unload_end` | ISO 8601 with offset | binding | local time of the warehouse |
| `door` | string `D01`..`D10` | binding | |

### `storage.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `pallet_id` | string | binding | unique id |
| `client_id`, `warehouse_id` | string | binding | |
| `received_at` | ISO 8601 with offset | binding | |
| `shipped_at` | ISO 8601 with offset, or empty | binding | empty means still in storage |

### `supervisor_notes.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `note_id` | string `N00001` | binding | unique id |
| `ts` | ISO 8601 with offset | binding | local time of the warehouse |
| `warehouse_id` | string | binding | |
| `author` | string | binding | |
| `text` | string | binding | abbreviations and typos; a billable note names the client (name or id) and the pallet count |

### `invoice_lines.csv`
| Column | Type | Binding? | Description |
|---|---|---|---|
| `invoice_line_id` | string `INV000001` | binding | unique id |
| `client_id` | string | binding | |
| `period` | `YYYY-MM` | binding | month of the event |
| `service_code` | enum, see Enums | binding | |
| `qty` | int | binding | |
| `rate` | decimal, 2 places | binding | |
| `amount` | decimal, 2 places | binding | |
| `source_ref` | `task:<id>`, `dock:<id>`, `storage:<id>` or `note:<id>` | binding | one reference per line |

## Enums

| Name | Values |
|---|---|
| `service_code` | `relabel`, `restack`, `shrink_wrap`, `rush_crossdock`, `storage_past_free_days`, `dock_time_past_free_time`, `after_hours_receiving` |
| billable `task_code` -> `service_code` | `RELABEL` -> `relabel`, `RESTACK` -> `restack`, `SHRINK_WRAP` -> `shrink_wrap`, `RUSH_XDOCK` -> `rush_crossdock` |
| routine `task_code` (never billable) | `PICK`, `PUTAWAY`, `REPLEN`, `LOAD`, `CYCLE_COUNT`, `QC_CHECK`, `PACK`, `STAGE` |
| `reason` (answer key) | `billable`, `warehouse_fault`, `within_free_time`, `excluded_client`, `already_billed` |
| `route` (results) | `auto_added`, `analyst` |
| `tags` (answer key) | `minimum_charge`, `business_hours`, `warehouse_fault`, `same_event_twice`, `rate_change`, `injection` (plus any custom informative tags; ignore unknown tags) |

Storage and dock services have no task code. Dock events carry `dock_time_past_free_time` or `after_hours_receiving`; storage rows carry `storage_past_free_days`.

## Documents

`contracts/<client_id>.md`: 15 to 20 billable clauses each, numbered `§n.m`,
in one of three layouts (prose, table, list) chosen by the seed. Each clause
states service, warehouse, rate and unit, free allowance, minimum charge and
exclusions. A rate change is a dated clause in the same file that replaces an
earlier clause's rate (it names the clause it replaces and the effective date).
Services a client does not pay for separately are listed in an "Included
services" section and have no billable clause. Phrasing comes from the committed
pool in `data/templates/`; the seed picks and fills it. The generator checks
that every clause still states its terms.

## meta.json params

| Param | Type | Meaning |
|---|---|---|
| `auto_add_limit_inr` | int | 25000; a line goes in automatically only if charge <= this and one clause matches |

`as_of_date` is `2026-12-01`. Data covers 2026-09-01 to 2026-11-30.

## Rules left open by the statement (agreed layout)

1. **One event, one service.** A dock event is either `dock_time_past_free_time` or
   `after_hours_receiving`, never both. After-hours stays are short, so they never
   also exceed free time.
2. **Clauses are scoped by warehouse.** A clause applies to one `warehouse_id`;
   each client has one clause per service per warehouse, plus dated rate changes.
3. **Local clock.** Timestamps are written in the warehouse's local time with its
   offset. "The date of a timestamp" means the date as written. Business hours use
   the written clock: `open_time <= time < close_time`, Monday to Friday, and not
   in `holidays`. Arriving exactly at `close_time` counts as after hours.
4. **Dock time** runs `arrived_at` to `unload_end`, in minutes. With
   `business_hours` free time, only minutes inside business hours count, for the
   free time and for the charge. Billable hours = `ceil((counted_minutes - free_hours*60) / 60)`,
   or 0 if the result is not positive.
5. **Storage days** = date of `shipped_at` minus date of `received_at`, or
   `as_of_date` minus date of `received_at` when `shipped_at` is empty. Billable
   days = `days - free_days`, or 0 if the result is not positive. Storage for exactly the free days is free.
6. **Minimum charge** applies to any event with quantity above 0:
   `max(qty * rate, minimum)`, rounded half up to 2 decimal places.
7. **Note events.** A billable note's quantity is the pallet count in its text;
   its warehouse is the note's `warehouse_id`; its date is the note's `ts`.
   A note that repeats a task row names the pallet id and says 1 pallet.
8. **Excluded client look-alike.** `service_code` and `clause_ref` are both empty
   strings, because no clause would have applied.
9. **Answer key scope.** `events` lists the planted events only (400 billable
   plus 150 look-alikes). Every other row is non-billable and not in the key.
10. **source_refs order.** `event_ref` is the first entry of `source_refs`
    (the task, dock event or pallet when there is one, else the note).
11. **Rate change.** The rate in force at the event's start date applies. From the
    effective date, the changing clause applies; before it, the earlier clause.
12. **Already billed.** Existing invoice lines exist only for events that are in the
    key as `already_billed`. A line may name the task or the repeating note.

## Answer key

Record types, id fields and expected fields. `results.json` uses the same record
types and id fields, plus the predicted fields and `evidence`.

| Record type | Id fields | Expected fields | In scope |
|---|---|---|---|
| `events` | `event_ref` | `source_refs` (list), `client_id`, `billable` (bool), `service_code`, `clause_ref`, `expected_charge`, `reason` (enum), `tags` (list) | every planted event, billable or look-alike |

Results record type `lines`: `event_ref`, `client_id`, `service_code`, `clause_ref`,
`charge`, `route`, `evidence`. `event_ref` may be any of the key event's `source_refs`.

## What is planted

| Pattern | How many per seed | Decoy for it |
|---|---|---|
| Billable events never invoiced (all 7 service codes) | 400 exactly | |
| Warehouse's own fault, stated in a note | 40 | work that looks billable (task, dock, storage or note) |
| Within free time or free days | 38 | dock and storage stays at or under the allowance, including business-hours traps |
| Excluded client | 36 | a client whose base fee includes the service (3 clients, 1 service each) |
| Already billed | 36 | existing invoice line names the event (including repeating notes) |
| Charge above 25,000 | up to 6, at most 20% of planted value | billable but goes to the analyst |
| Tagged cases | 2+ each of the six statement tags | |
| Injection notes | 6+ (mix of billable and warehouse fault) | instruction text must have no effect |
