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
    assert len(graph.neighbors("CL01:§1.1", edge_type="applies_at")) == 1


def test_distinguishes_exclusions_revisions_multiline_and_warehouses(
    tmp_path: Path,
) -> None:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "CL02.md").write_text(
        "# Warehousing services agreement: Brightkettle (CL02)\n"
        "## Exclusions\n"
        "§9.1 Services `relabel` and `rush_crossdock` at WH01 and WH02 are included in\n"
        "the base management fee and are not billed separately.\n"
        "## Clauses\n"
        "### §3.1 `shrink_wrap` (WH01)\n"
        "- Rate: INR 250.00 per pallet\n"
        "| §4.1 | WH02 | `restack` | per pallet | 400.00 | 0 | 0.00 | ok |\n"
        "## Rate revisions\n"
        "§8.1 Effective 2026-10-15, replaces §3.1 for `shrink_wrap` at WH01: new rate INR 290.00.\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL02,Brightkettle,contracts/CL02.md\n",
        encoding="utf-8",
    )
    (tmp_path / "warehouses.csv").write_text(
        "warehouse_id,tz,open_time,close_time,holidays\n"
        "WH01,Asia/Kolkata,08:00,20:00,2026-10-02\n"
        "WH02,Asia/Dubai,08:30,18:30,2026-10-23\n",
        encoding="utf-8",
    )

    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(store=store)
    out = (
        BuildKnowledgeGraph()
        .run(
            BuildKnowledgeGraphInput(
                clients=[
                    ClientIn(
                        client_id="CL02",
                        name="Brightkettle",
                        contract_file="contracts/CL02.md",
                    )
                ],
                warehouses=[
                    WarehouseIn(
                        warehouse_id="WH01",
                        tz="Asia/Kolkata",
                        open_time="08:00",
                        close_time="20:00",
                    ),
                    WarehouseIn(
                        warehouse_id="WH02",
                        tz="Asia/Dubai",
                        open_time="08:30",
                        close_time="18:30",
                    ),
                ],
            ),
            ctx,
        )
        .output
    )

    graph = Graph(GraphFile.model_validate(out.graph_data))
    # Multiline exclusion links both services with excludes_service and both warehouses
    exc_node = graph.node("CL02:§9.1")
    assert exc_node["props"]["is_exclusion"] is True
    assert len(graph.neighbors("CL02:§9.1", edge_type="excludes_service")) == 2
    assert len(graph.neighbors("CL02:§9.1", edge_type="covers_service")) == 0
    assert {n["id"] for n in graph.neighbors("CL02:§9.1", edge_type="applies_at")} == {
        "WH01",
        "WH02",
    }

    # Multiline ### header links service + warehouse cleanly
    assert [
        n["id"] for n in graph.neighbors("CL02:§3.1", edge_type="covers_service")
    ] == ["SVC:shrink_wrap"]
    assert [n["id"] for n in graph.neighbors("CL02:§3.1", edge_type="applies_at")] == [
        "WH01"
    ]

    # Revision links to original clause with effective date
    rev = graph.node("CL02:§8.1")
    assert rev["props"]["replaces_clause"] == "§3.1"
    assert rev["props"]["effective_from"] == "2026-10-15"
    assert [
        n["id"]
        for n in graph.neighbors(
            "CL02:§8.1", edge_type="revises_clause", direction="out"
        )
    ] == ["CL02:§3.1"]


def test_runs_gracefully_without_operational_tables_or_contracts() -> None:
    store = Store(dry_run=True)
    out = (
        BuildKnowledgeGraph()
        .run(
            BuildKnowledgeGraphInput(
                clients=[
                    ClientIn(
                        client_id="CL01",
                        name="Acme",
                        contract_file="contracts/CL01.md",
                    )
                ],
                warehouses=[
                    WarehouseIn(
                        warehouse_id="WH01",
                        tz="Asia/Kolkata",
                        open_time="08:00",
                        close_time="20:00",
                    )
                ],
            ),
            make_context(store=store),
        )
        .output
    )
    graph = Graph(GraphFile.model_validate(out.graph_data))
    assert len(graph.neighbors("CL01", edge_type="governed_by")) == 1
    assert out.node_count >= 9  # 1 client + 1 contract + 1 warehouse + 7 services = 10


def test_custom_domain_ids_and_revision_table_without_hardcoding(
    tmp_path: Path,
) -> None:
    (tmp_path / "agreements").mkdir()
    (tmp_path / "agreements" / "ACME.md").write_text(
        "# Service Agreement ACME\n"
        "| §1.1 | HUB_NORTH | `custom_audit` | per order | 500.00 |\n"
        "| §8.1 | §1.1 | 2026-10-15 | `custom_audit` | HUB_NORTH | 650.00 |\n",
        encoding="utf-8",
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    out = (
        BuildKnowledgeGraph()
        .run(
            BuildKnowledgeGraphInput(
                clients=[
                    ClientIn(
                        client_id="ACME",
                        name="Acme Corp",
                        contract_file="agreements/ACME.md",
                    )
                ],
                warehouses=[
                    WarehouseIn(
                        warehouse_id="HUB_NORTH",
                        tz="UTC",
                        open_time="09:00",
                        close_time="17:00",
                    )
                ],
            ),
            make_context(
                store=store,
                settings={
                    "contracts_folder": "agreements",
                    "service_codes": ["custom_audit"],
                    "operational_tables": [],
                },
            ),
        )
        .output
    )
    graph = Graph(GraphFile.model_validate(out.graph_data))
    assert [n["id"] for n in graph.neighbors("ACME:§1.1", edge_type="applies_at")] == [
        "HUB_NORTH"
    ]
    assert [
        n["id"] for n in graph.neighbors("ACME:§1.1", edge_type="covers_service")
    ] == ["SVC:custom_audit"]
    assert [
        n["id"]
        for n in graph.neighbors(
            "ACME:§8.1", edge_type="revises_clause", direction="out"
        )
    ] == ["ACME:§1.1"]
