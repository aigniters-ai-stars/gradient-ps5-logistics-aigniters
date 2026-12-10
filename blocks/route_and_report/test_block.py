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


def test_hardened_routing_boundaries_cross_ref_dedup_and_evidence_fallback(
    tmp_path: Path,
) -> None:
    decisions = [
        # Valid line with primary evidence exactly at rounded limit -> auto_added
        PricedDecisionIn(
            event_ref="task:T10",
            source_refs=["task:T10", "note:N10"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=25000.004,
            charge=25000.004,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log.csv", id="T10", quote="RELABEL")],
        ),
        # Cross-ref duplicate (note:N10 already covered above) -> blocked
        PricedDecisionIn(
            event_ref="note:N10",
            source_refs=["note:N10"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=1200.0,
            charge=1200.0,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[
                Evidence(source="supervisor_notes.csv", id="N10", quote="relabel")
            ],
        ),
        # Missing primary evidence -> synthetic fallback citation and routed to analyst
        PricedDecisionIn(
            event_ref="task:T11",
            source_refs=["task:T11"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="restack",
            clause_ref="§2.1",
            matched_clause_count=1,
            qty=1.0,
            rate=1500.0,
            charge=1500.0,
            billable=True,
            reason="needs verification",
            decided_by="agent",
            evidence=[],
        ),
        # Missing required citation field -> skipped cleanly
        PricedDecisionIn(
            event_ref="task:T12",
            source_refs=["task:T12"],
            client_id="CL01",
            warehouse_id="WH01",
            service_code="",
            clause_ref="§1.1",
            matched_clause_count=1,
            qty=1.0,
            rate=500.0,
            charge=500.0,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log.csv", id="T12", quote="x")],
        ),
    ]
    ctx = make_context(dry_run=True, outbox_dir=tmp_path / "outbox")
    out = RouteAndReport().run(RouteReportInput(decisions=decisions), ctx).output

    by_ref = {ln.event_ref: ln for ln in out.lines}
    assert set(by_ref) == {"task:T10", "task:T11"}
    assert by_ref["task:T10"].route == "auto_added"
    assert by_ref["task:T10"].charge == 25000.0
    assert by_ref["task:T11"].route == "analyst"
    assert len(by_ref["task:T11"].evidence) == 1
    assert by_ref["task:T11"].evidence[0].source == "agent"
