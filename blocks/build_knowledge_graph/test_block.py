from __future__ import annotations

from pathlib import Path

from contract.block import make_context
from contract.graph import Graph, GraphFile
from contract.store import Store

from .block import (
    BuildKnowledgeGraph,
    BuildKnowledgeGraphInput,
    ClientIn,
    WarehouseIn,
)


def test_builds_entity_and_clause_graph(tmp_path: Path) -> None:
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
        "T0000001,WH01,CL01,2026-10-15T10:00:00+05:30,RELABEL,P000001,20,OP01\n",
        encoding="utf-8",
    )
    (tmp_path / "dock_events.csv").write_text(
        "dock_event_id,trailer_id,client_id,warehouse_id,arrived_at,door,unload_start,unload_end\n",
        encoding="utf-8",
    )
    (tmp_path / "storage.csv").write_text(
        "pallet_id,client_id,warehouse_id,received_at,shipped_at\n",
        encoding="utf-8",
    )

    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    store.write_query("clean.task_log", "SELECT * FROM raw.task_log")
    store.write_query("clean.dock_events", "SELECT * FROM raw.dock_events")
    store.write_query("clean.storage", "SELECT * FROM raw.storage")

    ctx = make_context(store=store)
    out = (
        BuildKnowledgeGraph()
        .run(
            BuildKnowledgeGraphInput(
                clients=[
                    ClientIn(
                        client_id="CL01", name="Acme", contract_file="contracts/CL01.md"
                    )
                ],
                warehouses=[
                    WarehouseIn(
                        warehouse_id="WH01",
                        tz="Asia/Kolkata",
                        open_time="08:00",
                        close_time="20:00",
                        holidays=["2026-10-02"],
                    )
                ],
            ),
            ctx,
        )
        .output
    )

    graph = Graph(GraphFile.model_validate(out.graph_data))
    assert out.node_count == len(out.graph_data["nodes"])
    assert out.edge_count == len(out.graph_data["edges"])
    assert len(graph.neighbors("CL01", edge_type="governed_by")) == 1
    assert len(graph.neighbors("CL01", edge_type="operates_in")) == 1
    assert len(graph.neighbors("CL01:§1.1", edge_type="covers_service")) == 1
