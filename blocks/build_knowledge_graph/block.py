"""build_knowledge_graph: construct a domain Knowledge Graph from entities and contracts.

Reusable graph builder across use cases:
  - Builds client, warehouse/site, contract, clause, and service/category nodes.
  - Links client -> contract (governed_by), client -> warehouse (operates_in),
    contract -> clause (has_clause), clause -> warehouse (applies_at),
    clause -> service (covers_service or excludes_service), and
    revision -> original clause (revises_clause).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult
from contract.store import StoreError

CLAUSE_RE = re.compile(r"§\d+\.\d+")
WAREHOUSE_FALLBACK_RE = re.compile(r"\bW(?:H)?\d+\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TABLE_NAME_RE = re.compile(r"^(raw|clean|kpi)\.[a-z_][a-z0-9_]*$")
MONEY_RE = re.compile(
    r"(?:(?:INR|Rs\.?|₹)\s*[0-9][0-9,]*(?:\.[0-9]+)?|[0-9][0-9,]*(?:\.[0-9]+)?\s*rupees\b)",
    re.IGNORECASE,
)
REPLACES_RE = re.compile(
    r"(?:replaces|amends|supersedes)\s+(?:clause\s+)?(§\d+\.\d+)",
    re.IGNORECASE,
)
DEFAULT_SERVICE_CODES = [
    "relabel",
    "restack",
    "shrink_wrap",
    "rush_crossdock",
    "storage_past_free_days",
    "dock_time_past_free_time",
    "after_hours_receiving",
]
DEFAULT_OPERATIONAL_TABLES = [
    "clean.task_log",
    "clean.dock_events",
    "clean.storage",
]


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
    service_codes: list[str] = Field(
        default_factory=lambda: list(DEFAULT_SERVICE_CODES)
    )
    operational_tables: list[str] = Field(
        default_factory=lambda: list(DEFAULT_OPERATIONAL_TABLES)
    )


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
            "covered by",
            "not billed",
            "not charged",
            "no separate charge",
            "no additional charge",
            "excluded from invoicing",
            "excluded from separate billing",
        )
    )


def _extract_warehouse_ids(clean_text: str, known_warehouses: list[str]) -> list[str]:
    found: list[str] = []
    for wid in known_warehouses:
        if re.search(rf"\b{re.escape(wid)}\b", clean_text):
            found.append(wid)
    if found:
        return list(dict.fromkeys(found))
    return list(dict.fromkeys(WAREHOUSE_FALLBACK_RE.findall(clean_text)))


def _extract_revision_target(clean_text: str, cref: str) -> tuple[str, str]:
    dates = DATE_RE.findall(clean_text)
    rep_m = REPLACES_RE.search(clean_text)
    if rep_m:
        return rep_m.group(1), (dates[0] if dates else "")
    refs = CLAUSE_RE.findall(clean_text)
    if len(refs) >= 2 and refs[1] != cref and dates:
        return refs[1], dates[0]
    return "", ""


class BuildKnowledgeGraph(Block[BuildKnowledgeGraphInput, BuildKnowledgeGraphOutput]):
    name = "build_knowledge_graph"
    input_model = BuildKnowledgeGraphInput
    output_model = BuildKnowledgeGraphOutput
    settings_model = BuildKnowledgeGraphSettings

    def run(
        self, inputs: BuildKnowledgeGraphInput, ctx: BlockContext
    ) -> BlockResult[BuildKnowledgeGraphOutput]:
        settings = BuildKnowledgeGraphSettings.model_validate(ctx.settings)
        known_wh_ids = [w.warehouse_id for w in inputs.warehouses]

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
        for svc in settings.service_codes:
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

        # Client <-> Warehouse relationships from whichever operational tables exist
        existing_tables = set(ctx.store.tables())
        selects = [
            f"SELECT DISTINCT client_id, warehouse_id FROM {tbl} "
            "WHERE client_id IS NOT NULL AND warehouse_id IS NOT NULL"
            for tbl in settings.operational_tables
            if TABLE_NAME_RE.match(tbl) and tbl in existing_tables
        ]
        if selects:
            pairs = ctx.store.query(" UNION ".join(selects))
            for p in pairs:
                cid, wid = str(p["client_id"]), str(p["warehouse_id"])
                if cid in seen_nodes and wid in seen_nodes:
                    add_edge(cid, wid, "operates_in")

        # Extract clause -> service / warehouse / revision links from contract markdown documents
        docs_by_folder: dict[str, dict[str, dict[str, Any]]] = {}
        folders = {settings.contracts_folder}
        for c in inputs.clients:
            if c.contract_file:
                parent = str(Path(c.contract_file).parent)
                if parent not in ("", "."):
                    folders.add(parent)
        for folder in sorted(folders):
            try:
                docs_by_folder[folder] = {
                    d["id"]: d for d in ctx.store.documents(folder)
                }
            except StoreError as exc:
                ctx.note(f"contracts folder unavailable ({exc}); skipping clause edges")
                docs_by_folder[folder] = {}

        pending_revisions: list[tuple[str, str]] = []
        for c in inputs.clients:
            cid = c.client_id
            ctr_id = f"CTR:{cid}"
            contract_path = Path(c.contract_file) if c.contract_file else None
            folder = (
                str(contract_path.parent)
                if contract_path and str(contract_path.parent) not in ("", ".")
                else settings.contracts_folder
            )
            doc = docs_by_folder.get(folder, {}).get(cid)
            if doc is None and contract_path is not None:
                doc = docs_by_folder.get(folder, {}).get(contract_path.stem)
            if doc is None:
                doc = docs_by_folder.get(settings.contracts_folder, {}).get(cid)
            if doc is None:
                continue
            for cref, raw_chunk in _split_clause_chunks(doc["text"]):
                clean = raw_chunk.replace("**", "").replace("`", "")
                lower_clean = clean.lower()
                cl_node = f"{cid}:{cref}"
                svcs = [s for s in settings.service_codes if s.lower() in lower_clean]
                whs = _extract_warehouse_ids(clean, known_wh_ids)
                is_exclusion = _is_exclusion_clause(clean)
                replaces_ref, eff_from = _extract_revision_target(clean, cref)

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
