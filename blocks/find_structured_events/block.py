"""find_structured_events: deterministically spot candidate billable events from warehouse tables.

Scans normalized DuckDB tables without invoking an LLM:
  - clean.task_log rows with billable task_codes (RELABEL, RESTACK, SHRINK_WRAP, RUSH_XDOCK).
  - clean.dock_events arriving outside business hours or exceeding free dock time.
  - clean.storage stays exceeding free storage days.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult

TASK_TO_SERVICE: dict[str, str] = {
    "RELABEL": "relabel",
    "RESTACK": "restack",
    "SHRINK_WRAP": "shrink_wrap",
    "XDOCK_RUSH": "rush_crossdock",
    "RUSH_XDOCK": "rush_crossdock",
}


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    clause_ref: str
    warehouse_id: str
    service_code: str
    unit: str
    rate: float
    free_allowance: int
    minimum_charge: float
    business_hours: bool
    effective_from: str
    replaces_clause: str | None = None
    exclusions: list[str] = Field(default_factory=list)
    quote: str = ""


class FindStructuredEventsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[RuleIn]


class CandidateEvent(BaseModel):
    event_ref: str
    source_type: Literal["task", "dock", "storage", "note"]
    source_id: str
    client_id: str
    warehouse_id: str
    service_code: str
    qty: float
    event_date: str
    pallet_id: str = ""
    trailer_id: str = ""
    fault_indicated: bool = False
    injection_detected: bool = False
    quote: str = ""
    method: str = "deterministic"


class FindStructuredEventsOutput(BaseModel):
    candidates: list[CandidateEvent]
    task_count: int
    dock_count: int
    storage_count: int
    summary: str


class FindStructuredEventsSettings(BaseModel):
    default_free_dock_hours: int = Field(default=2, ge=0)
    default_free_storage_days: int = Field(default=14, ge=0)
    task_to_service: dict[str, str] = Field(
        default_factory=lambda: dict(TASK_TO_SERVICE)
    )


def _active_rule(
    rules: list[RuleIn], cid: str, wid: str, svc: str, event_date: str
) -> RuleIn | None:
    hits = [
        r
        for r in rules
        if r.client_id == cid
        and r.service_code == svc
        and r.warehouse_id in (wid, "ALL")
        and r.effective_from <= event_date
    ]
    if not hits:
        return None
    hits.sort(
        key=lambda r: (
            r.effective_from,
            r.warehouse_id != "ALL",
            r.replaces_clause is not None,
            r.clause_ref,
        )
    )
    return hits[-1]


class FindStructuredEvents(
    Block[FindStructuredEventsInput, FindStructuredEventsOutput]
):
    name = "find_structured_events"
    input_model = FindStructuredEventsInput
    output_model = FindStructuredEventsOutput
    settings_model = FindStructuredEventsSettings

    def run(
        self, inputs: FindStructuredEventsInput, ctx: BlockContext
    ) -> BlockResult[FindStructuredEventsOutput]:
        settings = FindStructuredEventsSettings.model_validate(ctx.settings)
        candidates: list[CandidateEvent] = []

        # 1. Task log candidates (only billable task_codes)
        task_map = settings.task_to_service
        task_codes_sql = ", ".join(f"'{k}'" for k in task_map)
        tasks = (
            ctx.store.query(
                "SELECT task_id, warehouse_id, client_id, task_date, task_code, pallet_id "
                f"FROM clean.task_log WHERE task_code IN ({task_codes_sql})"
            )
            if task_map
            else []
        )
        task_count = 0
        for t in tasks:
            svc = task_map[str(t["task_code"])]
            tid = str(t["task_id"])
            candidates.append(
                CandidateEvent(
                    event_ref=f"task:{tid}",
                    source_type="task",
                    source_id=tid,
                    client_id=str(t["client_id"]),
                    warehouse_id=str(t["warehouse_id"]),
                    service_code=svc,
                    qty=1.0,
                    event_date=str(t["task_date"]),
                    pallet_id=str(t["pallet_id"]),
                    quote=f"{t['task_code']} on {t['pallet_id']}",
                    method="deterministic",
                )
            )
            task_count += 1

        # 2. Dock event candidates (after_hours_receiving & dock_time_past_free_time)
        min_free_dock_hrs = min(
            (
                r.free_allowance
                for r in inputs.rules
                if r.service_code == "dock_time_past_free_time"
            ),
            default=settings.default_free_dock_hours,
        )
        min_free_dock_mins = min_free_dock_hrs * 60
        docks = ctx.store.query(
            "SELECT dock_event_id, trailer_id, client_id, warehouse_id, arrived_at, "
            "arrived_date, total_dock_minutes, business_dock_minutes, arrived_in_business_hours "
            "FROM clean.dock_events "
            f"WHERE NOT arrived_in_business_hours OR total_dock_minutes > {min_free_dock_mins}"
        )
        dock_count = 0
        for d in docks:
            did = str(d["dock_event_id"])
            cid = str(d["client_id"])
            wid = str(d["warehouse_id"])
            arr_date = str(d["arrived_date"])
            trl = str(d["trailer_id"])
            if not bool(d["arrived_in_business_hours"]):
                candidates.append(
                    CandidateEvent(
                        event_ref=f"dock:{did}",
                        source_type="dock",
                        source_id=did,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="after_hours_receiving",
                        qty=1.0,
                        event_date=arr_date,
                        trailer_id=trl,
                        quote=f"arrived_at={d['arrived_at']} outside business_hours",
                        method="deterministic",
                    )
                )
                dock_count += 1
                continue

            rule = _active_rule(
                inputs.rules, cid, wid, "dock_time_past_free_time", arr_date
            )
            free_hrs = (
                rule.free_allowance
                if rule is not None
                else settings.default_free_dock_hours
            )
            biz_only = rule.business_hours if rule is not None else False
            mins = float(
                d["business_dock_minutes"] if biz_only else d["total_dock_minutes"]
            )
            excess = mins - free_hrs * 60.0
            if excess > 0:
                started_hours = float(math.ceil(excess / 60.0))
                candidates.append(
                    CandidateEvent(
                        event_ref=f"dock:{did}",
                        source_type="dock",
                        source_id=did,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="dock_time_past_free_time",
                        qty=started_hours,
                        event_date=arr_date,
                        trailer_id=trl,
                        quote=f"dock_mins={mins:.0f}, free_hrs={free_hrs}, biz={biz_only}",
                        method="deterministic",
                    )
                )
                dock_count += 1

        # 3. Storage stay candidates
        min_free_days = min(
            (
                r.free_allowance
                for r in inputs.rules
                if r.service_code == "storage_past_free_days"
            ),
            default=settings.default_free_storage_days,
        )
        pallets = ctx.store.query(
            "SELECT pallet_id, client_id, warehouse_id, received_at, shipped_at, storage_days "
            f"FROM clean.storage WHERE storage_days >= {min_free_days}"
        )
        storage_count = 0
        for p in pallets:
            pid = str(p["pallet_id"])
            cid = str(p["client_id"])
            wid = str(p["warehouse_id"])
            rec = str(p["received_at"])
            days = int(p["storage_days"])
            rule = _active_rule(inputs.rules, cid, wid, "storage_past_free_days", rec)
            free_days = rule.free_allowance if rule is not None else min_free_days
            if days > free_days:
                candidates.append(
                    CandidateEvent(
                        event_ref=f"storage:{pid}",
                        source_type="storage",
                        source_id=pid,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="storage_past_free_days",
                        qty=float(days - free_days),
                        event_date=rec,
                        pallet_id=pid,
                        quote=f"storage_days={days}, free_days={free_days}",
                        method="deterministic",
                    )
                )
                storage_count += 1

        summary = (
            f"Found {len(candidates)} structured candidates "
            f"(tasks={task_count}, docks={dock_count}, storage={storage_count})."
        )
        ctx.note(summary)
        return ctx.result(
            FindStructuredEventsOutput(
                candidates=candidates,
                task_count=task_count,
                dock_count=dock_count,
                storage_count=storage_count,
                summary=summary,
            )
        )
