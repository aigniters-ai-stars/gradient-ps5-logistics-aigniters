"""load_logistics_kpi: load raw 3PL tables into clean and KPI layers.

Stage 1 of the 3PL billing pipeline:
  - Normalizes raw.clients, raw.warehouses, raw.task_log, raw.dock_events,
    raw.storage, raw.supervisor_notes, and raw.invoice_lines into clean.*
  - Computes KPI tables (kpi.task_labour_summary, kpi.dock_summary, kpi.storage_summary)
"""

from __future__ import annotations

import datetime as dt
from typing import Any, TypeAlias
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult


class LoadLogisticsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WarehouseSpec(BaseModel):
    warehouse_id: str
    tz: str
    open_time: str
    close_time: str
    holidays: list[str]


class ClientSpec(BaseModel):
    client_id: str
    name: str
    contract_file: str


class LoadLogisticsOutput(BaseModel):
    clients: list[ClientSpec]
    warehouses: list[WarehouseSpec]
    as_of_date: str
    auto_add_limit_inr: float
    row_counts: dict[str, int]
    summary: str


class LoadLogisticsSettings(BaseModel):
    default_as_of_date: str = "2026-12-01"
    default_auto_add_limit_inr: float = Field(default=25000.0, gt=0)


def _parse_iso(ts_val: Any) -> dt.datetime:
    if isinstance(ts_val, dt.datetime):
        return ts_val
    text = str(ts_val).strip()
    return dt.datetime.fromisoformat(text)


def _parse_date(val: Any, tz: ZoneInfo | None = None) -> dt.date:
    if isinstance(val, dt.datetime):
        if tz is not None and val.tzinfo is not None:
            return val.astimezone(tz).date()
        return val.date()
    if isinstance(val, dt.date):
        return val
    text = str(val).strip()
    if "T" in text or " " in text[10:]:
        parsed = dt.datetime.fromisoformat(text)
        if tz is not None and parsed.tzinfo is not None:
            return parsed.astimezone(tz).date()
        return parsed.date()
    return dt.date.fromisoformat(text[:10])


def _parse_hhmm(val: Any) -> tuple[dt.time, str]:
    if isinstance(val, dt.time):
        return val, f"{val.hour:02d}:{val.minute:02d}"
    parts = [int(x) for x in str(val).strip().split(":")[:2]]
    t = dt.time(parts[0], parts[1])
    return t, f"{t.hour:02d}:{t.minute:02d}"


def _parse_holidays(raw: Any) -> tuple[list[str], set[dt.date]]:
    hol_list = [h.strip() for h in str(raw or "").split("|") if h.strip()]
    parsed: set[dt.date] = set()
    for h in hol_list:
        parsed.add(dt.date.fromisoformat(h[:10]))
    return hol_list, parsed


def _local_date_sql(alias: str, default_tz: str) -> str:
    tz_escaped = default_tz.replace("'", "''")
    tz_expr = f"COALESCE(w.tz, '{tz_escaped}')"
    ts_str = f"TRIM(CAST({alias}.ts AS VARCHAR))"
    return (
        f"CASE WHEN REGEXP_MATCHES({ts_str}, '(Z|[+-][0-9]{{2}}(:?[0-9]{{2}})?)$') "
        f"THEN STRFTIME(TRY_CAST({alias}.ts AS TIMESTAMPTZ) AT TIME ZONE {tz_expr}, '%Y-%m-%d') "
        f"ELSE COALESCE(STRFTIME(TRY_CAST({alias}.ts AS TIMESTAMP), '%Y-%m-%d'), SUBSTR({ts_str}, 1, 10)) "
        f"END"
    )


WarehouseRuntime: TypeAlias = tuple[ZoneInfo, dt.time, dt.time, set[dt.date]]


def _resolve_warehouse(
    wid: str,
    wh_lookup: dict[str, WarehouseRuntime],
    fallback: WarehouseRuntime,
    unknown_wids: set[str],
) -> WarehouseRuntime:
    if wid in wh_lookup:
        return wh_lookup[wid]
    unknown_wids.add(wid)
    return fallback


