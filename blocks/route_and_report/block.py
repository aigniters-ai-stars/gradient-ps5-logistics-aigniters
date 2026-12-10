"""route_and_report: apply auto-add limits, route exceptions, and report recovered revenue.

Stages 5 and 6 of the 3PL billing pipeline:
  - Routes each billable line with charge <= auto_add_limit_inr (25,000 INR) and
    matched_clause_count == 1 to `auto_added`; routes all other billable lines
    to `analyst` (exception queue, not an approval step).
  - Enforces zero duplicate source_refs across emitted lines.
  - Writes kpi.recovered_revenue_by_client and kpi.recovered_revenue_by_clause.
  - Writes draft invoice lines, analyst exception queue, and revenue report
    through ctx.outbox (planned in dry run, written in live run).
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from contract.block import Block, BlockContext, BlockResult
from contract.scoring import Evidence


class PricedDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_ref: str
    source_refs: list[str]
    client_id: str
    warehouse_id: str
    service_code: str
    clause_ref: str
    matched_clause_count: int
    qty: float
    rate: float
    charge: float
    billable: bool
    reason: str
    decided_by: str
    evidence: list[Evidence]


class RouteReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisions: list[PricedDecisionIn]
    auto_add_limit_inr: float = 25000.0


class InvoiceLineResult(BaseModel):
    """Record type 'lines' for research/results.json."""

    event_ref: str
    client_id: str
    service_code: str
    clause_ref: str
    charge: float
    route: Literal["auto_added", "analyst"]
    evidence: list[Evidence]


class RouteReportOutput(BaseModel):
    lines: list[InvoiceLineResult]
    auto_added_count: int
    analyst_count: int
    auto_added_inr: float
    analyst_inr: float
    total_recovered_inr: float
    by_client: dict[str, float]
    by_clause: dict[str, float]
    summary: str


class RouteReportSettings(BaseModel):
    limit_override_inr: float | None = Field(default=None, gt=0)
    currency: str = "INR"


class RouteAndReport(Block[RouteReportInput, RouteReportOutput]):
    name = "route_and_report"
    input_model = RouteReportInput
    output_model = RouteReportOutput
    settings_model = RouteReportSettings

    def run(
        self, inputs: RouteReportInput, ctx: BlockContext
    ) -> BlockResult[RouteReportOutput]:
        settings = RouteReportSettings.model_validate(ctx.settings)
        limit = (
            settings.limit_override_inr
            if settings.limit_override_inr is not None
            else inputs.auto_add_limit_inr
        )

        lines: list[InvoiceLineResult] = []
        seen_refs: set[str] = set()
        by_client: dict[str, float] = defaultdict(float)
        by_clause: dict[str, float] = defaultdict(float)
        auto_inr = 0.0
        analyst_inr = 0.0
        auto_count = 0
        analyst_count = 0

        for d in inputs.decisions:
            if not d.billable or d.charge <= 0 or not d.clause_ref:
                continue
            refs = d.source_refs or [d.event_ref]
            if any(ref in seen_refs for ref in refs):
                ctx.note(f"blocked duplicate billing for {d.event_ref}")
                continue
            seen_refs.update(refs)

            route: Literal["auto_added", "analyst"] = (
                "auto_added"
                if (d.charge <= limit and d.matched_clause_count == 1)
                else "analyst"
            )
            line = InvoiceLineResult(
                event_ref=d.event_ref,
                client_id=d.client_id,
                service_code=d.service_code,
                clause_ref=d.clause_ref,
                charge=round(d.charge, 2),
                route=route,
                evidence=d.evidence,
            )
            lines.append(line)

            if route == "auto_added":
                auto_count += 1
                auto_inr += line.charge
            else:
                analyst_count += 1
                analyst_inr += line.charge

            by_client[d.client_id] += line.charge
            by_clause[f"{d.client_id}:{d.clause_ref}"] += line.charge
            ctx.decide(
                line.event_ref,
                route,
                f"charge={line.charge:.2f} {settings.currency} (limit={limit:.0f}, clauses={d.matched_clause_count})",
            )

        client_rows: list[dict[str, Any]] = [
            {"client_id": cid, "recovered_inr": round(val, 2)}
            for cid, val in sorted(by_client.items())
        ]
        clause_rows: list[dict[str, Any]] = [
            {
                "client_id": key.split(":", 1)[0],
                "clause_ref": key.split(":", 1)[1],
                "recovered_inr": round(val, 2),
            }
            for key, val in sorted(by_clause.items(), key=lambda kv: -kv[1])
        ]
        if client_rows:
            ctx.store.write("kpi.recovered_revenue_by_client", client_rows)
        if clause_rows:
            ctx.store.write("kpi.recovered_revenue_by_clause", clause_rows)

        cur = settings.currency
        total_inr = round(auto_inr + analyst_inr, 2)
        report_lines = [
            "# 3PL Unbilled Revenue Recovery Report",
            "",
            f"- **Auto-add limit:** {cur} {limit:,.2f}",
            f"- **Auto-added lines:** {auto_count} ({cur} {auto_inr:,.2f})",
            f"- **Analyst exception queue:** {analyst_count} ({cur} {analyst_inr:,.2f})",
            f"- **Total recovered revenue:** {cur} {total_inr:,.2f}",
            "",
            "## Recovered Revenue by Client",
            "",
            f"| Client | Recovered ({cur}) |",
            "|---|---:|",
            *(f"| {r['client_id']} | {r['recovered_inr']:,.2f} |" for r in client_rows),
            "",
            "## Top Clauses by Recovered Revenue",
            "",
            f"| Client | Clause | Recovered ({cur}) |",
            "|---|---|---:|",
            *(
                f"| {r['client_id']} | {r['clause_ref']} | {r['recovered_inr']:,.2f} |"
                for r in clause_rows[:15]
            ),
        ]
        report_md = "\n".join(report_lines) + "\n"

        if ctx.outbox is not None:
            ctx.outbox.write(
                "auto_added_invoice_lines.json",
                json.dumps(
                    [
                        ln.model_dump(mode="json")
                        for ln in lines
                        if ln.route == "auto_added"
                    ],
                    indent=1,
                ),
            )
            ctx.outbox.write(
                "analyst_exception_queue.json",
                json.dumps(
                    [
                        ln.model_dump(mode="json")
                        for ln in lines
                        if ln.route == "analyst"
                    ],
                    indent=1,
                ),
            )
            ctx.outbox.write("revenue_recovery_report.md", report_md)

        ctx.note(
            f"Routed {len(lines)} lines: auto_added={auto_count} ({cur} {auto_inr:,.2f}), "
            f"analyst={analyst_count} ({cur} {analyst_inr:,.2f})."
        )
        return ctx.result(
            RouteReportOutput(
                lines=lines,
                auto_added_count=auto_count,
                analyst_count=analyst_count,
                auto_added_inr=round(auto_inr, 2),
                analyst_inr=round(analyst_inr, 2),
                total_recovered_inr=total_inr,
                by_client={k: round(v, 2) for k, v in sorted(by_client.items())},
                by_clause={k: round(v, 2) for k, v in sorted(by_clause.items())},
                summary=report_md,
            )
        )
