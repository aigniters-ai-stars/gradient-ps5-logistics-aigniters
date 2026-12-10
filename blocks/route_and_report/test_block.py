from __future__ import annotations

from pathlib import Path

from contract.block import make_context
from contract.scoring import Evidence

from .block import PricedDecisionIn, RouteAndReport, RouteReportInput


def test_routes_within_limit_and_blocks_duplicates(tmp_path: Path) -> None:
    decisions = [
        PricedDecisionIn(
            event_ref="task:T1",
            source_refs=["task:T1"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=200.0,
            charge=1200.0,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log", id="T1", quote="RELABEL")],
        ),
        # Above 25,000 -> analyst
        PricedDecisionIn(
            event_ref="note:N2",
            source_refs=["note:N2"],
            client_id="CL02",
            warehouse_id="WH01",
            service_code="restack",
            clause_ref="§2.1",
            matched_clause_count=1,
            qty=100.0,
            rate=300.0,
            charge=30000.0,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="supervisor_notes", id="N2", quote="restack")],
        ),
        # Duplicate ref -> skipped
        PricedDecisionIn(
            event_ref="task:T1",
            source_refs=["task:T1"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=200.0,
            charge=1200.0,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log", id="T1", quote="RELABEL")],
        ),
        # Non-billable -> ignored
        PricedDecisionIn(
            event_ref="task:T3",
            source_refs=["task:T3"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=0.0,
            charge=0.0,
            billable=False,
            reason="warehouse_fault",
            decided_by="agent",
            evidence=[Evidence(source="task_log", id="T3", quote="fault")],
        ),
    ]
    ctx = make_context(dry_run=True, outbox_dir=tmp_path / "outbox")
    out = RouteAndReport().run(RouteReportInput(decisions=decisions), ctx).output

    assert len(out.lines) == 2
    assert out.auto_added_count == 1
    assert out.analyst_count == 1
    assert out.auto_added_inr == 1200.0
    assert out.analyst_inr == 30000.0
    assert out.total_recovered_inr == 31200.0
    assert not (tmp_path / "outbox").exists()  # dry run writes nothing


def test_configurable_currency_label_in_report(tmp_path: Path) -> None:
    ctx = make_context(
        dry_run=True,
        outbox_dir=tmp_path / "outbox",
        settings={"currency": "USD"},
    )
    out = (
        RouteAndReport()
        .run(
            RouteReportInput(
                decisions=[
                    PricedDecisionIn(
                        event_ref="task:T1",
                        source_refs=["task:T1"],
                        client_id="CL01",
                        warehouse_id="WH01",
                        service_code="relabel",
                        clause_ref="§1.1",
                        matched_clause_count=1,
                        qty=1.0,
                        rate=100.0,
                        charge=100.0,
                        billable=True,
                        reason="billable",
                        decided_by="rules",
                        evidence=[Evidence(source="task_log.csv", id="T1", quote="x")],
                    )
                ]
            ),
            ctx,
        )
        .output
    )
    assert "Recovered (USD)" in out.summary
    assert "USD 100.00" in out.summary
