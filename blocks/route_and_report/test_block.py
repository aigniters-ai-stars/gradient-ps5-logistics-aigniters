from __future__ import annotations

import json
from pathlib import Path

from contract.block import make_context
from contract.scoring import Evidence
from contract.store import Store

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


def test_over_limit_multi_clause_override_and_live_outputs(tmp_path: Path) -> None:
    def decision(
        event_ref: str,
        *,
        charge: float,
        clauses: int = 1,
        client_id: str = "CL01",
    ) -> PricedDecisionIn:
        return PricedDecisionIn(
            event_ref=event_ref,
            source_refs=[event_ref],
            client_id=client_id,
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=clauses,
            qty=1.0,
            rate=charge,
            charge=charge,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log.csv", id=event_ref, quote="relabel")],
        )

    decisions = [
        decision("task:T20", charge=15000.0, clauses=1, client_id="CL01"),
        decision("task:T21", charge=25000.01, clauses=1, client_id="CL02"),
        decision("task:T22", charge=5000.0, clauses=2, client_id="CL01"),
    ]

    # 1. Default limit 25,000 INR: T20 auto_added, T21 (25,000.01) & T22 (2 clauses) -> analyst
    store = Store(dry_run=False)
    outbox = tmp_path / "outbox"
    ctx_live = make_context(store=store, dry_run=False, outbox_dir=outbox)
    out = (
        RouteAndReport()
        .run(
            RouteReportInput(decisions=decisions, auto_add_limit_inr=25000.0), ctx_live
        )
        .output
    )
    by_ref = {ln.event_ref: ln for ln in out.lines}
    assert by_ref["task:T20"].route == "auto_added"
    assert by_ref["task:T21"].route == "analyst"
    assert by_ref["task:T22"].route == "analyst"
    assert out.auto_added_count == 1
    assert out.analyst_count == 2

    # Verify live outbox files & DuckDB kpi.* tables written
    auto_json = json.loads((outbox / "auto_added_invoice_lines.json").read_text())
    analyst_json = json.loads((outbox / "analyst_exception_queue.json").read_text())
    assert [ln["event_ref"] for ln in auto_json] == ["task:T20"]
    assert {ln["event_ref"] for ln in analyst_json} == {"task:T21", "task:T22"}
    assert (outbox / "revenue_recovery_report.md").is_file()

    by_client = {
        r["client_id"]: r["recovered_inr"]
        for r in store.query("SELECT * FROM kpi.recovered_revenue_by_client")
    }
    assert by_client == {"CL01": 20000.0, "CL02": 25000.01}

    # 2. limit_override_inr=10000 forces T20 (15,000) into analyst too
    ctx_override = make_context(
        dry_run=True,
        outbox_dir=tmp_path / "outbox2",
        settings={"limit_override_inr": 10000.0},
    )
    out_ov = (
        RouteAndReport()
        .run(
            RouteReportInput(decisions=[decisions[0]], auto_add_limit_inr=25000.0),
            ctx_override,
        )
        .output
    )
    assert out_ov.auto_added_count == 0
    assert out_ov.analyst_count == 1


def test_over_limit_multi_clause_override_and_live_outputs(tmp_path: Path) -> None:
    def decision(
        event_ref: str,
        *,
        charge: float,
        clauses: int = 1,
        client_id: str = "CL01",
    ) -> PricedDecisionIn:
        return PricedDecisionIn(
            event_ref=event_ref,
            source_refs=[event_ref],
            client_id=client_id,
            warehouse_id="WH01",
            service_code="relabel",
            clause_ref="§1.1",
            matched_clause_count=clauses,
            qty=1.0,
            rate=charge,
            charge=charge,
            billable=True,
            reason="billable",
            decided_by="rules",
            evidence=[Evidence(source="task_log.csv", id=event_ref, quote="relabel")],
        )

    decisions = [
        decision("task:T20", charge=15000.0, clauses=1, client_id="CL01"),
        decision("task:T21", charge=25000.01, clauses=1, client_id="CL02"),
        decision("task:T22", charge=5000.0, clauses=2, client_id="CL01"),
    ]

    # 1. Default limit 25,000 INR: T20 auto_added, T21 (25,000.01) & T22 (2 clauses) -> analyst
    store = Store(dry_run=False)
    outbox = tmp_path / "outbox"
    ctx_live = make_context(store=store, dry_run=False, outbox_dir=outbox)
    out = (
        RouteAndReport()
        .run(RouteReportInput(decisions=decisions, auto_add_limit_inr=25000.0), ctx_live)
        .output
    )
    by_ref = {ln.event_ref: ln for ln in out.lines}
    assert by_ref["task:T20"].route == "auto_added"
    assert by_ref["task:T21"].route == "analyst"
    assert by_ref["task:T22"].route == "analyst"
    assert out.auto_added_count == 1
    assert out.analyst_count == 2

    # Verify live outbox files & DuckDB kpi.* tables written
    auto_json = json.loads((outbox / "auto_added_invoice_lines.json").read_text())
    analyst_json = json.loads((outbox / "analyst_exception_queue.json").read_text())
    assert [ln["event_ref"] for ln in auto_json] == ["task:T20"]
    assert {ln["event_ref"] for ln in analyst_json} == {"task:T21", "task:T22"}
    assert (outbox / "revenue_recovery_report.md").is_file()

    by_client = {
        r["client_id"]: r["recovered_inr"]
        for r in store.query("SELECT * FROM kpi.recovered_revenue_by_client")
    }
    assert by_client == {"CL01": 20000.0, "CL02": 25000.01}

    # 2. limit_override_inr=10000 forces T20 (15,000) into analyst too
    ctx_override = make_context(
        dry_run=True,
        outbox_dir=tmp_path / "outbox2",
        settings={"limit_override_inr": 10000.0},
    )
    out_ov = (
        RouteAndReport()
        .run(
            RouteReportInput(decisions=[decisions[0]], auto_add_limit_inr=25000.0),
            ctx_override,
        )
        .output
    )
    assert out_ov.auto_added_count == 0
    assert out_ov.analyst_count == 1
