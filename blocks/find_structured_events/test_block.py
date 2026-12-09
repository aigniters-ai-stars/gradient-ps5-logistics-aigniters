from __future__ import annotations

from contract.block import make_context
from contract.store import Store

from .block import FindStructuredEvents, FindStructuredEventsInput, RuleIn


def _setup_store() -> Store:
    store = Store(dry_run=True)
    store.load_rows(
        "raw.task_log",
        [
            {
                "task_id": "TSK1",
                "warehouse_id": "WH01",
                "client_id": "CL01",
                "ts": "2026-10-05T10:00:00+05:30",
                "task_date": "2026-10-05",
                "task_code": "RELABEL",
                "pallet_id": "PAL1",
                "labour_minutes": 20.0,
                "operator_id": "OP01",
            },
            {
                "task_id": "TSK2",
                "warehouse_id": "WH01",
                "client_id": "CL01",
                "ts": "2026-10-05T11:00:00+05:30",
                "task_date": "2026-10-05",
                "task_code": "PUTAWAY",
                "pallet_id": "PAL2",
                "labour_minutes": 10.0,
                "operator_id": "OP01",
            },
            {
                "task_id": "TSK3",
                "warehouse_id": "WH01",
                "client_id": "CL01",
                "ts": "2026-10-05T11:30:00+05:30",
                "task_date": "2026-10-05",
                "task_code": "XDOCK_RUSH",
                "pallet_id": "PAL3",
                "labour_minutes": 15.0,
                "operator_id": "OP002",
            },
            {
                "task_id": "TSK4",
                "warehouse_id": "WH01",
                "client_id": "CL01",
                "ts": "2026-10-05T11:45:00+05:30",
                "task_date": "2026-10-05",
                "task_code": "XDOCK",
                "pallet_id": "PAL4",
                "labour_minutes": 12.0,
                "operator_id": "OP002",
            },
        ],
    )
    store.write_query("clean.task_log", "SELECT * FROM raw.task_log")
    store.load_rows(
        "raw.dock_events",
        [
            {
                "dock_event_id": "DCK1",
                "trailer_id": "TRL1",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "arrived_at": "2026-10-05T21:00:00+05:30",
                "arrived_date": "2026-10-05",
                "total_dock_minutes": 45.0,
                "business_dock_minutes": 0.0,
                "arrived_in_business_hours": False,
            },
            {
                "dock_event_id": "DCK2",
                "trailer_id": "TRL2",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "arrived_at": "2026-10-05T18:30:00+05:30",
                "arrived_date": "2026-10-05",
                "total_dock_minutes": 900.0,
                "business_dock_minutes": 180.0,
                "arrived_in_business_hours": True,
            },
        ],
    )
    store.write_query("clean.dock_events", "SELECT * FROM raw.dock_events")
    store.load_rows(
        "raw.storage",
        [
            {
                "pallet_id": "PAL9",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "received_at": "2026-10-01",
                "shipped_at": "2026-10-20",
                "storage_days": 19,
            }
        ],
    )
    store.write_query("clean.storage", "SELECT * FROM raw.storage")
    return store


def _rules() -> list[RuleIn]:
    return [
        RuleIn(
            client_id="CL01",
            clause_ref="§5.1",
            warehouse_id="WH01",
            service_code="storage_past_free_days",
            unit="per pallet per calendar day",
            rate=50.0,
            free_allowance=14,
            minimum_charge=0.0,
            business_hours=False,
            effective_from="2026-09-01",
        ),
        RuleIn(
            client_id="CL01",
            clause_ref="§6.1",
            warehouse_id="WH01",
            service_code="dock_time_past_free_time",
            unit="per started hour",
            rate=1000.0,
            free_allowance=2,
            minimum_charge=0.0,
            business_hours=True,
            effective_from="2026-09-01",
        ),
    ]


def test_finds_structured_candidates_deterministically() -> None:
    store = _setup_store()
    ctx = make_context(store=store)
    out = (
        FindStructuredEvents()
        .run(FindStructuredEventsInput(rules=_rules()), ctx)
        .output
    )

    refs = {c.event_ref: c for c in out.candidates}
    assert out.task_count == 2
    assert out.dock_count == 2
    assert out.storage_count == 1
    assert "task:TSK1" in refs
    assert "task:TSK2" not in refs
    assert refs["task:TSK3"].service_code == "rush_crossdock"
    assert "task:TSK4" not in refs  # standard XDOCK is routine
    assert refs["dock:DCK1"].service_code == "after_hours_receiving"
    assert refs["dock:DCK2"].qty == 1.0  # 180 biz mins - 120 free mins = 60m = 1 hr
    assert refs["storage:PAL9"].qty == 5.0


def test_zero_free_dock_hours_under_60_minutes_and_custom_task_mapping() -> None:
    store = Store(dry_run=True)
    store.load_rows(
        "raw.task_log",
        [
            {
                "task_id": "T9",
                "warehouse_id": "WH01",
                "client_id": "CL01",
                "ts": "2026-10-15T10:00:00+05:30",
                "task_date": "2026-10-15",
                "task_code": "CUSTOM_WRAP",
                "pallet_id": "P009",
                "labour_minutes": 15.0,
                "operator_id": "OP1",
            }
        ],
    )
    store.write_query("clean.task_log", "SELECT * FROM raw.task_log")
    store.load_rows(
        "raw.dock_events",
        [
            {
                "dock_event_id": "D9",
                "trailer_id": "TRL09",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "arrived_at": "2026-10-15T10:00:00+05:30",
                "arrived_date": "2026-10-15",
                "total_dock_minutes": 45.0,
                "business_dock_minutes": 45.0,
                "arrived_in_business_hours": True,
            }
        ],
    )
    store.write_query("clean.dock_events", "SELECT * FROM raw.dock_events")
    store.load_rows(
        "raw.storage",
        [
            {
                "pallet_id": "P009",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "received_at": "2026-11-01",
                "shipped_at": "2026-11-05",
                "storage_days": 4,
            }
        ],
    )
    store.write_query("clean.storage", "SELECT * FROM raw.storage")

    out = (
        FindStructuredEvents()
        .run(
            FindStructuredEventsInput(
                rules=[
                    RuleIn(
                        client_id="CL01",
                        clause_ref="§6.1",
                        warehouse_id="WH01",
                        service_code="dock_time_past_free_time",
                        unit="per started hour",
                        rate=1000.0,
                        free_allowance=0,
                        minimum_charge=0.0,
                        business_hours=False,
                        effective_from="1900-01-01",
                    )
                ]
            ),
            make_context(
                store=store,
                settings={"task_to_service": {"CUSTOM_WRAP": "shrink_wrap"}},
            ),
        )
        .output
    )
    refs = {c.event_ref: c for c in out.candidates}
    assert refs["task:T9"].service_code == "shrink_wrap"
    assert refs["dock:D9"].service_code == "dock_time_past_free_time"
    assert refs["dock:D9"].qty == 1.0
