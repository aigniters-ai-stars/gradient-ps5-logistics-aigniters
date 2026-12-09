from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from contract.block import BlockContext, make_context
from contract.store import Store

from .block import (
    FindStructuredEvents,
    FindStructuredEventsInput,
    FindStructuredEventsOutput,
    RuleIn,
    _active_rules,
    _validated_rules,
)


def _empty_store() -> Store:
    store = Store(dry_run=True)
    store.write_query(
        "clean.task_log",
        "SELECT CAST(NULL AS VARCHAR) AS task_id, "
        "CAST(NULL AS VARCHAR) AS warehouse_id, "
        "CAST(NULL AS VARCHAR) AS client_id, "
        "CAST(NULL AS VARCHAR) AS ts, "
        "CAST(NULL AS VARCHAR) AS task_date, "
        "CAST(NULL AS VARCHAR) AS task_code, "
        "CAST(NULL AS VARCHAR) AS pallet_id, "
        "CAST(NULL AS DOUBLE) AS labour_minutes, "
        "CAST(NULL AS VARCHAR) AS operator_id WHERE FALSE",
    )
    store.write_query(
        "clean.dock_events",
        "SELECT CAST(NULL AS VARCHAR) AS dock_event_id, "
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
        "CAST(NULL AS BOOLEAN) AS arrived_in_business_hours WHERE FALSE",
    )
    store.write_query(
        "clean.storage",
        "SELECT CAST(NULL AS VARCHAR) AS pallet_id, "
        "CAST(NULL AS VARCHAR) AS client_id, "
        "CAST(NULL AS VARCHAR) AS warehouse_id, "
        "CAST(NULL AS VARCHAR) AS received_at, "
        "CAST(NULL AS VARCHAR) AS shipped_at, "
        "CAST(NULL AS BIGINT) AS storage_days WHERE FALSE",
    )
    return store


def _task(
    task_id: str, task_code: str, *, task_date: str = "2026-10-05", **overrides: Any
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "task_id": task_id,
        "warehouse_id": "WH01",
        "client_id": "CL01",
        "ts": f"{task_date}T10:00:00+05:30",
        "task_date": task_date,
        "task_code": task_code,
        "pallet_id": f"P{task_id[-7:]}",
        "labour_minutes": 20.0,
        "operator_id": "OP001",
    }
    row.update(overrides)
    return row


def _dock(
    dock_id: str,
    *,
    arrived_at: str = "2026-10-05T09:00:00+05:30",
    unload_end: str = "2026-10-05T11:00:00+05:30",
    arrived_date: str = "2026-10-05",
    total: float = 120.0,
    business: float = 120.0,
    in_business_hours: bool | None = True,
    **overrides: Any,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "dock_event_id": dock_id,
        "trailer_id": f"TRL{dock_id[-5:]}",
        "client_id": "CL01",
        "warehouse_id": "WH01",
        "arrived_at": arrived_at,
        "door": "DR01",
        "unload_start": arrived_at,
        "unload_end": unload_end,
        "arrived_date": arrived_date,
        "total_dock_minutes": total,
        "business_dock_minutes": business,
        "arrived_in_business_hours": in_business_hours,
    }
    row.update(overrides)
    return row


def _storage(
    pallet_id: str | None,
    *,
    received_at: str = "2026-10-01",
    shipped_at: str | None = None,
    storage_days: int = 19,
    client_id: str = "CL01",
    warehouse_id: str = "WH01",
    **overrides: Any,
) -> dict[str, Any]:
    if shipped_at is None:
        shipped_at = (
            date.fromisoformat(received_at) + timedelta(days=storage_days)
        ).isoformat()
    row: dict[str, Any] = {
        "pallet_id": pallet_id,
        "client_id": client_id,
        "warehouse_id": warehouse_id,
        "received_at": received_at,
        "shipped_at": shipped_at,
        "storage_days": storage_days,
    }
    row.update(overrides)
    return row


