"""load_logistics_kpi: load raw 3PL tables into clean and KPI layers.

Stage 1 of the 3PL billing pipeline:
  - Normalizes raw.clients, raw.warehouses, raw.task_log, raw.dock_events,
    raw.storage, raw.supervisor_notes, and raw.invoice_lines into clean.*
  - Computes KPI tables (kpi.task_labour_summary, kpi.dock_summary, kpi.storage_summary)
"""

from __future__ import annotations

import datetime as dt
from typing import Any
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


_OFFSET_RE = "(Z|[+-][0-9]{2}(:?[0-9]{2})?)$"


def _has_offset_sql(col_expr: str) -> str:
    return f"REGEXP_MATCHES(TRIM(CAST({col_expr} AS VARCHAR)), '{_OFFSET_RE}')"


def _local_date_sql(alias: str, default_tz: str, col: str = "ts") -> str:
    tz_escaped = default_tz.replace("'", "''")
    tz_expr = f"COALESCE(w.tz, '{tz_escaped}')"
    col_expr = f"{alias}.{col}"
    ts_str = f"TRIM(CAST({col_expr} AS VARCHAR))"
    return (
        f"CASE WHEN {_has_offset_sql(col_expr)} "
        f"THEN STRFTIME(TRY_CAST({col_expr} AS TIMESTAMPTZ) AT TIME ZONE {tz_expr}, '%Y-%m-%d') "
        f"ELSE COALESCE(STRFTIME(TRY_CAST({col_expr} AS TIMESTAMP), '%Y-%m-%d'), SUBSTR({ts_str}, 1, 10)) "
        f"END"
    )


def _local_date_val_sql(col_expr: str, tz_expr: str) -> str:
    ts_str = f"TRIM(CAST({col_expr} AS VARCHAR))"
    return (
        f"CASE WHEN {_has_offset_sql(col_expr)} "
        f"THEN CAST(TRY_CAST({col_expr} AS TIMESTAMPTZ) AT TIME ZONE {tz_expr} AS DATE) "
        f"ELSE COALESCE(TRY_CAST({col_expr} AS DATE), TRY_CAST(SUBSTR({ts_str}, 1, 10) AS DATE)) "
        f"END"
    )


def _local_ts_val_sql(col_expr: str, tz_expr: str) -> str:
    return (
        f"CASE WHEN {_has_offset_sql(col_expr)} "
        f"THEN TRY_CAST({col_expr} AS TIMESTAMPTZ) AT TIME ZONE {tz_expr} "
        f"ELSE TRY_CAST({col_expr} AS TIMESTAMP) "
        f"END"
    )


