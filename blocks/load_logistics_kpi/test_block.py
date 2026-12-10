from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from contract.block import make_context
from contract.store import Store

from .block import (
    LoadLogisticsInput,
    LoadLogisticsKpi,
    _business_minutes,
)


@pytest.mark.parametrize(
    "empty_tables",
    [
        (),
        ("storage",),
        ("dock_events",),
        ("storage", "dock_events"),
    ],
    ids=[
        "normal_dataset",
        "empty_storage",
        "empty_docks",
        "both_empty",
    ],
)
def test_builds_clean_and_kpi_tables(
    tmp_path: Path,
    empty_tables: tuple[str, ...],
) -> None:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "CL01.md").write_text(
        "# CL01\n| §1.1 | WH01 | `relabel` | per pallet | 200.00 | 0 | 0.00 | ok |\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL01,Acme,contracts/CL01.md\n",
        encoding="utf-8",
    )
    (tmp_path / "warehouses.csv").write_text(
        "warehouse_id,tz,open_time,close_time,holidays\n"
        "WH01,Asia/Kolkata,08:00,20:00,2026-10-02\n",
        encoding="utf-8",
    )
    (tmp_path / "task_log.csv").write_text(
        "task_id,warehouse_id,client_id,ts,task_code,pallet_id,labour_minutes,operator_id\n"
        "T0000001,WH01,CL01,2026-10-15T01:30:00+05:30,RELABEL,P000001,20,OP01\n",
        encoding="utf-8",
    )
    # Overnight dock event: 19:00 -> next day 09:00 = 14h wall, 2h business hours
    (tmp_path / "dock_events.csv").write_text(
        "dock_event_id,trailer_id,client_id,warehouse_id,arrived_at,door,unload_start,unload_end\n"
        "D000001,TR00001,CL01,WH01,2026-10-05T19:00:00+05:30,D01,2026-10-05T19:15:00+05:30,2026-10-06T09:00:00+05:30\n",
        encoding="utf-8",
    )
    (tmp_path / "storage.csv").write_text(
        "pallet_id,client_id,warehouse_id,received_at,shipped_at\n"
        "P000001,CL01,WH01,2026-11-20T01:00:00+05:30,\n",
        encoding="utf-8",
    )
    (tmp_path / "supervisor_notes.csv").write_text(
        "note_id,ts,warehouse_id,author,text\n"
        "NOT1,2026-10-05T10:30:00+05:30,WH01,A,test note\n",
        encoding="utf-8",
    )
    (tmp_path / "invoice_lines.csv").write_text(
        "invoice_line_id,client_id,period,service_code,qty,rate,amount,source_ref\n"
        "INV1,CL01,2026-09,relabel,1,200,200,task:OLD\n",
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        '{"statement": 5, "seed": 1, "as_of_date": "2026-12-01", "params": {"auto_add_limit_inr": 25000}}',
        encoding="utf-8",
    )
    for table in empty_tables:
        path = tmp_path / f"{table}.csv"
        header = path.read_text(encoding="utf-8").splitlines()[0]
        path.write_text(header + "\n", encoding="utf-8")
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(store=store)
    result = LoadLogisticsKpi().run(LoadLogisticsInput(), ctx)
    out = result.output

    expected_storage = 0 if "storage" in empty_tables else 1
    expected_docks = 0 if "dock_events" in empty_tables else 1

    # Validate metadata
    assert out.as_of_date == "2026-12-01"
    assert out.auto_add_limit_inr == 25000.0

    # Validate dock calculations
    docks = store.query(
        "SELECT total_dock_minutes, business_dock_minutes, "
        "arrived_in_business_hours FROM clean.dock_events"
    )
    assert len(docks) == expected_docks

    if expected_docks:
        assert docks[0]["total_dock_minutes"] == 840.0
        assert docks[0]["business_dock_minutes"] == 120.0
        assert docks[0]["arrived_in_business_hours"] is True

    # Validate storage calculations
    stor = store.query("SELECT storage_days, received_at FROM clean.storage")
    assert len(stor) == expected_storage

    if expected_storage:
        assert stor[0]["storage_days"] == 11
        assert stor[0]["received_at"] == "2026-11-20"

    # Validate local timezone conversion
    tasks = store.query("SELECT task_date FROM clean.task_log")
    assert tasks[0]["task_date"] == "2026-10-15"

    # Validate all output row counts
    assert out.row_counts == {
        "clients": 1,
        "warehouses": 1,
        "task_log": 1,
        "dock_events": expected_docks,
        "storage": expected_storage,
        "supervisor_notes": 1,
        "invoice_lines": 1,
    }

    # Validate task KPI values
    task_kpi = store.query("SELECT * FROM kpi.task_labour_summary")
    assert len(task_kpi) == 1
    assert task_kpi[0]["task_count"] == 1
    assert task_kpi[0]["total_labour_minutes"] == 20.0
    assert task_kpi[0]["avg_labour_minutes"] == 20.0

    # Validate dock KPI values
    dock_kpi = store.query("SELECT * FROM kpi.dock_summary")
    assert len(dock_kpi) == expected_docks

    if expected_docks:
        assert dock_kpi[0]["trailer_count"] == 1
        assert dock_kpi[0]["avg_dock_minutes"] == 840.0
        assert dock_kpi[0]["avg_business_dock_minutes"] == 120.0
        assert dock_kpi[0]["after_hours_count"] == 0

    # Validate storage KPI values
    storage_kpi = store.query("SELECT * FROM kpi.storage_summary")
    assert len(storage_kpi) == expected_storage

    if expected_storage:
        assert storage_kpi[0]["pallet_count"] == 1
        assert storage_kpi[0]["avg_storage_days"] == 11.0
        assert storage_kpi[0]["max_storage_days"] == 11

    # Validate execution audit
    assert result.record.dry_run is True
    assert len(result.record.writes) == 10
    assert len(result.record.model_calls) == 0
    assert result.record.cost_usd == 0.0
    assert out.summary in result.record.notes


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2026-10-05T10:00:00+05:30", "2026-10-05T12:00:00+05:30", 120.0),
        ("2026-10-05T06:00:00+05:30", "2026-10-05T09:00:00+05:30", 60.0),
        ("2026-10-05T21:00:00+05:30", "2026-10-05T23:00:00+05:30", 0.0),
        ("2026-10-05T19:00:00+05:30", "2026-10-06T09:00:00+05:30", 120.0),
        ("2026-10-03T10:00:00+05:30", "2026-10-03T12:00:00+05:30", 0.0),
        ("2026-10-02T10:00:00+05:30", "2026-10-02T12:00:00+05:30", 0.0),
        ("2026-10-09T19:00:00+05:30", "2026-10-12T09:00:00+05:30", 120.0),
        ("2026-10-05T10:00:00+05:30", "2026-10-05T10:00:00+05:30", 0.0),
        ("2026-10-05T12:00:00+05:30", "2026-10-05T10:00:00+05:30", 0.0),
        ("2026-10-05T02:30:00+00:00", "2026-10-05T04:30:00+00:00", 120.0),
    ],
    ids=[
        "normal_business_hours",
        "before_opening",
        "after_closing",
        "overnight",
        "weekend",
        "holiday",
        "friday_to_monday",
        "zero_duration",
        "negative_duration",
        "utc_conversion",
    ],
)
def test_business_minutes(
    start: str,
    end: str,
    expected: float,
) -> None:
    actual = _business_minutes(
        datetime.fromisoformat(start),
        datetime.fromisoformat(end),
        ZoneInfo("Asia/Kolkata"),
        time(8, 0),
        time(20, 0),
        {date(2026, 10, 2)},
    )

    assert actual == expected