def _context(
    *,
    tasks: list[dict[str, Any]] | None = None,
    docks: list[dict[str, Any]] | None = None,
    storage: list[dict[str, Any]] | None = None,
    settings: dict[str, Any] | None = None,
) -> BlockContext:
    store = _empty_store()
    if tasks:
        store.write("clean.task_log", tasks)
    if docks:
        store.write("clean.dock_events", docks)
    if storage:
        store.write("clean.storage", storage)
    return make_context(store=store, settings=settings)


def _rule(
    clause_ref: str,
    service_code: str,
    *,
    client_id: str = "CL01",
    warehouse_id: str = "WH01",
    free_allowance: int | None = None,
    business_hours: bool = False,
    effective_from: str = "1900-01-01",
    replaces_clause: str | None = None,
    rate: float = 10.0,
    minimum_charge: float = 0.0,
    exclusions: list[str] | None = None,
) -> RuleIn:
    if free_allowance is None:
        free_allowance = {
            "storage_past_free_days": 14,
            "dock_time_past_free_time": 2,
        }.get(service_code, 0)
    units = {
        "relabel": "per pallet",
        "restack": "per pallet",
        "shrink_wrap": "per pallet",
        "rush_crossdock": "per pallet",
        "storage_past_free_days": "per pallet per calendar day",
        "dock_time_past_free_time": "per started hour",
        "after_hours_receiving": "per trailer",
    }
    return RuleIn(
        client_id=client_id,
        clause_ref=clause_ref,
        warehouse_id=warehouse_id,
        service_code=service_code,
        unit=units[service_code],
        rate=rate,
        free_allowance=free_allowance,
        minimum_charge=minimum_charge,
        business_hours=business_hours,
        effective_from=effective_from,
        replaces_clause=replaces_clause,
        exclusions=exclusions or ["warehouse_fault"],
    )


def _run(
    ctx: BlockContext, rules: list[RuleIn] | None = None
) -> FindStructuredEventsOutput:
    return (
        FindStructuredEvents()
        .run(FindStructuredEventsInput(rules=rules or []), ctx)
        .output
    )


def test_maps_only_schema_billable_task_codes() -> None:
    rows = [
        _task("T0000001", "RELABEL"),
        _task("T0000002", "RESTACK"),
        _task("T0000003", "SHRINK_WRAP"),
        _task("T0000004", "XDOCK_RUSH"),
        _task("T0000005", "XDOCK"),
        _task("T0000006", "RUSH_XDOCK"),
        _task("T0000007", "UNKNOWN"),
    ]
    out = _run(_context(tasks=rows))

    by_ref = {candidate.event_ref: candidate for candidate in out.candidates}
    assert {ref for ref in by_ref if ref.startswith("task:")} == {
        "task:T0000001",
        "task:T0000002",
        "task:T0000003",
        "task:T0000004",
    }
    assert [by_ref[f"task:T000000{i}"].service_code for i in range(1, 5)] == [
        "relabel",
        "restack",
        "shrink_wrap",
        "rush_crossdock",
    ]
    assert out.task_count == 4


def test_uses_block_one_local_task_date_when_timestamp_text_is_utc_normalized() -> None:
    row = _task(
        "T0000001",
        "RELABEL",
        ts="2026-10-04T20:30:00+00:00",
        task_date="2026-10-05",
    )
    out = _run(_context(tasks=[row]))
    assert out.candidates[0].event_date == "2026-10-05"


def test_invalid_task_timestamp_fails_with_task_identifier() -> None:
    row = _task("T0000001", "RELABEL", ts="not-a-timestamp")
    with pytest.raises(ValueError, match="T0000001.*ts"):
        _run(_context(tasks=[row]))


