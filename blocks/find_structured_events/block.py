"""Find structured 3PL work candidates from normalized warehouse tables."""

from __future__ import annotations

import datetime as dt
import math
import re
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult

TASK_TO_SERVICE: dict[str, str] = {
    "RELABEL": "relabel",
    "RESTACK": "restack",
    "SHRINK_WRAP": "shrink_wrap",
    "XDOCK_RUSH": "rush_crossdock",
}
RULE_SERVICE_CODES = frozenset(
    {
        "storage_past_free_days",
        "dock_time_past_free_time",
    }
)
TABLE_COLUMNS = {
    "clean.task_log": (
        "task_id",
        "warehouse_id",
        "client_id",
        "ts",
        "task_date",
        "task_code",
        "pallet_id",
    ),
    "clean.dock_events": (
        "dock_event_id",
        "trailer_id",
        "client_id",
        "warehouse_id",
        "arrived_at",
        "unload_start",
        "unload_end",
        "arrived_date",
        "total_dock_minutes",
        "business_dock_minutes",
        "arrived_in_business_hours",
    ),
    "clean.storage": (
        "pallet_id",
        "client_id",
        "warehouse_id",
        "received_at",
        "shipped_at",
        "storage_days",
    ),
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


def _fail(table: str, row_id: Any, field: str, detail: str) -> ValueError:
    return ValueError(f"{table} row {row_id!r}: invalid {field}: {detail}")


def _text(row: dict[str, Any], table: str, id_field: str, field: str) -> str:
    row_id = row.get(id_field, "<unknown>")
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise _fail(table, row_id, field, "expected a non-empty string")
    return value.strip()


def _date(value: Any, table: str, row_id: Any, field: str) -> dt.date:
    if not isinstance(value, str):
        raise _fail(table, row_id, field, "expected YYYY-MM-DD")
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise _fail(table, row_id, field, "expected YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise _fail(table, row_id, field, "expected canonical YYYY-MM-DD")
    return parsed


def _timestamp(value: Any, table: str, row_id: Any, field: str) -> dt.datetime:
    if not isinstance(value, str):
        raise _fail(table, row_id, field, "expected an ISO 8601 timestamp with offset")
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError as exc:
        raise _fail(table, row_id, field, "invalid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _fail(table, row_id, field, "timestamp must include a UTC offset")
    return parsed


def _number(
    value: Any,
    table: str,
    row_id: Any,
    field: str,
    *,
    integer: bool = False,
) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(table, row_id, field, "expected a number")
    if not math.isfinite(value):
        raise _fail(table, row_id, field, "must be finite")
    if value < 0:
        raise _fail(table, row_id, field, "must not be negative")
    if integer and not float(value).is_integer():
        raise _fail(table, row_id, field, "expected a whole number of days")
    return int(value) if integer else float(value)


def _read_table(
    ctx: BlockContext, table: str, columns: tuple[str, ...]
) -> list[dict[str, Any]]:
    try:
        description = ctx.store.query(f"DESCRIBE {table}")
    except Exception as exc:
        raise RuntimeError(
            f"required clean table {table} is unavailable: {exc}"
        ) from exc
    present = {str(row["column_name"]) for row in description}
    missing = [column for column in columns if column not in present]
    if missing:
        raise RuntimeError(
            f"required clean table {table} is missing columns: {missing}"
        )
    projection = ", ".join(columns)
    try:
        return ctx.store.query(f"SELECT {projection} FROM {table}")
    except Exception as exc:
        raise RuntimeError(
            f"could not read required clean table {table}: {exc}"
        ) from exc


def _validated_rules(rules: list[RuleIn]) -> dict[tuple[str, str, str], list[RuleIn]]:
    grouped: dict[tuple[str, str, str], list[RuleIn]] = defaultdict(list)
    by_clause: dict[tuple[str, str], RuleIn] = {}
    normalized_rules = [
        rule.model_copy(
            update={
                "replaces_clause": (
                    rule.replaces_clause.strip() or None
                    if rule.replaces_clause is not None
                    else None
                )
            }
        )
        for rule in rules
    ]
    for rule in normalized_rules:
        if rule.service_code not in RULE_SERVICE_CODES:
            continue
        for field in ("client_id", "clause_ref", "warehouse_id", "service_code"):
            if not getattr(rule, field).strip():
                raise ValueError(f"rule {rule.clause_ref!r}: {field} must not be empty")
        if not re.fullmatch(r"CL\d{2}", rule.client_id):
            raise ValueError(f"rule {rule.clause_ref!r}: invalid client_id")
        if not re.fullmatch(r"(?:WH\d{2}|ALL)", rule.warehouse_id):
            raise ValueError(f"rule {rule.clause_ref!r}: invalid warehouse_id")
        if not re.fullmatch(r"§\d+\.\d+", rule.clause_ref):
            raise ValueError(f"rule {rule.clause_ref!r}: invalid clause_ref")
        if rule.replaces_clause and not re.fullmatch(
            r"§\d+\.\d+", rule.replaces_clause
        ):
            raise ValueError(
                f"revision {rule.clause_ref!r}: invalid replaces_clause "
                f"{rule.replaces_clause!r}"
            )
        try:
            effective = dt.date.fromisoformat(rule.effective_from)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"rule {rule.clause_ref!r}: invalid effective_from {rule.effective_from!r}"
            ) from exc
        if effective.isoformat() != rule.effective_from:
            raise ValueError(
                f"rule {rule.clause_ref!r}: effective_from must be YYYY-MM-DD"
            )
        if (
            isinstance(rule.free_allowance, bool)
            or not isinstance(rule.free_allowance, int)
            or rule.free_allowance < 0
        ):
            raise ValueError(
                f"rule {rule.clause_ref!r}: free_allowance must be a non-negative integer"
            )
        allowance_range = (
            (7, 30) if rule.service_code == "storage_past_free_days" else (2, 4)
        )
        if not allowance_range[0] <= rule.free_allowance <= allowance_range[1]:
            raise ValueError(
                f"rule {rule.clause_ref!r}: free_allowance for {rule.service_code} "
                f"must be between {allowance_range[0]} and {allowance_range[1]}"
            )
        if rule.service_code == "dock_time_past_free_time" and not isinstance(
            rule.business_hours, bool
        ):
            raise ValueError(
                f"rule {rule.clause_ref!r}: business_hours must be a boolean"
            )
        key = (rule.client_id, rule.clause_ref)
        if key in by_clause:
            raise ValueError(
                f"duplicate rule clause {rule.clause_ref!r} for {rule.client_id}"
            )
        by_clause[key] = rule
        grouped[(rule.client_id, rule.warehouse_id, rule.service_code)].append(rule)

    revisions: dict[tuple[str, str], list[RuleIn]] = defaultdict(list)
    for rule in normalized_rules:
        if rule.service_code not in RULE_SERVICE_CODES or not rule.replaces_clause:
            continue
        if rule.replaces_clause == rule.clause_ref:
            raise ValueError(f"revision {rule.clause_ref!r} cannot replace itself")
        original = by_clause.get((rule.client_id, rule.replaces_clause))
        if original is None:
            raise ValueError(
                f"revision {rule.clause_ref!r} references missing original clause "
                f"{rule.replaces_clause!r} for {rule.client_id}"
            )
        if original.replaces_clause is not None:
            raise ValueError(
                f"revision {rule.clause_ref!r} must reference an original clause, "
                f"not revision {original.clause_ref!r}"
            )
        if (rule.warehouse_id, rule.service_code) != (
            original.warehouse_id,
            original.service_code,
        ):
            raise ValueError(
                f"revision {rule.clause_ref!r} does not match original "
                f"{original.clause_ref!r} service and warehouse"
            )
        if rule.effective_from <= original.effective_from:
            raise ValueError(
                f"revision {rule.clause_ref!r} must take effect after original "
                f"{original.clause_ref!r}"
            )
        if rule.free_allowance != original.free_allowance:
            field = "free_allowance"
        elif (
            rule.service_code == "dock_time_past_free_time"
            and rule.business_hours != original.business_hours
        ):
            field = "business_hours"
        else:
            field = ""
        if field:
            raise ValueError(
                f"revision {rule.clause_ref!r} contradicts original "
                f"{original.clause_ref!r} non-rate term {field}"
            )
        revisions[(rule.client_id, original.clause_ref)].append(rule)

    for (client_id, original_ref), chain in revisions.items():
        if len(chain) > 2:
            raise ValueError(
                f"original clause {original_ref!r} for {client_id} has more than two revisions"
            )
        dates = [revision.effective_from for revision in chain]
        if len(dates) != len(set(dates)):
            raise ValueError(
                f"original clause {original_ref!r} for {client_id} has revisions "
                "with duplicate effective dates"
            )
    return grouped


def _active_rules(
    rules_by_scope: dict[tuple[str, str, str], list[RuleIn]],
    cid: str,
    wid: str,
    svc: str,
    event_date: dt.date,
) -> list[RuleIn]:
    for warehouse in (wid, "ALL") if wid != "ALL" else ("ALL",):
        scope = rules_by_scope.get((cid, warehouse, svc), [])
        bases = [
            rule
            for rule in scope
            if rule.replaces_clause is None
            and dt.date.fromisoformat(rule.effective_from) <= event_date
        ]
        if not bases:
            continue
        active: list[RuleIn] = []
        for original in bases:
            applicable = [
                original,
                *(
                    rule
                    for rule in scope
                    if rule.replaces_clause == original.clause_ref
                    and dt.date.fromisoformat(rule.effective_from) <= event_date
                ),
            ]
            active.append(max(applicable, key=lambda rule: rule.effective_from))
        return sorted(active, key=lambda rule: (rule.clause_ref, rule.effective_from))
    return []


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
        rules = _validated_rules(inputs.rules)
        candidates: list[CandidateEvent] = []
        seen_refs: set[str] = set()

        def add(candidate: CandidateEvent) -> None:
            if candidate.event_ref in seen_refs:
                raise ValueError(
                    f"duplicate structured event reference {candidate.event_ref!r}"
                )
            seen_refs.add(candidate.event_ref)
            candidates.append(candidate)

        def select_rule(
            active_rules: list[RuleIn],
            cid: str,
            wid: str,
            svc: str,
            event_date: dt.date,
            candidate_flags: list[bool],
        ) -> RuleIn | None:
            if not active_rules:
                return None
            candidate_rules = [
                rule
                for rule, makes_candidate in zip(
                    active_rules, candidate_flags, strict=True
                )
                if makes_candidate
            ]
            selected = (candidate_rules or active_rules)[0]
            if len(active_rules) > 1:
                clause_refs = ", ".join(rule.clause_ref for rule in active_rules)
                ctx.note(
                    "WARNING: multiple active base clauses matched "
                    f"client={cid}, warehouse={wid}, service={svc}, "
                    f"date={event_date}; clauses=[{clause_refs}]; "
                    f"selected={selected.clause_ref} by ascending clause_ref "
                    "among candidate-producing clauses, or first clause if none qualify"
                )
            return selected

        tasks = _read_table(ctx, "clean.task_log", TABLE_COLUMNS["clean.task_log"])
        for task in tasks:
            tid = _text(task, "clean.task_log", "task_id", "task_id")
            code = _text(task, "clean.task_log", "task_id", "task_code").upper()
            if code not in TASK_TO_SERVICE:
                continue
            cid = _text(task, "clean.task_log", "task_id", "client_id")
            wid = _text(task, "clean.task_log", "task_id", "warehouse_id")
            task_pallet = _text(task, "clean.task_log", "task_id", "pallet_id")
            event_date = _date(
                task.get("task_date"), "clean.task_log", tid, "task_date"
            )
            _timestamp(task.get("ts"), "clean.task_log", tid, "ts")
            add(
                CandidateEvent(
                    event_ref=f"task:{tid}",
                    source_type="task",
                    source_id=tid,
                    client_id=cid,
                    warehouse_id=wid,
                    service_code=TASK_TO_SERVICE[code],
                    qty=1.0,
                    event_date=event_date.isoformat(),
                    pallet_id=task_pallet,
                    quote=f"{code} on {task_pallet}",
                )
            )

        docks = _read_table(
            ctx, "clean.dock_events", TABLE_COLUMNS["clean.dock_events"]
        )
        for dock in docks:
            did = _text(dock, "clean.dock_events", "dock_event_id", "dock_event_id")
            cid = _text(dock, "clean.dock_events", "dock_event_id", "client_id")
            wid = _text(dock, "clean.dock_events", "dock_event_id", "warehouse_id")
            trailer = _text(dock, "clean.dock_events", "dock_event_id", "trailer_id")
            arrived = _timestamp(
                dock.get("arrived_at"), "clean.dock_events", did, "arrived_at"
            )
            unload_start = _timestamp(
                dock.get("unload_start"), "clean.dock_events", did, "unload_start"
            )
            unload_end = _timestamp(
                dock.get("unload_end"), "clean.dock_events", did, "unload_end"
            )
            arr_date = _date(
                dock.get("arrived_date"), "clean.dock_events", did, "arrived_date"
            )
            if not arrived <= unload_start <= unload_end:
                raise _fail(
                    "clean.dock_events",
                    did,
                    "unload_end",
                    "dock interval is negative or unordered",
                )
            total = _number(
                dock.get("total_dock_minutes"),
                "clean.dock_events",
                did,
                "total_dock_minutes",
            )
            elapsed = (unload_end - arrived).total_seconds() / 60.0
            if abs(total - elapsed) > 0.02:
                raise _fail(
                    "clean.dock_events",
                    did,
                    "total_dock_minutes",
                    "does not match arrived_at through unload_end",
                )
            business = _number(
                dock.get("business_dock_minutes"),
                "clean.dock_events",
                did,
                "business_dock_minutes",
            )
            if business > total + 0.02:
                raise _fail(
                    "clean.dock_events",
                    did,
                    "business_dock_minutes",
                    "cannot exceed total_dock_minutes",
                )
            in_business = dock.get("arrived_in_business_hours")
            if not isinstance(in_business, bool):
                raise _fail(
                    "clean.dock_events",
                    did,
                    "arrived_in_business_hours",
                    "expected a boolean",
                )
            if not in_business:
                add(
                    CandidateEvent(
                        event_ref=f"dock:{did}",
                        source_type="dock",
                        source_id=did,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="after_hours_receiving",
                        qty=1.0,
                        event_date=arr_date.isoformat(),
                        trailer_id=trailer,
                        quote=f"arrived_at={dock['arrived_at']} outside business_hours",
                    )
                )
                continue

            active_rules = _active_rules(
                rules, cid, wid, "dock_time_past_free_time", arr_date
            )
            rule = select_rule(
                active_rules,
                cid,
                wid,
                "dock_time_past_free_time",
                arr_date,
                [
                    (business if candidate.business_hours else total)
                    > candidate.free_allowance * 60.0
                    for candidate in active_rules
                ],
            )
            free_hours = (
                rule.free_allowance if rule else settings.default_free_dock_hours
            )
            minutes = business if rule and rule.business_hours else total
            excess = minutes - free_hours * 60.0
            if excess > 0:
                add(
                    CandidateEvent(
                        event_ref=f"dock:{did}",
                        source_type="dock",
                        source_id=did,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="dock_time_past_free_time",
                        qty=float(math.ceil(excess / 60.0)),
                        event_date=arr_date.isoformat(),
                        trailer_id=trailer,
                        quote=(
                            f"dock_mins={minutes:g}, free_hrs={free_hours}, "
                            f"biz={bool(rule and rule.business_hours)}"
                        ),
                    )
                )

        pallets = _read_table(ctx, "clean.storage", TABLE_COLUMNS["clean.storage"])
        for pallet in pallets:
            pid = _text(pallet, "clean.storage", "pallet_id", "pallet_id")
            cid = _text(pallet, "clean.storage", "pallet_id", "client_id")
            wid = _text(pallet, "clean.storage", "pallet_id", "warehouse_id")
            received = _date(
                pallet.get("received_at"), "clean.storage", pid, "received_at"
            )
            shipped_raw = pallet.get("shipped_at")
            if not isinstance(shipped_raw, str):
                raise _fail(
                    "clean.storage",
                    pid,
                    "shipped_at",
                    "expected a date or empty string",
                )
            if shipped_raw:
                shipped = _date(shipped_raw, "clean.storage", pid, "shipped_at")
                if shipped < received:
                    raise _fail(
                        "clean.storage", pid, "shipped_at", "precedes received_at"
                    )
                expected_days = (shipped - received).days
            else:
                expected_days = None
            days = int(
                _number(
                    pallet.get("storage_days"),
                    "clean.storage",
                    pid,
                    "storage_days",
                    integer=True,
                )
            )
            if expected_days is not None and days != expected_days:
                raise _fail(
                    "clean.storage",
                    pid,
                    "storage_days",
                    "does not match received_at/shipped_at",
                )
            active_rules = _active_rules(
                rules, cid, wid, "storage_past_free_days", received
            )
            rule = select_rule(
                active_rules,
                cid,
                wid,
                "storage_past_free_days",
                received,
                [days > candidate.free_allowance for candidate in active_rules],
            )
            free_days = (
                rule.free_allowance if rule else settings.default_free_storage_days
            )
            if days > free_days:
                add(
                    CandidateEvent(
                        event_ref=f"storage:{pid}",
                        source_type="storage",
                        source_id=pid,
                        client_id=cid,
                        warehouse_id=wid,
                        service_code="storage_past_free_days",
                        qty=float(days - free_days),
                        event_date=received.isoformat(),
                        pallet_id=pid,
                        quote=f"storage_days={days}, free_days={free_days}",
                    )
                )

        candidates.sort(key=lambda candidate: candidate.event_ref)
        task_count = sum(candidate.source_type == "task" for candidate in candidates)
        dock_count = sum(candidate.source_type == "dock" for candidate in candidates)
        storage_count = sum(
            candidate.source_type == "storage" for candidate in candidates
        )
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