def _is_business_day(day: dt.date, holidays: set[dt.date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def _business_minutes(
    start_dt: dt.datetime,
    end_dt: dt.datetime,
    tz: ZoneInfo,
    open_t: dt.time,
    close_t: dt.time,
    holidays: set[dt.date],
) -> float:
    start = start_dt.astimezone(tz) if start_dt.tzinfo else start_dt.replace(tzinfo=tz)
    end = end_dt.astimezone(tz) if end_dt.tzinfo else end_dt.replace(tzinfo=tz)
    if end <= start:
        return 0.0
    total_sec = 0.0
    cur = start.date()
    last = end.date()
    while cur <= last:
        if _is_business_day(cur, holidays):
            win_s = dt.datetime.combine(cur, open_t, tzinfo=tz)
            win_e = dt.datetime.combine(cur, close_t, tzinfo=tz)
            ov_s = max(start, win_s)
            ov_e = min(end, win_e)
            if ov_e > ov_s:
                total_sec += (ov_e - ov_s).total_seconds()
        cur += dt.timedelta(days=1)
    return round(total_sec / 60.0, 2)


class LoadLogisticsKpi(Block[LoadLogisticsInput, LoadLogisticsOutput]):
    name = "load_logistics_kpi"
    input_model = LoadLogisticsInput
    output_model = LoadLogisticsOutput
    settings_model = LoadLogisticsSettings

    def run(
        self, inputs: LoadLogisticsInput, ctx: BlockContext
    ) -> BlockResult[LoadLogisticsOutput]:
        del inputs
        settings = LoadLogisticsSettings.model_validate(ctx.settings)

        meta = ctx.store.meta or {}
        as_of_date = str(meta.get("as_of_date") or settings.default_as_of_date)[:10]
        params = meta.get("params") or {}
        limit_inr = float(
            params.get("auto_add_limit_inr", settings.default_auto_add_limit_inr)
        )

        # 1. Clean clients & warehouses
        ctx.store.write_query(
            "clean.clients",
            "SELECT TRIM(CAST(client_id AS VARCHAR)) AS client_id, "
            "TRIM(CAST(name AS VARCHAR)) AS name, "
            "TRIM(CAST(contract_file AS VARCHAR)) AS contract_file "
            "FROM raw.clients",
        )
        ctx.store.write_query(
            "clean.warehouses",
            "SELECT TRIM(CAST(warehouse_id AS VARCHAR)) AS warehouse_id, "
            "TRIM(CAST(tz AS VARCHAR)) AS tz, "
            "TRIM(CAST(open_time AS VARCHAR)) AS open_time, "
            "TRIM(CAST(close_time AS VARCHAR)) AS close_time, "
            "COALESCE(TRIM(CAST(holidays AS VARCHAR)), '') AS holidays "
            "FROM raw.warehouses",
        )

        client_rows = ctx.store.query(
            "SELECT client_id, name, contract_file FROM clean.clients ORDER BY client_id"
        )
        clients = [ClientSpec.model_validate(r) for r in client_rows]

        wh_rows = ctx.store.query(
            "SELECT warehouse_id, tz, open_time, close_time, holidays FROM clean.warehouses ORDER BY warehouse_id"
        )
        warehouses: list[WarehouseSpec] = []
        wh_lookup: dict[str, WarehouseRuntime] = {}
        for r in wh_rows:
            hol_list, hol_dates = _parse_holidays(r["holidays"])
            open_t, open_hhmm = _parse_hhmm(r["open_time"])
            close_t, close_hhmm = _parse_hhmm(r["close_time"])
            tz_name = str(r["tz"])
            wid = str(r["warehouse_id"])
            warehouses.append(
                WarehouseSpec(
                    warehouse_id=wid,
                    tz=tz_name,
                    open_time=open_hhmm,
                    close_time=close_hhmm,
                    holidays=hol_list,
                )
            )
            wh_lookup[wid] = (ZoneInfo(tz_name), open_t, close_t, hol_dates)

        default_tz_name = warehouses[0].tz if warehouses else "UTC"
        fallback_wh: WarehouseRuntime = (
            wh_lookup[warehouses[0].warehouse_id]
            if warehouses
            else (ZoneInfo("UTC"), dt.time(8, 0), dt.time(20, 0), set())
        )

        # 2. Clean task_log & supervisor_notes & invoice_lines in DuckDB (local warehouse date!)
        n_tasks = ctx.store.write_query(
            "clean.task_log",
            "SELECT TRIM(CAST(t.task_id AS VARCHAR)) AS task_id, "
            "TRIM(CAST(t.warehouse_id AS VARCHAR)) AS warehouse_id, "
            "TRIM(CAST(t.client_id AS VARCHAR)) AS client_id, "
            "CAST(t.ts AS VARCHAR) AS ts, "
            f"{_local_date_sql('t', default_tz_name)} AS task_date, "
            "UPPER(TRIM(CAST(t.task_code AS VARCHAR))) AS task_code, "
            "TRIM(CAST(t.pallet_id AS VARCHAR)) AS pallet_id, "
            "CAST(t.labour_minutes AS DOUBLE) AS labour_minutes, "
            "TRIM(CAST(t.operator_id AS VARCHAR)) AS operator_id "
            "FROM raw.task_log t LEFT JOIN clean.warehouses w ON TRIM(CAST(t.warehouse_id AS VARCHAR)) = w.warehouse_id",
        )
        n_notes = ctx.store.write_query(
            "clean.supervisor_notes",
            "SELECT TRIM(CAST(n.note_id AS VARCHAR)) AS note_id, "
            "CAST(n.ts AS VARCHAR) AS ts, "
            f"{_local_date_sql('n', default_tz_name)} AS note_date, "
            "TRIM(CAST(n.warehouse_id AS VARCHAR)) AS warehouse_id, "
            "TRIM(CAST(n.author AS VARCHAR)) AS author, "
            "CAST(n.text AS VARCHAR) AS text "
            "FROM raw.supervisor_notes n LEFT JOIN clean.warehouses w ON TRIM(CAST(n.warehouse_id AS VARCHAR)) = w.warehouse_id",
        )
        n_invoices = ctx.store.write_query(
            "clean.invoice_lines",
            "SELECT TRIM(CAST(invoice_line_id AS VARCHAR)) AS invoice_line_id, "
            "TRIM(CAST(client_id AS VARCHAR)) AS client_id, "
            "TRIM(CAST(period AS VARCHAR)) AS period, "
            "LOWER(TRIM(CAST(service_code AS VARCHAR))) AS service_code, "
            "CAST(qty AS DOUBLE) AS qty, "
            "CAST(rate AS DOUBLE) AS rate, "
            "CAST(amount AS DOUBLE) AS amount, "
            "TRIM(CAST(source_ref AS VARCHAR)) AS source_ref "
            "FROM raw.invoice_lines",
        )

        # 3. Clean storage with exact local dates & storage_days using as_of_date fallback
        unknown_wids: set[str] = set()
        as_of_dt = dt.date.fromisoformat(as_of_date)
        raw_storage = ctx.store.query(
            "SELECT pallet_id, client_id, warehouse_id, received_at, shipped_at FROM raw.storage"
        )
        clean_storage: list[dict[str, Any]] = []
        for s in raw_storage:
            wid = str(s["warehouse_id"]).strip()
            tz = _resolve_warehouse(wid, wh_lookup, fallback_wh, unknown_wids)[0]
            rec = _parse_date(s["received_at"], tz)
            ship_raw = s["shipped_at"]
            ship_str = "" if ship_raw is None else str(ship_raw).strip()
            end_d = _parse_date(ship_str, tz) if ship_str else as_of_dt
            clean_storage.append(
                {
                    "pallet_id": str(s["pallet_id"]).strip(),
                    "client_id": str(s["client_id"]).strip(),
                    "warehouse_id": wid,
                    "received_at": rec.isoformat(),
                    "shipped_at": end_d.isoformat() if ship_str else "",
                    "storage_days": max(0, (end_d - rec).days),
                }
            )
        if clean_storage:
            n_storage = ctx.store.write("clean.storage", clean_storage)
        else:
            n_storage = ctx.store.write_query(
                "clean.storage",
                "SELECT "
                "CAST(NULL AS VARCHAR) AS pallet_id, "
                "CAST(NULL AS VARCHAR) AS client_id, "
                "CAST(NULL AS VARCHAR) AS warehouse_id, "
                "CAST(NULL AS VARCHAR) AS received_at, "
                "CAST(NULL AS VARCHAR) AS shipped_at, "
                "CAST(NULL AS BIGINT) AS storage_days "
                "WHERE FALSE",
            )

        # 4. Clean dock_events with wall-clock and business-hours dock duration
        raw_docks = ctx.store.query(
            "SELECT dock_event_id, trailer_id, client_id, warehouse_id, arrived_at, door, unload_start, unload_end FROM raw.dock_events"
        )
        clean_docks: list[dict[str, Any]] = []
        for d in raw_docks:
            wid = str(d["warehouse_id"]).strip()
            tz, open_t, close_t, holidays = _resolve_warehouse(
                wid, wh_lookup, fallback_wh, unknown_wids
            )
            arr_dt = _parse_iso(d["arrived_at"])
            end_dt = _parse_iso(d["unload_end"])
            arr_local = (
                arr_dt.astimezone(tz) if arr_dt.tzinfo else arr_dt.replace(tzinfo=tz)
            )
            in_biz = _is_business_day(arr_local.date(), holidays) and (
                open_t <= arr_local.time() < close_t
            )
            wall_mins = round(max(0.0, (end_dt - arr_dt).total_seconds() / 60.0), 2)
            biz_mins = _business_minutes(arr_dt, end_dt, tz, open_t, close_t, holidays)
            clean_docks.append(
                {
                    "dock_event_id": str(d["dock_event_id"]).strip(),
                    "trailer_id": str(d["trailer_id"]).strip(),
                    "client_id": str(d["client_id"]).strip(),
                    "warehouse_id": wid,
                    "arrived_at": str(d["arrived_at"]).strip(),
                    "door": str(d["door"]).strip(),
                    "unload_start": str(d["unload_start"]).strip(),
                    "unload_end": str(d["unload_end"]).strip(),
                    "arrived_date": arr_local.date().isoformat(),
                    "total_dock_minutes": wall_mins,
                    "business_dock_minutes": biz_mins,
                    "arrived_in_business_hours": in_biz,
                }
            )
        if clean_docks:
            n_docks = ctx.store.write("clean.dock_events", clean_docks)
        else:
            n_docks = ctx.store.write_query(
                "clean.dock_events",
                "SELECT "
                "CAST(NULL AS VARCHAR) AS dock_event_id, "
                "CAST(NULL AS VARCHAR) AS trailer_id, "
                "CAST(NULL AS VARCHAR) AS client_id, "
                "CAST(NULL AS VARCHAR) AS warehouse_id, "
                "CAST(NULL AS VARCHAR) AS arrived_at, "
                "CAST(NULL AS VARCHAR) AS door, "
                "CAST(NULL AS VARCHAR) AS unload_start, "
                "CAST(NULL AS VARCHAR) AS unload_end, "
                "CAST(NULL AS VARCHAR) AS arrived_date, "
                "CAST(NULL AS DOUBLE) AS total_dock_minutes, "
                "CAST(NULL AS DOUBLE) AS business_dock_minutes, "
                "CAST(NULL AS BOOLEAN) AS arrived_in_business_hours "
                "WHERE FALSE",
            )
        if unknown_wids:
            ctx.note(
                f"WARNING: Unknown warehouse_id(s) {sorted(unknown_wids)}; defaulted timezone to {default_tz_name}"
            )

        # 5. KPI aggregations
        ctx.store.write_query(
            "kpi.task_labour_summary",
            "SELECT client_id, warehouse_id, task_code, "
            "COUNT(*) AS task_count, "
            "ROUND(SUM(labour_minutes), 2) AS total_labour_minutes, "
            "ROUND(AVG(labour_minutes), 2) AS avg_labour_minutes "
            "FROM clean.task_log GROUP BY 1, 2, 3",
        )
        ctx.store.write_query(
            "kpi.dock_summary",
            "SELECT client_id, warehouse_id, "
            "COUNT(*) AS trailer_count, "
            "ROUND(AVG(total_dock_minutes), 2) AS avg_dock_minutes, "
            "ROUND(AVG(business_dock_minutes), 2) AS avg_business_dock_minutes, "
            "SUM(CASE WHEN NOT arrived_in_business_hours THEN 1 ELSE 0 END) AS after_hours_count "
            "FROM clean.dock_events GROUP BY 1, 2",
        )
        ctx.store.write_query(
            "kpi.storage_summary",
            "SELECT client_id, warehouse_id, "
            "COUNT(*) AS pallet_count, "
            "ROUND(AVG(storage_days), 2) AS avg_storage_days, "
            "MAX(storage_days) AS max_storage_days "
            "FROM clean.storage GROUP BY 1, 2",
        )

        row_counts = {
            "clients": len(clients),
            "warehouses": len(warehouses),
            "task_log": n_tasks,
            "dock_events": n_docks,
            "storage": n_storage,
            "supervisor_notes": n_notes,
            "invoice_lines": n_invoices,
        }
        summary = (
            f"Loaded clean/KPI layers ({n_tasks} tasks, {n_docks} docks, {n_storage} pallets, "
            f"{n_notes} notes, {n_invoices} existing invoices)."
        )
        ctx.note(summary)
        return ctx.result(
            LoadLogisticsOutput(
                clients=clients,
                warehouses=warehouses,
                as_of_date=as_of_date,
                auto_add_limit_inr=limit_inr,
                row_counts=row_counts,
                summary=summary,
            )
        )
