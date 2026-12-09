"""build_knowledge_graph: construct a domain Knowledge Graph from tables and contracts.

Reusable graph builder for logistics contracts and operational entities:
  - Builds client, warehouse, contract, clause, and service nodes.
  - Links client -> contract (governed_by), client -> warehouse (operates_in),
    contract -> clause (has_clause), clause -> warehouse (applies_at),
    clause -> service (covers_service or excludes_service), and
    revision -> original clause (revises_clause).
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult
from contract.store import StoreError

CLAUSE_RE = re.compile(r"§\d+\.\d+")
WAREHOUSE_RE = re.compile(r"\bW(?:H)?\d{2}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MONEY_RE = re.compile(
    r"(?:(?:INR|Rs\.?|₹)\s*[0-9][0-9,]*(?:\.[0-9]+)?|[0-9][0-9,]*(?:\.[0-9]+)?\s*rupees\b)",
    re.IGNORECASE,
)
REPLACES_RE = re.compile(
    r"(?:replaces|amends|supersedes)\s+(?:clause\s+)?(§\d+\.\d+)",
    re.IGNORECASE,
)
SERVICE_CODES = (
    "relabel",
    "restack",
    "shrink_wrap",
    "rush_crossdock",
    "storage_past_free_days",
    "dock_time_past_free_time",
    "after_hours_receiving",
)
OPERATIONAL_TABLES = ("clean.task_log", "clean.dock_events", "clean.storage")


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


def _split_clause_chunks(text: str) -> list[tuple[str, str]]:
    """Collect distinct §n.m clause chunks across table, list, heading, and prose lines."""
    lines = text.splitlines()
    chunks: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()
        m = CLAUSE_RE.search(line)
        if not m:
            i += 1
            continue
        if stripped.startswith("|") or stripped.startswith("- "):
            chunks.append((m.group(0), line))
            i += 1
            continue
        if stripped.startswith("### "):
            buf = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i].lstrip()
                if nxt.startswith(("### ", "## ", "|")) or CLAUSE_RE.search(nxt):
                    break
                buf.append(lines[i])
                i += 1
            chunks.append((m.group(0), "\n".join(buf)))
            continue
        if not stripped.startswith("#"):
            buf = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i].lstrip()
                if not nxt or nxt.startswith(("#", "-", "|")) or CLAUSE_RE.search(nxt):
                    break
                buf.append(lines[i])
                i += 1
            chunks.append((m.group(0), "\n".join(buf)))
            continue
        i += 1
    return chunks


def _is_exclusion_clause(clean_text: str) -> bool:
    if MONEY_RE.search(clean_text):
        return False
    lower = clean_text.lower()
    return any(
        phrase in lower
        for phrase in (
            "included in",
            "not billed",
            "not charged",
            "no separate charge",
            "excluded from invoicing",
            "excluded from separate billing",
        )
    )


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

        # Client <-> Warehouse relationships from whichever clean operational tables exist
        existing_tables = set(ctx.store.tables())
        selects = [
            f"SELECT DISTINCT client_id, warehouse_id FROM {tbl}"
            for tbl in OPERATIONAL_TABLES
            if tbl in existing_tables
        ]
        if selects:
            pairs = ctx.store.query(" UNION ".join(selects))
            for p in pairs:
                cid, wid = str(p["client_id"]), str(p["warehouse_id"])
                if cid in seen_nodes and wid in seen_nodes:
                    add_edge(cid, wid, "operates_in")

        # Extract clause -> service / warehouse / revision links from contract markdown documents
        try:
            docs = ctx.store.documents(settings.contracts_folder)
        except StoreError as exc:
            ctx.note(f"contracts folder unavailable ({exc}); skipping clause edges")
            docs = []

        pending_revisions: list[tuple[str, str]] = []
        for doc in docs:
            cid = doc["id"]
            ctr_id = f"CTR:{cid}"
            if ctr_id not in seen_nodes:
                continue
            for cref, raw_chunk in _split_clause_chunks(doc["text"]):
                clean = raw_chunk.replace("**", "").replace("`", "")
                cl_node = f"{cid}:{cref}"
                svcs = [s for s in SERVICE_CODES if s in clean]
                whs = list(dict.fromkeys(WAREHOUSE_RE.findall(clean)))
                is_exclusion = _is_exclusion_clause(clean)
                rep_m = REPLACES_RE.search(clean)
                replaces_ref = rep_m.group(1) if rep_m else ""
                dates = DATE_RE.findall(clean)
                eff_from = dates[0] if (rep_m and dates) else ""

                add_node(
                    cl_node,
                    "clause",
                    {
                        "client_id": cid,
                        "clause_ref": cref,
                        "service_code": svcs[0] if svcs else "",
                        "warehouse_id": whs[0] if whs else "",
                        "is_exclusion": is_exclusion,
                        "replaces_clause": replaces_ref,
                        "effective_from": eff_from,
                    },
                )
                add_edge(ctr_id, cl_node, "has_clause")
                edge_type = "excludes_service" if is_exclusion else "covers_service"
                for svc in svcs:
                    add_edge(cl_node, f"SVC:{svc}", edge_type)
                for wid in whs:
                    if wid in seen_nodes:
                        add_edge(cl_node, wid, "applies_at")
                if replaces_ref:
                    pending_revisions.append((cl_node, f"{cid}:{replaces_ref}"))

        for src_node, tgt_node in pending_revisions:
            if src_node in seen_nodes and tgt_node in seen_nodes:
                add_edge(src_node, tgt_node, "revises_clause")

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