def test_uses_block_one_local_arrival_date_when_timestamp_text_is_utc_normalized() -> (
    None
):
    row = _dock(
        "DE000001",
        arrived_at="2026-10-04T19:00:00+00:00",
        unload_start="2026-10-04T19:00:00+00:00",
        unload_end="2026-10-04T19:30:00+00:00",
        arrived_date="2026-10-05",
        total=30.0,
        business=0.0,
        in_business_hours=False,
    )
    out = _run(_context(docks=[row]))
    assert out.candidates[0].event_date == "2026-10-05"


def test_dock_thresholds_use_business_minutes_or_elapsed_minutes() -> None:
    docks = [
        _dock(
            "DE000001",
            arrived_at="2026-10-05T19:00:00+05:30",
            unload_start="2026-10-05T19:00:00+05:30",
            unload_end="2026-10-06T09:00:00+05:30",
            total=840.0,
            business=120.0,
        ),
        _dock(
            "DE000002",
            unload_end="2026-10-05T11:01:00+05:30",
            total=121.0,
            business=121.0,
        ),
        _dock("DE000003", total=120.0, business=120.0),
        _dock(
            "DE000004",
            unload_end="2026-10-05T11:01:00+05:30",
            total=121.0,
            business=121.0,
        ),
    ]
    rules = [
        _rule(
            "§1.1", "dock_time_past_free_time", free_allowance=2, business_hours=True
        ),
        _rule(
            "§1.2",
            "dock_time_past_free_time",
            client_id="CL02",
            free_allowance=2,
            business_hours=False,
        ),
    ]
    docks[1]["client_id"] = "CL02"  # elapsed-time rule: 121 min exceeds 2 hours
    docks[2]["dock_event_id"] = "DE000003"  # exactly 2 business hours is free
    docks[3]["dock_event_id"] = "DE000004"  # just above 2 business hours
    out = _run(_context(docks=docks), rules)

    by_ref = {candidate.event_ref: candidate for candidate in out.candidates}
    assert "dock:DE000001" not in by_ref
    assert "dock:DE000002" in by_ref
    assert by_ref["dock:DE000002"].qty == 1.0
    assert "dock:DE000003" not in by_ref
    assert "dock:DE000004" in by_ref


def test_after_hours_precedes_excess_dock_time() -> None:
    out = _run(
        _context(
            docks=[
                _dock(
                    "DE000010",
                    arrived_at="2026-10-05T21:00:00+05:30",
                    unload_start="2026-10-05T21:15:00+05:30",
                    in_business_hours=False,
                    total=900.0,
                    business=0.0,
                    unload_end="2026-10-06T12:00:00+05:30",
                )
            ]
        ),
        [_rule("§1.1", "dock_time_past_free_time", free_allowance=2)],
    )

    assert len(out.candidates) == 1
    assert out.candidates[0].service_code == "after_hours_receiving"
    assert out.dock_count == 1


def test_missing_dock_rule_uses_configured_default() -> None:
    out = _run(
        _context(
            docks=[
                _dock(
                    "DE000020",
                    unload_end="2026-10-05T10:01:00+05:30",
                    total=61.0,
                    business=61.0,
                )
            ],
            settings={"default_free_dock_hours": 1},
        )
    )
    assert [c.event_ref for c in out.candidates] == ["dock:DE000020"]
    assert out.candidates[0].qty == 1.0


def test_storage_uses_client_specific_allowance_and_default_fallback() -> None:
    rows = [
        _storage("P0000001", storage_days=12, client_id="CL01"),
        _storage("P0000002", storage_days=12, client_id="CL02"),
        _storage("P0000003", storage_days=12, client_id="CL03"),
    ]
    rules = [
        _rule("§2.1", "storage_past_free_days", client_id="CL01", free_allowance=14),
        _rule("§2.2", "storage_past_free_days", client_id="CL02", free_allowance=10),
    ]
    out = _run(
        _context(storage=rows, settings={"default_free_storage_days": 14}), rules
    )

    assert [c.event_ref for c in out.candidates] == ["storage:P0000002"]
    assert out.candidates[0].qty == 2.0
    assert out.storage_count == 1


