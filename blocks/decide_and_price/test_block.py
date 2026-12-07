from __future__ import annotations

import json

from contract.block import make_context
from contract.model import FakeModel
from contract.store import Store

from .block import (
    CandidateIn,
    DecideAndPrice,
    DecidePriceInput,
    FaultNoticeIn,
    RuleIn,
)


def _store() -> Store:
    store = Store(dry_run=True)
    store.load_rows(
        "raw.invoice_lines",
        [
            {
                "invoice_line_id": "INV1",
                "client_id": "CL01",
                "period": "2026-10",
                "service_code": "relabel",
                "qty": 1.0,
                "rate": 200.0,
                "amount": 1200.0,
                "source_ref": "task:TSK_BILLED",
            },
            {
                "invoice_line_id": "INV2",
                "client_id": "CL01",
                "period": "2026-10",
                "service_code": "relabel",
                "qty": 1.0,
                "rate": 200.0,
                "amount": 1200.0,
                "source_ref": "note:N_BILLED_REP",
            },
        ],
    )
    store.write_query("clean.invoice_lines", "SELECT * FROM raw.invoice_lines")
    store.load_rows(
        "raw.task_log",
        [
            {
                "task_id": "TSK1",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "task_code": "RELABEL",
                "task_date": "2026-10-20",
                "pallet_id": "PAL1",
            }
        ],
    )
    store.write_query("clean.task_log", "SELECT * FROM raw.task_log")
    store.load_rows(
        "raw.dock_events",
        [
            {
                "dock_event_id": "DCK1",
                "client_id": "CL01",
                "warehouse_id": "WH01",
                "trailer_id": "TRL1",
                "arrived_at": "2026-10-20T10:00:00+05:30",
            }
        ],
    )
    store.write_query("clean.dock_events", "SELECT * FROM raw.dock_events")
    store.load_rows(
        "raw.supervisor_notes",
        [
            {
                "note_id": "NOT_DUP",
                "warehouse_id": "WH01",
                "note_date": "2026-10-20",
                "text": "Confirmed relabel on PAL1",
            },
            {
                "note_id": "N_BILLED_REP",
                "warehouse_id": "WH01",
                "note_date": "2026-10-20",
                "text": "Repeating note for P000999",
            },
        ],
    )
    store.write_query("clean.supervisor_notes", "SELECT * FROM raw.supervisor_notes")
    return store


def _rules() -> list[RuleIn]:
    return [
        RuleIn(
            client_id="CL01",
            clause_ref="§1.1",
            warehouse_id="WH01",
            service_code="relabel",
            unit="per pallet",
            rate=200.0,
            free_allowance=0,
            minimum_charge=1200.0,
            business_hours=False,
            effective_from="2026-09-01",
            quote="base rate 200 min 1200",
        ),
        RuleIn(
            client_id="CL01",
            clause_ref="§8.1",
            warehouse_id="WH01",
            service_code="relabel",
            unit="per pallet",
            rate=250.0,
            free_allowance=0,
            minimum_charge=1200.0,
            business_hours=False,
            effective_from="2026-10-15",
            replaces_clause="§1.1",
            quote="amended rate 250 from 2026-10-15",
        ),
    ]