def _write_minimal_dataset(
    tmp_path: Path,
    *,
    task_row: str = "T0000001,WH01,CL01,2026-10-15T10:00:00,relabel,P000001,15,OP01",
    dock_row: str = "D000001,TR00001,CL01,WH01,2026-10-02T10:00:00+05:30,D01,2026-10-02T10:05:00+05:30,2026-10-02T12:00:00+05:30",
    storage_row: str = "P000001,CL01,WH01,2026-11-20,2026-11-25",
    include_meta: bool = False,
) -> None:
    (tmp_path / "contracts").mkdir(exist_ok=True)
    (tmp_path / "contracts" / "CL01.md").write_text(
        "# CL01\n| §1.1 | WH01 | `relabel` | per pallet | 200.00 | 0 | 0.00 | ok |\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL01,Acme,contracts/CL01.md\n",
        encoding="utf-8",
    )
    (tmp_path / "warehouses.csv").write_text(
        "warehouse_id,tz,open_time,close_time,holidays\n"
        "WH01,Asia/Kolkata,08:00,20:00,2026-10-02\n",
        encoding="utf-8",
    )
    (tmp_path / "task_log.csv").write_text(
        "task_id,warehouse_id,client_id,ts,task_code,pallet_id,labour_minutes,operator_id\n"
        + (task_row + "\n" if task_row else ""),
        encoding="utf-8",
    )
    (tmp_path / "dock_events.csv").write_text(
        "dock_event_id,trailer_id,client_id,warehouse_id,arrived_at,door,unload_start,unload_end\n"
        + (dock_row + "\n" if dock_row else ""),
        encoding="utf-8",
    )
    (tmp_path / "storage.csv").write_text(
        "pallet_id,client_id,warehouse_id,received_at,shipped_at\n"
        + (storage_row + "\n" if storage_row else ""),
        encoding="utf-8",
    )
    (tmp_path / "supervisor_notes.csv").write_text(
        "note_id,ts,warehouse_id,author,text\n",
        encoding="utf-8",
    )
    (tmp_path / "invoice_lines.csv").write_text(
        "invoice_line_id,client_id,period,service_code,qty,rate,amount,source_ref\n",
        encoding="utf-8",
    )
    if include_meta:
        (tmp_path / "meta.json").write_text(
            '{"statement": 5, "as_of_date": "2026-12-05", "params": {"auto_add_limit_inr": 30000}}',
            encoding="utf-8",
        )