def test_storage_uses_received_date_for_rule_even_when_stay_crosses_revision() -> None:
    base = _rule(
        "§2.1", "storage_past_free_days", free_allowance=14, effective_from="2026-07-01"
    )
    revision = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause="§2.1",
        rate=20.0,
    )
    row = _storage(
        "P0000001", received_at="2026-10-14", shipped_at="2026-11-01", storage_days=18
    )
    out = _run(_context(storage=[row]), [base, revision])

    assert len(out.candidates) == 1
    assert out.candidates[0].event_date == "2026-10-14"
    assert out.candidates[0].qty == 4.0


def test_revision_selection_uses_latest_revision_effective_at_event_start() -> None:
    original = _rule(
        "§2.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-07-01",
    )
    first_revision = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause="§2.1",
        rate=20.0,
    )
    second_revision = _rule(
        "§8.2",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-11-01",
        replaces_clause="§2.1",
        rate=25.0,
    )
    grouped = _validated_rules([original, first_revision, second_revision])

    before = _active_rules(
        grouped, "CL01", "WH01", "storage_past_free_days", date(2026, 10, 14)
    )
    at_first = _active_rules(
        grouped, "CL01", "WH01", "storage_past_free_days", date(2026, 10, 15)
    )
    at_second = _active_rules(
        grouped, "CL01", "WH01", "storage_past_free_days", date(2026, 11, 1)
    )
    assert [rule.clause_ref for rule in before] == ["§2.1"]
    assert [rule.clause_ref for rule in at_first] == ["§8.1"]
    assert [rule.clause_ref for rule in at_second] == ["§8.2"]


def test_whitespace_padded_revision_reference_resolves_to_original_clause() -> None:
    original = _rule(
        "§3.2",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-07-01",
    )
    revision = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause=" §3.2 ",
        rate=20.0,
    )

    grouped = _validated_rules([original, revision])
    scoped = grouped[("CL01", "WH01", "storage_past_free_days")]
    active = _active_rules(
        grouped, "CL01", "WH01", "storage_past_free_days", date(2026, 10, 15)
    )

    assert [rule.clause_ref for rule in scoped] == ["§3.2", "§8.1"]
    assert scoped[1].replaces_clause == "§3.2"
    assert [rule.clause_ref for rule in active] == ["§8.1"]


def test_exact_warehouse_rule_takes_precedence_over_other_warehouse_rule() -> None:
    other_warehouse_rule = _rule(
        "§2.1", "storage_past_free_days", warehouse_id="WH02", free_allowance=7
    )
    exact_rule = _rule(
        "§2.2", "storage_past_free_days", warehouse_id="WH01", free_allowance=14
    )
    row = _storage("P0000001", storage_days=12)
    out = _run(_context(storage=[row]), [other_warehouse_rule, exact_rule])

    assert out.candidates == []
    assert out.storage_count == 0


def test_rule_for_another_warehouse_does_not_apply() -> None:
    row = _storage("P0000001", storage_days=12)
    other_warehouse = _rule(
        "§2.1",
        "storage_past_free_days",
        warehouse_id="WH02",
        free_allowance=7,
    )
    out = _run(
        _context(storage=[row], settings={"default_free_storage_days": 14}),
        [other_warehouse],
    )
    assert out.candidates == []


@pytest.mark.parametrize(
    ("free_allowance", "storage_days", "expected_qty"),
    [(14, 13, None), (14, 14, None), (14, 15, 1.0)],
)
def test_storage_threshold_boundaries(
    free_allowance: int, storage_days: int, expected_qty: float | None
) -> None:
    out = _run(
        _context(storage=[_storage("P0000001", storage_days=storage_days)]),
        [_rule("§2.1", "storage_past_free_days", free_allowance=free_allowance)],
    )
    assert len(out.candidates) == (0 if expected_qty is None else 1)
    if expected_qty is not None:
        assert out.candidates[0].qty == expected_qty


