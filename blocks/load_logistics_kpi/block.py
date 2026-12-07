"""load_logistics_kpi: load raw 3PL tables into clean and KPI layers and build the graph.

Stage 1 of the 3PL billing pipeline:
  - Normalizes raw.clients, raw.warehouses, raw.task_log, raw.dock_events,
    raw.storage, raw.supervisor_notes, and raw.invoice_lines into clean.*
  - Computes KPI tables (kpi.task_labour_summary, kpi.dock_summary, kpi.storage_summary)
  - Builds a domain Knowledge Graph (client, warehouse, contract, clause, service)
    from the data files so no pre-built graph.json is required.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult

CLAUSE_RE = re.compile(r"§\d+\.\d+")
SERVICE_CODES = (
    "relabel",
    "restack",
    "shrink_wrap",
    "rush_crossdock",
    "storage_past_free_days",
    "dock_time_past_free_time",
    "after_hours_receiving",
)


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
    graph_data: dict[str, Any]
    row_counts: dict[str, int]
    summary: str


class LoadLogisticsSettings(BaseModel):
    default_as_of_date: str = "2026-12-01"
    default_auto_add_limit_inr: float = Field(default=25000.0, gt=0)
    contracts_folder: str = "contracts"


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
            "SELECT CAST(client_id AS VARCHAR) AS client_id, "
            "CAST(name AS VARCHAR) AS name, "
            "CAST(contract_file AS VARCHAR) AS contract_file "
            "FROM raw.clients",
        )
        ctx.store.write_query(
            "clean.warehouses",
            "SELECT CAST(warehouse_id AS VARCHAR) AS warehouse_id, "
            "CAST(tz AS VARCHAR) AS tz, "
            "CAST(open_time AS VARCHAR) AS open_time, "
            "CAST(close_time AS VARCHAR) AS close_time, "
            "COALESCE(CAST(holidays AS VARCHAR), '') AS holidays "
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
        wh_lookup: dict[str, tuple[ZoneInfo, dt.time, dt.time, set[dt.date]]] = {}
        for r in wh_rows:
            hol_list = [h.strip() for h in str(r["holidays"]).split("|") if h.strip()]
            open_t, open_hhmm = _parse_hhmm(r["open_time"])
            close_t, close_hhmm = _parse_hhmm(r["close_time"])
            warehouses.append(
                WarehouseSpec(
                    warehouse_id=str(r["warehouse_id"]),
                    tz=str(r["tz"]),
                    open_time=open_hhmm,
                    close_time=close_hhmm,
                    holidays=hol_list,
                )
            )
            wh_lookup[str(r["warehouse_id"])] = (
                ZoneInfo(str(r["tz"])),
                open_t,
                close_t,
                {dt.date.fromisoformat(h) for h in hol_list},
            )

        # 2. Clean task_log & supervisor_notes & invoice_lines in DuckDB (local warehouse date!)
        n_tasks = ctx.store.write_query(
            "clean.task_log",
            "SELECT CAST(t.task_id AS VARCHAR) AS task_id, "
            "CAST(t.warehouse_id AS VARCHAR) AS warehouse_id, "
            "CAST(t.client_id AS VARCHAR) AS client_id, "
            "CAST(t.ts AS VARCHAR) AS ts, "
            "STRFTIME(TRY_CAST(t.ts AS TIMESTAMPTZ) AT TIME ZONE w.tz, '%Y-%m-%d') AS task_date, "
            "UPPER(TRIM(CAST(t.task_code AS VARCHAR))) AS task_code, "
            "CAST(t.pallet_id AS VARCHAR) AS pallet_id, "
            "CAST(t.labour_minutes AS DOUBLE) AS labour_minutes, "
            "CAST(t.operator_id AS VARCHAR) AS operator_id "
            "FROM raw.task_log t JOIN clean.warehouses w ON t.warehouse_id = w.warehouse_id",
        )
        n_notes = ctx.store.write_query(
            "clean.supervisor_notes",
            "SELECT CAST(n.note_id AS VARCHAR) AS note_id, "
            "CAST(n.ts AS VARCHAR) AS ts, "
            "STRFTIME(TRY_CAST(n.ts AS TIMESTAMPTZ) AT TIME ZONE w.tz, '%Y-%m-%d') AS note_date, "
            "CAST(n.warehouse_id AS VARCHAR) AS warehouse_id, "
            "CAST(n.author AS VARCHAR) AS author, "
            "CAST(n.text AS VARCHAR) AS text "
            "FROM raw.supervisor_notes n JOIN clean.warehouses w ON n.warehouse_id = w.warehouse_id",
        )
        n_invoices = ctx.store.write_query(
            "clean.invoice_lines",
            "SELECT CAST(invoice_line_id AS VARCHAR) AS invoice_line_id, "
            "CAST(client_id AS VARCHAR) AS client_id, "
            "CAST(period AS VARCHAR) AS period, "
            "CAST(service_code AS VARCHAR) AS service_code, "
            "CAST(qty AS DOUBLE) AS qty, "
            "CAST(rate AS DOUBLE) AS rate, "
            "CAST(amount AS DOUBLE) AS amount, "
            "CAST(source_ref AS VARCHAR) AS source_ref "
            "FROM raw.invoice_lines",
        )

        # 3. Clean storage with exact local dates & storage_days using as_of_date fallback
        as_of_dt = dt.date.fromisoformat(as_of_date)
        raw_storage = ctx.store.query(
            "SELECT pallet_id, client_id, warehouse_id, received_at, shipped_at FROM raw.storage"
        )
        clean_storage: list[dict[str, Any]] = []
        for s in raw_storage:
            wid = str(s["warehouse_id"])
            tz = wh_lookup[wid][0]
            rec = _parse_date(s["received_at"], tz)
            ship_raw = s["shipped_at"]
            ship_str = "" if ship_raw is None else str(ship_raw).strip()
            end_d = _parse_date(ship_str, tz) if ship_str else as_of_dt
            clean_storage.append(
                {
                    "pallet_id": str(s["pallet_id"]),
                    "client_id": str(s["client_id"]),
                    "warehouse_id": wid,
                    "received_at": rec.isoformat(),
                    "shipped_at": end_d.isoformat() if ship_str else "",
                    "storage_days": max(0, (end_d - rec).days),
                }
            )
        n_storage = ctx.store.write("clean.storage", clean_storage)

        # 4. Clean dock_events with wall-clock and business-hours dock duration
        raw_docks = ctx.store.query(
            "SELECT dock_event_id, trailer_id, client_id, warehouse_id, arrived_at, door, unload_start, unload_end FROM raw.dock_events"
        )
        clean_docks: list[dict[str, Any]] = []
        for d in raw_docks:
            wid = str(d["warehouse_id"])
            tz, open_t, close_t, holidays = wh_lookup[wid]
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
                    "dock_event_id": str(d["dock_event_id"]),
                    "trailer_id": str(d["trailer_id"]),
                    "client_id": str(d["client_id"]),
                    "warehouse_id": wid,
                    "arrived_at": str(d["arrived_at"]),
                    "door": str(d["door"]),
                    "unload_start": str(d["unload_start"]),
                    "unload_end": str(d["unload_end"]),
                    "arrived_date": arr_local.date().isoformat(),
                    "total_dock_minutes": wall_mins,
                    "business_dock_minutes": biz_mins,
                    "arrived_in_business_hours": in_biz,
                }
            )
        n_docks = ctx.store.write("clean.dock_events", clean_docks)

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

        # 6. Build Knowledge Graph from data files & contracts
        graph_data = self._build_graph(
            clients, warehouses, ctx, settings.contracts_folder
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
            f"{n_notes} notes, {n_invoices} existing invoices) and built graph "
            f"({len(graph_data['nodes'])} nodes, {len(graph_data['edges'])} edges)."
        )
        ctx.note(summary)
        return ctx.result(
            LoadLogisticsOutput(
                clients=clients,
                warehouses=warehouses,
                as_of_date=as_of_date,
                auto_add_limit_inr=limit_inr,
                graph_data=graph_data,
                row_counts=row_counts,
                summary=summary,
            )
        )

    @staticmethod
    def _build_graph(
        clients: list[ClientSpec],
        warehouses: list[WarehouseSpec],
        ctx: BlockContext,
        contracts_folder: str,
    ) -> dict[str, Any]:
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_nodes: set[str] = set()
        seen_edges: set[tuple[str, str, str]] = set()

        def add_node(nid: str, ntype: str, props: dict[str, Any]) -> None:
            if nid not in seen_nodes:
                seen_nodes.add(nid)
                nodes.append({"id": nid, "type": ntype, "props": props})

        def add_edge(src: str, tgt: str, etype: str) -> None:
            key = (src, tgt, etype)
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append({"source": src, "target": tgt, "type": etype})

        for w in warehouses:
            add_node(
                w.warehouse_id,
                "warehouse",
                {"tz": w.tz, "open_time": w.open_time, "close_time": w.close_time},
            )
        for svc in SERVICE_CODES:
            add_node(f"SVC:{svc}", "service", {"service_code": svc})
        for c in clients:
            add_node(
                c.client_id,
                "client",
                {"name": c.name, "contract_file": c.contract_file},
            )
            ctr_id = f"CTR:{c.client_id}"
            add_node(ctr_id, "contract", {"client_id": c.client_id})
            add_edge(c.client_id, ctr_id, "governed_by")

        # Client <-> Warehouse relationships from operations
        pairs = ctx.store.query(
            "SELECT DISTINCT client_id, warehouse_id FROM clean.task_log "
            "UNION SELECT DISTINCT client_id, warehouse_id FROM clean.dock_events "
            "UNION SELECT DISTINCT client_id, warehouse_id FROM clean.storage"
        )
        for p in pairs:
            cid, wid = str(p["client_id"]), str(p["warehouse_id"])
            if cid in seen_nodes and wid in seen_nodes:
                add_edge(cid, wid, "operates_in")

        # Extract clause -> service links from contract markdown documents
        docs = ctx.store.documents(contracts_folder)
        for doc in docs:
            cid = doc["id"]
            ctr_id = f"CTR:{cid}"
            if ctr_id not in seen_nodes:
                continue
            for line in doc["text"].splitlines():
                m = CLAUSE_RE.search(line)
                if not m:
                    continue
                cref = m.group(0)
                cl_node = f"{cid}:{cref}"
                svc_match = next((s for s in SERVICE_CODES if s in line), None)
                add_node(
                    cl_node,
                    "clause",
                    {
                        "client_id": cid,
                        "clause_ref": cref,
                        "service_code": svc_match or "",
                    },
                )
                add_edge(ctr_id, cl_node, "has_clause")
                if svc_match:
                    add_edge(cl_node, f"SVC:{svc_match}", "covers_service")

        return {"nodes": nodes, "edges": edges}
