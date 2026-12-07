"""parse_contract_rules: parse client markdown contracts into validated billing rules.

Stage 2 of the 3PL billing pipeline:
  - Parses §n.m clauses across varied markdown formats (tables, headings, bullets,
    and dated rate-change amendments).
  - Validates structured fields (service_code, rate, free_allowance, minimum_charge,
    business_hours, effective_from, exclusions) and repairs invalid clauses via
    ctx.model when configured.
  - Writes clean.contract_rules to the DuckDB store.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from contract.block import Block, BlockContext, BlockResult
from contract.model import Message, ModelError

SERVICE_CODES = (
    "relabel",
    "restack",
    "shrink_wrap",
    "rush_crossdock",
    "storage_past_free_days",
    "dock_time_past_free_time",
    "after_hours_receiving",
)
SERVICE_UNITS = {
    "relabel": "per pallet",
    "restack": "per pallet",
    "shrink_wrap": "per pallet",
    "rush_crossdock": "per pallet",
    "storage_past_free_days": "per pallet per calendar day",
    "dock_time_past_free_time": "per started hour",
    "after_hours_receiving": "per trailer",
}

CLAUSE_RE = re.compile(r"§\d+\.\d+")
WAREHOUSE_RE = re.compile(r"\bW(?:H)?\d{2}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MONEY_RE = re.compile(
    r"(?:(?:INR|Rs\.?|₹)\s*([0-9][0-9,]*(?:\.[0-9]+)?)|([0-9][0-9,]*(?:\.[0-9]+)?)\s*rupees\b)",
    re.IGNORECASE,
)


class ClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    name: str
    contract_file: str


class ParseContractsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clients: list[ClientIn]


class BillingRule(BaseModel):
    client_id: str
    clause_ref: str = Field(pattern=r"^§\d+\.\d+$")
    warehouse_id: str = "ALL"
    service_code: Literal[
        "relabel",
        "restack",
        "shrink_wrap",
        "rush_crossdock",
        "storage_past_free_days",
        "dock_time_past_free_time",
        "after_hours_receiving",
    ]
    unit: str
    rate: float = Field(gt=0)
    free_allowance: int = Field(default=0, ge=0)
    minimum_charge: float = Field(default=0.0, ge=0)
    business_hours: bool = False
    effective_from: str = "1900-01-01"
    replaces_clause: str | None = None
    exclusions: list[str] = Field(default_factory=lambda: ["warehouse_fault"])
    quote: str = ""


class ContractExtract(BaseModel):
    rules: list[BillingRule]


class ParseContractsOutput(BaseModel):
    rules: list[BillingRule]
    repaired_count: int
    failed_clauses: list[str]
    summary: str


class ParseContractsSettings(BaseModel):
    contracts_folder: str = "contracts"
    use_model_repair: bool = True


def _parse_money(text: str) -> float | None:
    m = MONEY_RE.search(text)
    if not m:
        return None
    raw = (m.group(1) or m.group(2) or "").replace(",", "").strip()
    return float(raw) if raw else None


def _parse_table_amount(cell: str) -> float:
    parsed = _parse_money(cell)
    if parsed is not None:
        return parsed
    cleaned = re.sub(r"[^0-9.]", "", cell)
    return float(cleaned or 0.0)


def _is_exclusion_clause(clean: str) -> bool:
    if _parse_money(clean) is not None:
        return False
    lower = clean.lower()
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


def _extract_service(text: str) -> str | None:
    lower = text.lower()
    for svc in SERVICE_CODES:
        if svc in lower:
            return svc
    return None


def _extract_int_after(pattern: str, text: str) -> int:
    m = re.search(pattern, text, re.IGNORECASE)
    return int(m.group(1)) if m else 0


def _extract_float_after(pattern: str, text: str) -> float:
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return 0.0
    return float(m.group(1).replace(",", ""))


def _parse_table_row(cid: str, line: str) -> BillingRule | None:
    cells = [c.strip().strip("`*") for c in line.strip().strip("|").split("|")]
    if len(cells) < 7 or not CLAUSE_RE.fullmatch(cells[0]):
        return None
    svc = _extract_service(cells[2])
    if svc is None:
        return None
    wh_m = WAREHOUSE_RE.search(cells[1])
    wid = wh_m.group(0) if wh_m else "ALL"
    rate = _parse_table_amount(cells[4])
    free = int(float(cells[5] or 0))
    minimum = _parse_table_amount(cells[6] or "0")
    cond = cells[7] if len(cells) > 7 else ""
    biz = "business_hours" in cond.lower()
    return BillingRule(
        client_id=cid,
        clause_ref=cells[0],
        warehouse_id=wid,
        service_code=svc,
        unit=cells[3] or SERVICE_UNITS[svc],
        rate=rate,
        free_allowance=free,
        minimum_charge=minimum,
        business_hours=biz,
        effective_from="1900-01-01",
        replaces_clause=None,
        exclusions=["warehouse_fault"],
        quote=line.strip(),
    )


def _parse_section_chunk(cid: str, chunk: str) -> BillingRule | None:
    clean = chunk.replace("**", "").replace("`", "")
    refs = CLAUSE_RE.findall(clean)
    if not refs:
        return None
    cref = refs[0]
    svc = _extract_service(clean)
    if svc is None:
        return None
    wh_m = WAREHOUSE_RE.search(clean)
    wid = wh_m.group(0) if wh_m else "ALL"

    replaces: str | None = None
    eff_from = "1900-01-01"
    rep_m = re.search(
        r"(?:replaces|amends|supersedes)\s+(?:clause\s+)?(§\d+\.\d+)",
        clean,
        re.IGNORECASE,
    )
    if rep_m:
        replaces = rep_m.group(1)
        dates = DATE_RE.findall(clean)
        if dates:
            eff_from = dates[0]

    rate = _parse_money(clean)
    if rate is None:
        return None
    free = (
        _extract_int_after(r"(?:free[_\s]+allowance)\s*[:=]?\s*(\d+)", clean)
        or _extract_int_after(r"free\s+(?:days|hours)\s*[:=]?\s*(\d+)", clean)
        or _extract_int_after(r"(\d+)\s+free\s+(?:calendar\s+)?(?:days|hours)", clean)
    )
    minimum = _extract_float_after(
        r"minimum(?:\s+charge)?\s*[:=]?\s*(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        clean,
    )
    biz = "business_hours" in clean.lower()
    quote = " ".join(line.strip() for line in clean.splitlines()[:3] if line.strip())
    return BillingRule(
        client_id=cid,
        clause_ref=cref,
        warehouse_id=wid,
        service_code=svc,
        unit=SERVICE_UNITS[svc],
        rate=rate,
        free_allowance=free,
        minimum_charge=minimum,
        business_hours=biz,
        effective_from=eff_from,
        replaces_clause=replaces,
        exclusions=["warehouse_fault"],
        quote=quote[:280],
    )


def _split_chunks(text: str) -> list[tuple[str, str]]:
    """Collect distinct §n.m clause chunks from table, list, heading, or prose markdown."""
    lines = text.splitlines()
    chunks: list[tuple[str, str]] = []
    in_included_section = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()
        if stripped.startswith("## "):
            in_included_section = "included service" in stripped.lower()
            i += 1
            continue
        if in_included_section:
            if stripped.startswith(("|", "### ")) or CLAUSE_RE.search(line):
                in_included_section = False
            else:
                i += 1
                continue
        if stripped.startswith("|") and CLAUSE_RE.search(line):
            cref = CLAUSE_RE.search(line)
            assert cref is not None
            chunks.append((cref.group(0), line))
            i += 1
            continue
        if stripped.startswith("### ") and CLAUSE_RE.search(line):
            cref = CLAUSE_RE.search(line)
            assert cref is not None
            buf = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i].lstrip()
                if nxt.startswith(("### ", "## ", "|")) or CLAUSE_RE.search(nxt):
                    break
                buf.append(lines[i])
                i += 1
            chunks.append((cref.group(0), "\n".join(buf)))
            continue
        if stripped.startswith("- ") and CLAUSE_RE.search(line):
            cref = CLAUSE_RE.search(line)
            assert cref is not None
            chunks.append((cref.group(0), line))
            i += 1
            continue
        # Prose paragraph containing §n.m
        if not stripped.startswith("#") and CLAUSE_RE.search(line):
            cref = CLAUSE_RE.search(line)
            assert cref is not None
            buf = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i].lstrip()
                if not nxt or nxt.startswith(("#", "-", "|")) or CLAUSE_RE.search(nxt):
                    break
                buf.append(lines[i])
                i += 1
            chunks.append((cref.group(0), "\n".join(buf)))
            continue
        i += 1
    return chunks


class ParseContractRules(Block[ParseContractsInput, ParseContractsOutput]):
    name = "parse_contract_rules"
    input_model = ParseContractsInput
    output_model = ParseContractsOutput
    settings_model = ParseContractsSettings

    def run(
        self, inputs: ParseContractsInput, ctx: BlockContext
    ) -> BlockResult[ParseContractsOutput]:
        settings = ParseContractsSettings.model_validate(ctx.settings)
        docs_by_id = {
            d["id"]: d for d in ctx.store.documents(settings.contracts_folder)
        }

        rules: list[BillingRule] = []
        repaired_count = 0
        failed_clauses: list[str] = []

        for client in inputs.clients:
            doc = docs_by_id.get(client.client_id)
            if doc is None:
                ctx.note(f"missing contract document for {client.client_id}")
                continue
            chunks = _split_chunks(doc["text"])
            client_rules: list[BillingRule] = []
            for cref, chunk in chunks:
                clean_chunk = chunk.replace("**", "").replace("`", "")
                if _is_exclusion_clause(clean_chunk):
                    continue
                parsed: BillingRule | None = None
                try:
                    if chunk.lstrip().startswith("|"):
                        parsed = _parse_table_row(client.client_id, chunk)
                    else:
                        parsed = _parse_section_chunk(client.client_id, chunk)
                    if parsed is not None:
                        parsed = BillingRule.model_validate(parsed.model_dump())
                except (ValidationError, ValueError):
                    parsed = None

                if (
                    parsed is None
                    and settings.use_model_repair
                    and ctx.model is not None
                ):
                    parsed = self._repair_with_model(client.client_id, cref, chunk, ctx)
                    if parsed is not None:
                        repaired_count += 1

                if parsed is None:
                    failed_clauses.append(f"{client.client_id}:{cref}")
                else:
                    client_rules.append(parsed)

            # Inherit allowance, minimum, and business_hours from original clause for rate revisions
            by_ref = {
                r.clause_ref: r for r in client_rules if r.replaces_clause is None
            }
            for r in client_rules:
                if r.replaces_clause and r.replaces_clause in by_ref:
                    orig = by_ref[r.replaces_clause]
                    if r.free_allowance == 0:
                        r.free_allowance = orig.free_allowance
                    if r.minimum_charge == 0.0:
                        r.minimum_charge = orig.minimum_charge
                    r.business_hours = r.business_hours or orig.business_hours
            rules.extend(client_rules)

        rows_for_store: list[dict[str, Any]] = [
            {
                "client_id": r.client_id,
                "clause_ref": r.clause_ref,
                "warehouse_id": r.warehouse_id,
                "service_code": r.service_code,
                "unit": r.unit,
                "rate": r.rate,
                "free_allowance": r.free_allowance,
                "minimum_charge": r.minimum_charge,
                "business_hours": r.business_hours,
                "effective_from": r.effective_from,
                "replaces_clause": r.replaces_clause or "",
                "exclusions": "|".join(r.exclusions),
                "quote": r.quote,
            }
            for r in rules
        ]
        if rows_for_store:
            ctx.store.write("clean.contract_rules", rows_for_store)

        summary = (
            f"Parsed {len(rules)} validated rules across {len(inputs.clients)} clients "
            f"(repaired={repaired_count}, failed={len(failed_clauses)})."
        )
        ctx.note(summary)
        return ctx.result(
            ParseContractsOutput(
                rules=rules,
                repaired_count=repaired_count,
                failed_clauses=failed_clauses,
                summary=summary,
            )
        )

    @staticmethod
    def _repair_with_model(
        client_id: str, clause_ref: str, chunk: str, ctx: BlockContext
    ) -> BillingRule | None:
        if ctx.model is None:
            return None
        prompt = (
            f"Extract and repair one structured 3PL billing rule for client {client_id}, "
            f"clause {clause_ref} from this contract snippet:\n\n{chunk}"
        )
        try:
            resp = ctx.model.complete(
                [
                    Message(
                        role="system",
                        content=(
                            "Extract exact billing terms. service_code must be one of: "
                            + ", ".join(SERVICE_CODES)
                        ),
                    ),
                    Message(role="user", content=prompt),
                ],
                schema=BillingRule,
                purpose=f"repair clause {client_id}:{clause_ref}",
            )
            return resp.parsed
        except ModelError as exc:
            ctx.note(f"repair failed for {client_id}:{clause_ref}: {exc}")
            return None