def test_empty_valid_tables_return_empty_candidates() -> None:
    out = _run(_context())
    assert out.candidates == []
    assert (out.task_count, out.dock_count, out.storage_count) == (0, 0, 0)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({**_task("T0000001", "RELABEL"), "task_id": None}, "task_id"),
        (_task("T0000001", "RELABEL", task_date="not-a-date"), "task_date"),
        (_task("T0000001", "RELABEL", client_id=None), "client_id"),
    ],
)
def test_malformed_billable_task_rows_fail_with_field_context(
    row: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _run(_context(tasks=[row]))


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (_dock("DE000001", trailer_id=None), "trailer_id"),
        (_dock("DE000001", arrived_at="bad-timestamp"), "arrived_at"),
        (
            _dock("DE000001", arrived_at="2026-10-05T09:00:00"),
            "UTC offset",
        ),
        (_dock("DE000001", in_business_hours=None), "arrived_in_business_hours"),
        (_dock("DE000001", total=-1.0), "total_dock_minutes"),
        (
            _dock("DE000001", total=121.0),
            "does not match arrived_at",
        ),
        (
            _dock(
                "DE000001",
                arrived_at="2026-10-05T10:00:00+05:30",
                unload_end="2026-10-05T09:00:00+05:30",
                total=0.0,
                business=0.0,
            ),
            "unload_end",
        ),
    ],
)
def test_malformed_dock_rows_fail_with_field_context(
    row: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _run(_context(docks=[row]))


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (_storage(None), "pallet_id"),
        (
            _storage("P0000001", received_at="bad-date", shipped_at="2026-10-20"),
            "received_at",
        ),
        (
            _storage("P0000001", storage_days=-1, shipped_at="2026-10-01"),
            "storage_days",
        ),
        (
            _storage(
                "P0000001",
                received_at="2026-10-20",
                shipped_at="2026-10-19",
                storage_days=0,
            ),
            "shipped_at",
        ),
    ],
)
def test_malformed_storage_rows_fail_with_field_context(
    row: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _run(_context(storage=[row]))


def test_orphan_revision_is_rejected_instead_of_using_its_allowance() -> None:
    orphan = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    with pytest.raises(ValueError, match="§2.1"):
        _run(_context(storage=[_storage("P0000001")]), [orphan])


def test_malformed_nonempty_revision_reference_is_not_treated_as_a_base() -> None:
    malformed = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause="not-a-clause",
    )

    with pytest.raises(ValueError, match="invalid replaces_clause"):
        _run(_context(), [malformed])


def test_relevant_rule_rejects_invalid_allowance_and_business_hours_values() -> None:
    invalid_allowance = _rule("§2.1", "storage_past_free_days").model_copy(
        update={"free_allowance": -1}
    )
    invalid_business_hours = _rule("§6.1", "dock_time_past_free_time").model_copy(
        update={"business_hours": "invalid"}
    )

    with pytest.raises(ValueError, match="free_allowance"):
        _validated_rules([invalid_allowance])
    with pytest.raises(ValueError, match="business_hours"):
        _validated_rules([invalid_business_hours])


@pytest.mark.parametrize(
    ("service_code", "free_allowance"),
    [
        ("storage_past_free_days", 6),
        ("storage_past_free_days", 31),
        ("dock_time_past_free_time", 1),
        ("dock_time_past_free_time", 5),
    ],
)
def test_relevant_rule_rejects_allowance_outside_schema_range(
    service_code: str, free_allowance: int
) -> None:
    rule = _rule("§2.1", service_code, free_allowance=free_allowance)

    with pytest.raises(ValueError, match="free_allowance"):
        _validated_rules([rule])