def _utc_ts_val_sql(col_expr: str, tz_expr: str) -> str:
    return (
        f"CASE WHEN {_has_offset_sql(col_expr)} "
        f"THEN TRY_CAST({col_expr} AS TIMESTAMPTZ) "
        f"ELSE TIMEZONE({tz_expr}, TRY_CAST({col_expr} AS TIMESTAMP)) "
        f"END"
    )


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
        for r in wh_rows:
            hol_list, _ = _parse_holidays(r["holidays"])
            _, open_hhmm = _parse_hhmm(r["open_time"])
            _, close_hhmm = _parse_hhmm(r["close_time"])
            warehouses.append(
                WarehouseSpec(
                    warehouse_id=str(r["warehouse_id"]),
                    tz=str(r["tz"]),
                    open_time=open_hhmm,
                    close_time=close_hhmm,
                    holidays=hol_list,
                )
            )

        default_tz_name = warehouses[0].tz if warehouses else "UTC"
        default_tz_sql = f"'{default_tz_name.replace(chr(39), chr(39) * 2)}'"
        default_open = (
            f"TIME '{warehouses[0].open_time}:00'" if warehouses else "TIME '08:00:00'"
        )
        default_close = (
            f"TIME '{warehouses[0].close_time}:00'" if warehouses else "TIME '20:00:00'"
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

        # 3. Clean storage in DuckDB SQL with local dates & storage_days using as_of_date fallback
        tz_expr = f"COALESCE(w.tz, {default_tz_sql})"
        rec_date_sql = _local_date_val_sql("s.received_at", tz_expr)
        ship_trim_sql = "COALESCE(TRIM(CAST(s.shipped_at AS VARCHAR)), '')"
        ship_date_sql = (
            f"CASE WHEN {ship_trim_sql} = '' THEN NULL "
            f"ELSE {_local_date_val_sql('s.shipped_at', tz_expr)} END"
        )
        as_of_iso = dt.date.fromisoformat(as_of_date).isoformat()
        n_storage = ctx.store.write_query(
            "clean.storage",
            f"WITH storage_dates AS ("
            f"SELECT TRIM(CAST(s.pallet_id AS VARCHAR)) AS pallet_id, "
            f"TRIM(CAST(s.client_id AS VARCHAR)) AS client_id, "
            f"TRIM(CAST(s.warehouse_id AS VARCHAR)) AS warehouse_id, "
            f"{rec_date_sql} AS rec_d, {ship_date_sql} AS ship_d "
            f"FROM raw.storage s "
            f"LEFT JOIN clean.warehouses w ON TRIM(CAST(s.warehouse_id AS VARCHAR)) = w.warehouse_id"
            f") "
            f"SELECT pallet_id, client_id, warehouse_id, "
            f"STRFTIME(rec_d, '%Y-%m-%d') AS received_at, "
            f"CASE WHEN ship_d IS NULL THEN '' ELSE STRFTIME(ship_d, '%Y-%m-%d') END AS shipped_at, "
            f"CAST(GREATEST(0, DATE_DIFF('day', rec_d, COALESCE(ship_d, DATE '{as_of_iso}'))) AS BIGINT) AS storage_days "
            f"FROM storage_dates",
        )

        # 4. Clean dock_events in DuckDB SQL with wall-clock and business-hours dock duration
        arr_local_sql = _local_ts_val_sql("d.arrived_at", tz_expr)
        end_local_sql = _local_ts_val_sql("d.unload_end", tz_expr)
        arr_utc_sql = _utc_ts_val_sql("d.arrived_at", tz_expr)
        end_utc_sql = _utc_ts_val_sql("d.unload_end", tz_expr)
        n_docks = ctx.store.write_query(
            "clean.dock_events",
            f"WITH wh_sched AS ("
            f"SELECT warehouse_id, tz, "
            f"TRY_CAST(CASE WHEN LENGTH(open_time) = 4 THEN '0' || open_time ELSE open_time END AS TIME) AS open_t, "
            f"TRY_CAST(CASE WHEN LENGTH(close_time) = 4 THEN '0' || close_time ELSE close_time END AS TIME) AS close_t, "
            f"LIST_TRANSFORM(STRING_SPLIT(holidays, '|'), lambda x: SUBSTR(TRIM(x), 1, 10)) AS hol_list "
            f"FROM clean.warehouses"
            f"), "
            f"dock_base AS ("
            f"SELECT ROW_NUMBER() OVER () AS _rn, "
            f"TRIM(CAST(d.dock_event_id AS VARCHAR)) AS dock_event_id, "
            f"TRIM(CAST(d.trailer_id AS VARCHAR)) AS trailer_id, "
            f"TRIM(CAST(d.client_id AS VARCHAR)) AS client_id, "
            f"TRIM(CAST(d.warehouse_id AS VARCHAR)) AS warehouse_id, "
            f"TRIM(CAST(d.arrived_at AS VARCHAR)) AS arrived_at, "
            f"TRIM(CAST(d.door AS VARCHAR)) AS door, "
            f"TRIM(CAST(d.unload_start AS VARCHAR)) AS unload_start, "
            f"TRIM(CAST(d.unload_end AS VARCHAR)) AS unload_end, "
            f"COALESCE(w.open_t, {default_open}) AS open_t, "
            f"COALESCE(w.close_t, {default_close}) AS close_t, "
            f"COALESCE(w.hol_list, []::VARCHAR[]) AS hol_list, "
            f"{arr_local_sql} AS arr_local, {end_local_sql} AS end_local, "
            f"{arr_utc_sql} AS arr_utc, {end_utc_sql} AS end_utc "
            f"FROM raw.dock_events d "
            f"LEFT JOIN wh_sched w ON TRIM(CAST(d.warehouse_id AS VARCHAR)) = w.warehouse_id"
            f"), "
            f"dock_days AS ("
            f"SELECT b._rn, "
            f"UNNEST(GENERATE_SERIES(CAST(b.arr_local AS DATE), CAST(b.end_local AS DATE), INTERVAL 1 DAY)) AS day_ts, "
            f"b.arr_local, b.end_local, b.open_t, b.close_t, b.hol_list "
            f"FROM dock_base b WHERE b.end_local > b.arr_local"
            f"), "
            f"dock_biz AS ("
            f"SELECT _rn, "
            f"SUM(CASE WHEN ISODOW(CAST(day_ts AS DATE)) <= 5 "
            f"AND NOT LIST_CONTAINS(hol_list, STRFTIME(CAST(day_ts AS DATE), '%Y-%m-%d')) "
            f"THEN GREATEST(0.0, DATE_DIFF('microsecond', "
            f"GREATEST(arr_local, CAST(day_ts AS DATE) + open_t), "
            f"LEAST(end_local, CAST(day_ts AS DATE) + close_t)) / 1000000.0) "
            f"ELSE 0.0 END) AS biz_sec "
            f"FROM dock_days GROUP BY _rn"
            f") "
            f"SELECT b.dock_event_id, b.trailer_id, b.client_id, b.warehouse_id, "
            f"b.arrived_at, b.door, b.unload_start, b.unload_end, "
            f"STRFTIME(CAST(b.arr_local AS DATE), '%Y-%m-%d') AS arrived_date, "
            f"ROUND(GREATEST(0.0, DATE_DIFF('microsecond', b.arr_utc, b.end_utc) / 60000000.0), 2) AS total_dock_minutes, "
            f"ROUND(COALESCE(z.biz_sec, 0.0) / 60.0, 2) AS business_dock_minutes, "
            f"(ISODOW(CAST(b.arr_local AS DATE)) <= 5 "
            f"AND NOT LIST_CONTAINS(b.hol_list, STRFTIME(CAST(b.arr_local AS DATE), '%Y-%m-%d')) "
            f"AND CAST(b.arr_local AS TIME) >= b.open_t "
            f"AND CAST(b.arr_local AS TIME) < b.close_t) AS arrived_in_business_hours "
            f"FROM dock_base b LEFT JOIN dock_biz z ON b._rn = z._rn",
        )

        unknown_rows = ctx.store.query(
            "SELECT DISTINCT TRIM(CAST(wid AS VARCHAR)) AS wid FROM ("
            "SELECT warehouse_id AS wid FROM raw.task_log "
            "UNION ALL SELECT warehouse_id AS wid FROM raw.supervisor_notes "
            "UNION ALL SELECT warehouse_id AS wid FROM raw.storage "
            "UNION ALL SELECT warehouse_id AS wid FROM raw.dock_events"
            ") WHERE TRIM(CAST(wid AS VARCHAR)) NOT IN (SELECT warehouse_id FROM clean.warehouses) ORDER BY 1"
        )
        unknown_wids = [str(r["wid"]) for r in unknown_rows if r["wid"] is not None]
        if unknown_wids:
            ctx.note(
                f"WARNING: Unknown warehouse_id(s) {unknown_wids}; defaulted timezone to {default_tz_name}"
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
