"""build_knowledge_graph: construct a domain Knowledge Graph from tables and contracts.

Reusable graph builder for logistics contracts and operational entities:
  - Builds client, warehouse, contract, clause, and service nodes.
  - Links client -> contract (governed_by), client -> warehouse (operates_in),
    contract -> clause (has_clause), and clause -> service (covers_service).
"""

from __future__ import annotations

import re
from typing import Any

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


class ClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    name: str
    contract_file: str


class WarehouseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warehouse_id: str
    tz: str
    open_time: str
    close_time: str
    holidays: list[str] = Field(default_factory=list)


class BuildKnowledgeGraphInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clients: list[ClientIn]
    warehouses: list[WarehouseIn]


class BuildKnowledgeGraphOutput(BaseModel):
    graph_data: dict[str, Any]
    node_count: int
    edge_count: int
    summary: str


class BuildKnowledgeGraphSettings(BaseModel):
    contracts_folder: str = "contracts"


class BuildKnowledgeGraph(Block[BuildKnowledgeGraphInput, BuildKnowledgeGraphOutput]):
    name = "build_knowledge_graph"
    input_model = BuildKnowledgeGraphInput
    output_model = BuildKnowledgeGraphOutput
    settings_model = BuildKnowledgeGraphSettings

    def run(
        self, inputs: BuildKnowledgeGraphInput, ctx: BlockContext
    ) -> BlockResult[BuildKnowledgeGraphOutput]:
        settings = BuildKnowledgeGraphSettings.model_validate(ctx.settings)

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

        for w in inputs.warehouses:
            add_node(
                w.warehouse_id,
                "warehouse",
                {"tz": w.tz, "open_time": w.open_time, "close_time": w.close_time},
            )
        for svc in SERVICE_CODES:
            add_node(f"SVC:{svc}", "service", {"service_code": svc})
        for c in inputs.clients:
            add_node(
                c.client_id,
                "client",
                {"name": c.name, "contract_file": c.contract_file},
            )
            ctr_id = f"CTR:{c.client_id}"
            add_node(ctr_id, "contract", {"client_id": c.client_id})
            add_edge(c.client_id, ctr_id, "governed_by")

        # Client <-> Warehouse relationships from clean operational logs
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
        docs = ctx.store.documents(settings.contracts_folder)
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

        graph_data = {"nodes": nodes, "edges": edges}
        summary = (
            f"Built Knowledge Graph with {len(nodes)} nodes and {len(edges)} edges."
        )
        ctx.note(summary)
        return ctx.result(
            BuildKnowledgeGraphOutput(
                graph_data=graph_data,
                node_count=len(nodes),
                edge_count=len(edges),
                summary=summary,
            )
        )