def test_storage_rule_does_not_validate_unused_business_hours_field() -> None:
    storage_rule = _rule("§2.1", "storage_past_free_days").model_copy(
        update={"business_hours": "unused by storage detection"}
    )

    assert _validated_rules([storage_rule])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("client_id", "bad-client"),
        ("warehouse_id", "bad-warehouse"),
        ("clause_ref", "bad-clause"),
    ],
)
def test_relevant_rule_rejects_invalid_identity_references(
    field: str, value: str
) -> None:
    rule = _rule("§2.1", "storage_past_free_days").model_copy(update={field: value})

    with pytest.raises(ValueError, match=field):
        _validated_rules([rule])


def test_relevant_rule_rejects_undefined_all_warehouse_scope() -> None:
    rule = _rule(
        "§2.1", "storage_past_free_days", warehouse_id="ALL", free_allowance=14
    )

    with pytest.raises(ValueError, match="warehouse_id"):
        _validated_rules([rule])


def test_revision_cannot_reference_itself_or_another_revision() -> None:
    self_reference = _rule(
        "§2.1",
        "storage_past_free_days",
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    base = _rule("§3.1", "storage_past_free_days")
    revision = _rule(
        "§3.2",
        "storage_past_free_days",
        effective_from="2026-10-15",
        replaces_clause="§3.1",
    )
    revision_of_revision = _rule(
        "§3.3",
        "storage_past_free_days",
        effective_from="2026-11-01",
        replaces_clause="§3.2",
    )

    with pytest.raises(ValueError, match="cannot replace itself"):
        _validated_rules([self_reference])
    with pytest.raises(ValueError, match="not revision"):
        _validated_rules([base, revision, revision_of_revision])


def test_revision_chain_rejects_duplicate_dates_and_more_than_two_revisions() -> None:
    base = _rule("§2.1", "storage_past_free_days")
    revision_one = _rule(
        "§8.1",
        "storage_past_free_days",
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    revision_two_same_date = _rule(
        "§8.2",
        "storage_past_free_days",
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    revision_two = revision_two_same_date.model_copy(
        update={"effective_from": "2026-11-01"}
    )
    revision_three = _rule(
        "§8.3",
        "storage_past_free_days",
        effective_from="2026-12-01",
        replaces_clause="§2.1",
    )

    with pytest.raises(ValueError, match="duplicate effective dates"):
        _validated_rules([base, revision_one, revision_two_same_date])
    with pytest.raises(ValueError, match="more than two revisions"):
        _validated_rules([base, revision_one, revision_two, revision_three])


def test_revision_with_contradictory_non_rate_terms_is_rejected() -> None:
    base = _rule("§2.1", "storage_past_free_days", free_allowance=14)
    revision = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=10,
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    with pytest.raises(ValueError, match="free_allowance"):
        _run(_context(storage=[_storage("P0000001")]), [base, revision])


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"free_allowance": 3}, "free_allowance"),
        ({"business_hours": True}, "business_hours"),
    ],
)
def test_revision_rejects_each_changed_non_rate_term(
    changes: dict[str, Any], field: str
) -> None:
    base = _rule(
        "§6.1", "dock_time_past_free_time", free_allowance=2, business_hours=False
    )
    revision_args = {
        "free_allowance": 2,
        "effective_from": "2026-10-15",
        "replaces_clause": "§6.1",
        **changes,
    }
    revision = _rule("§8.1", "dock_time_past_free_time", **revision_args)
    with pytest.raises(ValueError, match=field):
        _run(_context(), [base, revision])


def test_relevant_revision_ignores_unused_unit_minimum_and_exclusions() -> None:
    base = _rule("§6.1", "dock_time_past_free_time", free_allowance=2)
    revision = _rule(
        "§8.1",
        "dock_time_past_free_time",
        free_allowance=2,
        effective_from="2026-10-15",
        replaces_clause="§6.1",
        minimum_charge=100.0,
        exclusions=["different"],
    )
    revision.unit = "different unit"

    assert _validated_rules([base, revision])