def test_settings_fallback_holiday_dock_and_shipped_pallet(tmp_path: Path) -> None:
    _write_minimal_dataset(tmp_path, include_meta=False)
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(
        store=store,
        settings={
            "default_as_of_date": "2026-12-10",
            "default_auto_add_limit_inr": 15000.0,
        },
    )
    out = LoadLogisticsKpi().run(LoadLogisticsInput(), ctx).output

    assert out.as_of_date == "2026-12-10"
    assert out.auto_add_limit_inr == 15000.0

    # Holiday arrival (2026-10-02) has 120 wall minutes, 0 business minutes, and is flagged after-hours
    dock = store.query(
        "SELECT total_dock_minutes, business_dock_minutes, arrived_in_business_hours FROM clean.dock_events"
    )[0]
    assert dock["total_dock_minutes"] == 120.0
    assert dock["business_dock_minutes"] == 0.0
    assert dock["arrived_in_business_hours"] is False

    # Shipped pallet uses shipped_at (2026-11-25 - 2026-11-20 = 5 days), not as_of_date
    stor = store.query("SELECT storage_days, shipped_at FROM clean.storage")[0]
    assert stor["storage_days"] == 5
    assert stor["shipped_at"] == "2026-11-25"

    # Naive timestamp in task_log stays on its date without shifting via UTC
    task = store.query("SELECT task_date, task_code FROM clean.task_log")[0]
    assert task["task_date"] == "2026-10-15"
    assert task["task_code"] == "RELABEL"


def test_unknown_warehouse_logs_warning_instead_of_dropping_or_crashing(
    tmp_path: Path,
) -> None:
    _write_minimal_dataset(
        tmp_path,
        task_row="T0000001,WH99,CL01,2026-10-15T01:30:00+05:30,relabel,P000001,15,OP01",
        dock_row="D000001,TR00001,CL01,WH99,2026-10-05T10:00:00+05:30,D01,2026-10-05T10:05:00+05:30,2026-10-05T11:00:00+05:30",
        storage_row="P000001,CL01,WH99,2026-11-20,",
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(store=store)
    result = LoadLogisticsKpi().run(LoadLogisticsInput(), ctx)

    assert result.output.row_counts["task_log"] == 1
    assert result.output.row_counts["dock_events"] == 1
    assert result.output.row_counts["storage"] == 1
    assert any("WH99" in n for n in result.record.notes)
