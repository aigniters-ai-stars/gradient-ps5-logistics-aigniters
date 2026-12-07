from __future__ import annotations

from pathlib import Path

from contract.block import make_context
from contract.store import Store

from .block import LoadLogisticsInput, LoadLogisticsKpi


def test_builds_clean_and_kpi_tables(tmp_path: Path) -> None:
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

    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(store=store)
    out = LoadLogisticsKpi().run(LoadLogisticsInput(), ctx).output

    assert out.as_of_date == "2026-12-01"
    assert out.auto_add_limit_inr == 25000.0
    docks = store.query(
        "SELECT total_dock_minutes, business_dock_minutes, arrived_in_business_hours FROM clean.dock_events"
    )
    assert docks[0]["total_dock_minutes"] == 840.0
    assert docks[0]["business_dock_minutes"] == 120.0
    assert docks[0]["arrived_in_business_hours"] is True

    stor = store.query("SELECT storage_days, received_at FROM clean.storage")
    assert stor[0]["storage_days"] == 11
    assert stor[0]["received_at"] == "2026-11-20"
    tasks = store.query("SELECT task_date FROM clean.task_log")
    assert (
        tasks[0]["task_date"] == "2026-10-15"
    )  # local +05:30 date, not UTC 2026-10-14!

    assert out.row_counts["task_log"] == 1
    assert out.row_counts["dock_events"] == 1
    assert len(store.query("SELECT * FROM kpi.task_labour_summary")) == 1
    assert len(store.query("SELECT * FROM kpi.dock_summary")) == 1
    assert len(store.query("SELECT * FROM kpi.storage_summary")) == 1