@pytest.mark.parametrize(
    "service_code",
    [
        "relabel",
        "restack",
        "shrink_wrap",
        "rush_crossdock",
        "after_hours_receiving",
    ],
)
def test_unrelated_service_revision_fields_do_not_block_candidate_detection(
    service_code: str,
) -> None:
    base = _rule("§1.1", service_code)
    revision = _rule(
        "§8.1",
        service_code,
        effective_from="2026-10-15",
        replaces_clause="§1.1",
        rate=12.0,
        minimum_charge=100.0,
        exclusions=["different"],
    )
    revision.unit = "different unit"

    grouped = _validated_rules([base, revision])

    assert grouped == {}


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_blank_revision_reference_is_normalized_to_base(blank: str | None) -> None:
    base = _rule(
        "§2.1", "storage_past_free_days", free_allowance=14, replaces_clause=blank
    )
    grouped = _validated_rules([base])

    active = _active_rules(
        grouped, "CL01", "WH01", "storage_past_free_days", date(2026, 10, 1)
    )
    assert len(active) == 1
    assert active[0].replaces_clause is None


def test_multiple_storage_bases_select_lowest_clause_reference_and_warn() -> None:
    rules = [
        _rule("§2.2", "storage_past_free_days", free_allowance=14),
        _rule("§2.1", "storage_past_free_days", free_allowance=16),
    ]
    ctx = _context(storage=[_storage("P0000001", storage_days=19)])

    out = _run(ctx, rules)

    assert len(out.candidates) == out.storage_count == 1
    assert out.candidates[0].qty == 3.0
    assert any(
        "WARNING" in note
        and "service=storage_past_free_days" in note
        and "warehouse=WH01" in note
        and "selected=§2.1" in note
        for note in ctx.notes
    )


def test_multiple_storage_bases_do_not_hide_candidate_behind_higher_allowance() -> None:
    rules = [
        _rule("§2.1", "storage_past_free_days", free_allowance=20),
        _rule("§2.2", "storage_past_free_days", free_allowance=7),
    ]
    ctx = _context(storage=[_storage("P0000001", storage_days=10)])

    out = _run(ctx, rules)

    assert len(out.candidates) == out.storage_count == 1
    assert out.candidates[0].qty == 3.0
    assert any("selected=§2.2" in note for note in ctx.notes)


def test_multiple_dock_bases_consider_each_business_hours_condition() -> None:
    rules = [
        _rule(
            "§6.1",
            "dock_time_past_free_time",
            free_allowance=2,
            business_hours=True,
        ),
        _rule(
            "§6.2",
            "dock_time_past_free_time",
            free_allowance=2,
            business_hours=False,
        ),
    ]
    ctx = _context(
        docks=[
            _dock(
                "DE000001",
                unload_end="2026-10-05T13:00:00+05:30",
                total=240,
                business=180,
            )
        ]
    )

    out = _run(ctx, rules)

    assert len(out.candidates) == out.dock_count == 1
    assert out.candidates[0].qty == 1.0
    assert any("selected=§6.1" in note for note in ctx.notes)


def test_multiple_base_clause_results_are_independent_of_input_order() -> None:
    rules = [
        _rule("§2.2", "storage_past_free_days", free_allowance=16),
        _rule("§2.1", "storage_past_free_days", free_allowance=14),
    ]
    row = _storage("P0000001", storage_days=19)

    first = _run(_context(storage=[row]), rules)
    second = _run(_context(storage=[row]), list(reversed(rules)))

    assert [candidate.model_dump() for candidate in first.candidates] == [
        candidate.model_dump() for candidate in second.candidates
    ]


