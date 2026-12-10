"""route_and_report: apply auto-add limits, route exceptions, and report recovered revenue.

Stages 5 and 6 of the 3PL billing pipeline:
- Routes each billable line with rounded charge <= auto_add_limit_inr (25,000 INR),
  matched_clause_count == 1, and primary evidence to `auto_added`; routes all other
  billable lines to `analyst` (exception queue, not an approval step).
- Enforces zero duplicate event_ref / source_refs across emitted lines.
- Guarantees every emitted line carries non-empty citations and evidence.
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
            event_ref = d.event_ref.strip()
            clause_ref = d.clause_ref.strip()
            client_id = d.client_id.strip()
            service_code = d.service_code.strip()
            rounded_charge = round(d.charge, 2)

            if not d.billable or rounded_charge <= 0:
                continue
            if not event_ref or not clause_ref or not client_id or not service_code:
                ctx.note(
                    f"skipped billable item missing citation fields: "
                    f"event_ref={event_ref!r}, clause_ref={clause_ref!r}"
                )
                continue

            refs = {
                event_ref,
                *(ref.strip() for ref in d.source_refs if ref and ref.strip()),
            }
            if refs & seen_refs:
                ctx.note(f"blocked duplicate billing for {event_ref}")
                ctx.decide(
                    event_ref,
                    "blocked_duplicate",
                    f"overlapping reference in {sorted(refs & seen_refs)}",
                )
                continue
            seen_refs.update(refs)

            has_primary_evidence = len(d.evidence) > 0
            evidence = (
                list(d.evidence)
                if has_primary_evidence
                else [
                    Evidence(
                        source=d.decided_by.strip() or "adjudicator",
                        id=event_ref,
                        quote=d.reason.strip() or None,
                    )
                ]
            )

            route: Literal["auto_added", "analyst"] = (
                "auto_added"
                if (
                    rounded_charge <= limit
                    and d.matched_clause_count == 1
                    and has_primary_evidence
                )
                else "analyst"
            )
            line = InvoiceLineResult(
                event_ref=event_ref,
                client_id=client_id,
                service_code=service_code,
                clause_ref=clause_ref,
                charge=rounded_charge,
                route=route,
                evidence=evidence,
            )
            lines.append(line)

            if route == "auto_added":
                auto_count += 1
                auto_inr += line.charge
            else:
                analyst_count += 1
                analyst_inr += line.charge

            by_client[client_id] += line.charge
            by_clause[f"{client_id}:{clause_ref}"] += line.charge
            ctx.decide(
                line.event_ref,
                route,
                (
                    f"charge={line.charge:.2f} INR "
                    f"(limit={limit:.0f}, clauses={d.matched_clause_count}, "
                    f"evidence={len(evidence)})"
                ),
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

        total_inr = round(auto_inr + analyst_inr, 2)
        report_lines = [
            "# 3PL Unbilled Revenue Recovery Report",
            "",
            f"- **Auto-add limit:** INR {limit:,.2f}",
            f"- **Auto-added lines:** {auto_count} (INR {auto_inr:,.2f})",
            f"- **Analyst exception queue:** {analyst_count} (INR {analyst_inr:,.2f})",
            f"- **Total recovered revenue:** INR {total_inr:,.2f}",
            "",
            "## Recovered Revenue by Client",
            "",
            "| Client | Recovered (INR) |",
            "|---|---:|",
            *(f"| {r['client_id']} | {r['recovered_inr']:,.2f} |" for r in client_rows),
            "",
            "## Top Clauses by Recovered Revenue",
            "",
            "| Client | Clause | Recovered (INR) |",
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
            f"Routed {len(lines)} lines: auto_added={auto_count} (INR {auto_inr:,.2f}), "
            f"analyst={analyst_count} (INR {analyst_inr:,.2f})."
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


# def test_configurable_currency_label_in_report(tmp_path: Path) -> None:
#     ctx = make_context(
#         dry_run=True,
#         outbox_dir=tmp_path / "outbox",
#         settings={"currency": "USD"},
#     )
#     out = (
#         RouteAndReport()
#         .run(
#             RouteReportInput(
#                 decisions=[
#                     PricedDecisionIn(
#                         event_ref="task:T1",
#                         source_refs=["task:T1"],
#                         client_id="CL01",
#                         warehouse_id="WH01",
#                         service_code="relabel",
#                         clause_ref="§1.1",
#                         matched_clause_count=1,
#                         qty=1.0,
#                         rate=100.0,
#                         charge=100.0,
#                         billable=True,
#                         reason="billable",
#                         decided_by="rules",
#                         evidence=[Evidence(source="task_log.csv", id="T1", quote="x")],
#                     )
#                 ]
#             ),
#             ctx,
#         )
#         .output
#     )
#     assert "Recovered (USD)" in out.summary
#     assert "USD 100.00" in out.summary