def test_dedup_rate_change_fault_already_billed_and_agent() -> None:
    store = _store()
    candidates = [
        # 1 + 2: same_event_twice (task + note on PAL1) after rate change -> 1 line @ §8.1 min 1200
        CandidateIn(
            event_ref="task:TSK1",
            source_type="task",
            source_id="TSK1",
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="PAL1",
        ),
        CandidateIn(
            event_ref="note:NOT_DUP",
            source_type="note",
            source_id="NOT_DUP",
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="PAL1",
        ),
        # 3: already billed
        CandidateIn(
            event_ref="task:TSK_BILLED",
            source_type="task",
            source_id="TSK_BILLED",
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="PAL2",
        ),
        # 3b: task whose repeating note was already billed
        CandidateIn(
            event_ref="task:T_REP_BILLED",
            source_type="task",
            source_id="T_REP_BILLED",
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="P000999",
        ),
        # 4: warehouse fault on PAL_FLT -> sent to agent
        CandidateIn(
            event_ref="task:TSK_FLT",
            source_type="task",
            source_id="TSK_FLT",
            client_id="CL01",
            warehouse_id="WH01",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="PAL_FLT",
        ),
        # 5: excluded client (no matching clause)
        CandidateIn(
            event_ref="task:TSK_EXC",
            source_type="task",
            source_id="TSK_EXC",
            client_id="CL06",
            warehouse_id="WH02",
            service_code="relabel",
            qty=1.0,
            event_date="2026-10-20",
            pallet_id="PAL_EXC",
        ),
    ]
    faults = [
        FaultNoticeIn(
            note_id="NOT_FLT",
            warehouse_id="WH01",
            pallet_id="PAL_FLT",
            quote="Pallet PAL_FLT damaged by our forklift.",
        )
    ]
    agent_reply = json.dumps(
        {
            "thought": "fault notice shows warehouse damage",
            "tool": "final_answer",
            "args": {
                "billable": False,
                "clause_ref": "§8.1",
                "qty": 1.0,
                "reason": "warehouse forklift damage",
                "rejection_reason": "warehouse_fault",
            },
        }
    )
    ctx = make_context(store=store, model=FakeModel([agent_reply]))
    out = (
        DecideAndPrice()
        .run(
            DecidePriceInput(
                candidates=candidates,
                rules=_rules(),
                fault_notices=faults,
            ),
            ctx,
        )
        .output
    )

    by_ref = {d.event_ref: d for d in out.decisions}
    assert len(out.decisions) == 5  # same_event_twice merged!
    assert out.billable_count == 1
    assert out.rejected_count == 4
    assert out.agent_cases_used == 1

    assert by_ref["task:TSK1"].clause_ref == "§8.1"
    assert by_ref["task:TSK1"].charge == 1200.0
    assert set(by_ref["task:TSK1"].source_refs) == {"task:TSK1", "note:NOT_DUP"}

    assert by_ref["task:TSK_BILLED"].reason == "already_billed"
    assert by_ref["task:T_REP_BILLED"].reason == "already_billed"
    assert by_ref["task:TSK_FLT"].reason == "warehouse_fault"
    assert by_ref["task:TSK_FLT"].decided_by == "agent"
    assert by_ref["task:TSK_EXC"].reason == "excluded_client"


def test_merges_note_candidates_input() -> None:
    store = _store()
    ctx = make_context(store=store, model=None)
    out = (
        DecideAndPrice()
        .run(
            DecidePriceInput(
                candidates=[
                    CandidateIn(
                        event_ref="task:TSK1",
                        source_type="task",
                        source_id="TSK1",
                        client_id="CL01",
                        warehouse_id="WH01",
                        service_code="relabel",
                        qty=1.0,
                        event_date="2026-10-15",
                        pallet_id="PAL1",
                    )
                ],
                note_candidates=[
                    CandidateIn(
                        event_ref="note:NOT_DUP",
                        source_type="note",
                        source_id="NOT_DUP",
                        client_id="CL01",
                        warehouse_id="WH01",
                        service_code="relabel",
                        qty=1.0,
                        event_date="2026-10-15",
                        pallet_id="PAL1",
                    )
                ],
                rules=_rules(),
                fault_notices=[],
            ),
            ctx,
        )
        .output
    )
    assert len(out.decisions) == 1
    assert set(out.decisions[0].source_refs) == {"task:TSK1", "note:NOT_DUP"}
    assert out.decisions[0].charge == 1200.0
    assert {e.source for e in out.decisions[0].evidence} == {
        "task_log.csv",
        "supervisor_notes.csv",
        "contracts/CL01.md",
    }