def test_single_base_clause_emits_candidate_without_ambiguity_warning() -> None:
    ctx = _context(storage=[_storage("P0000001", storage_days=20)])
    rule = _rule("§2.1", "storage_past_free_days", free_allowance=14)

    out = _run(ctx, [rule])

    assert len(out.candidates) == 1
    assert out.candidates[0].qty == 6.0
    assert not any("multiple active base clauses" in note for note in ctx.notes)


def test_rate_revisions_do_not_trigger_multiple_base_warning() -> None:
    ctx = _context(
        storage=[_storage("P0000001", received_at="2026-11-02", storage_days=20)]
    )
    base = _rule(
        "§2.1", "storage_past_free_days", free_allowance=14, effective_from="2026-07-01"
    )
    revision_one = _rule(
        "§8.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    revision_two = _rule(
        "§8.2",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="2026-11-01",
        replaces_clause="§2.1",
    )

    out = _run(ctx, [base, revision_one, revision_two])

    assert len(out.candidates) == out.storage_count == 1
    assert out.candidates[0].qty == 6.0
    assert not any("multiple active base clauses" in note for note in ctx.notes)


@pytest.mark.parametrize(
    ("warehouse_id", "service_code"),
    [("WH02", "storage_past_free_days"), ("WH01", "dock_time_past_free_time")],
)
def test_revision_must_match_original_service_and_warehouse(
    warehouse_id: str, service_code: str
) -> None:
    base = _rule("§2.1", "storage_past_free_days", free_allowance=14)
    revision = _rule(
        "§8.1",
        service_code,
        warehouse_id=warehouse_id,
        free_allowance=(2 if service_code == "dock_time_past_free_time" else 14),
        effective_from="2026-10-15",
        replaces_clause="§2.1",
    )
    with pytest.raises(ValueError, match="service and warehouse"):
        _run(_context(), [base, revision])


def test_invalid_rule_effective_date_is_rejected() -> None:
    rule = _rule(
        "§2.1",
        "storage_past_free_days",
        free_allowance=14,
        effective_from="not-a-date",
    )
    with pytest.raises(ValueError, match="effective_from"):
        _run(_context(), [rule])


def test_open_storage_uses_upstream_storage_days_and_empty_shipped_at() -> None:
    row = _storage("P0000001", received_at="2026-10-01", shipped_at="", storage_days=20)
    out = _run(
        _context(storage=[row]),
        [_rule("§2.1", "storage_past_free_days", free_allowance=14)],
    )
    assert out.candidates[0].qty == 6.0


def test_missing_required_clean_table_fails_clearly() -> None:
    store = _empty_store()
    store._con.execute("DROP TABLE clean.storage")
    with pytest.raises(RuntimeError, match="clean.storage"):
        _run(make_context(store=store))


def test_missing_required_clean_column_fails_clearly() -> None:
    store = _empty_store()
    store.write_query(
        "clean.storage",
        "SELECT CAST(NULL AS VARCHAR) AS pallet_id WHERE FALSE",
    )
    with pytest.raises(RuntimeError, match="storage_days"):
        _run(make_context(store=store))


def test_candidate_order_and_counts_are_deterministic() -> None:
    rows = [
        _task("T0000002", "RELABEL"),
        _task("T0000001", "RESTACK"),
    ]
    first = _run(_context(tasks=rows))
    second = _run(_context(tasks=list(reversed(rows))))

    assert [c.model_dump() for c in first.candidates] == [
        c.model_dump() for c in second.candidates
    ]
    assert [c.event_ref for c in first.candidates] == [
        "task:T0000001",
        "task:T0000002",
    ]
    assert first.task_count == len(first.candidates) == 2


def test_duplicate_source_ids_fail_instead_of_emitting_duplicate_refs() -> None:
    tasks = [
        _task("T0000001", "RELABEL"),
        _task("T0000001", "RESTACK"),
    ]
    with pytest.raises(ValueError, match="duplicate structured event reference"):
        _run(_context(tasks=tasks))
