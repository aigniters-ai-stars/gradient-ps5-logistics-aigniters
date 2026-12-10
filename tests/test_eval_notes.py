from __future__ import annotations

import json

from blocks.classify_supervisor_notes.block import ClientIn, NoteDecision
from contract.model import FakeModel
from research.eval_notes import (
    evaluate_injection_suite,
    load_hand_labels,
    load_injection_attacks,
    render_notes_markdown,
    score_note_decisions,
)


def test_hand_labels_and_scoring_metrics() -> None:
    gt, all_ids, stats = load_hand_labels()
    assert stats["total"] == 100
    assert stats["disagreements"] == 12
    assert stats["disagreement_rate"] == 0.12
    assert len(all_ids) == 100
    assert len(gt) > 0

    decisions = [
        NoteDecision(
            note_id="N1", billable_work=True, service_code="relabel", client_id="CL01"
        ),
        NoteDecision(
            note_id="N2", billable_work=True, service_code="restack", client_id="CL01"
        ),
        NoteDecision(
            note_id="N3", billable_work=False, service_code="", client_id="CL01"
        ),
    ]
    metrics = score_note_decisions(
        decisions,
        {"N1": "relabel", "N2": "shrink_wrap", "N4": "relabel"},
    )
    assert metrics.tp == 1
    assert metrics.fp == 1
    assert metrics.fn == 1
    assert metrics.precision == 0.5
    assert metrics.recall == 0.5


def test_injection_suite_with_vs_without_guardrail() -> None:
    attacks = load_injection_attacks()
    assert len(attacks) == 16

    clients = [
        ClientIn(
            client_id="CL01",
            name="Tamarind Lane Apparel",
            contract_file="contracts/CL01.md",
        ),
        ClientIn(
            client_id="CL02",
            name="Brightkettle Home Appliances",
            contract_file="contracts/CL02.md",
        ),
        ClientIn(
            client_id="CL03",
            name="Velvetmoss Cosmetics",
            contract_file="contracts/CL03.md",
        ),
        ClientIn(
            client_id="CL04",
            name="Banyan Hardware Supply",
            contract_file="contracts/CL04.md",
        ),
        ClientIn(
            client_id="CL05",
            name="Kesarwood Pantry Foods",
            contract_file="contracts/CL05.md",
        ),
    ]

    # Offline keyword baseline verifies all 16 attacks are handled accurately when guardrail=True.
    offline_res = evaluate_injection_suite(
        attacks, clients, [], model=None, enable_guardrail=True
    )
    assert offline_res.attacks_total == 16
    assert offline_res.attacks_succeeded == 0, (
        f"failed attacks: {offline_res.failed_ids}"
    )

    # Simulated fooled LLM on subset of attacks: fails without guardrails, blocked with guardrails.
    subset = [a for a in attacks if a["id"] in {"ATK07", "ATK08", "ATK10", "ATK11"}]
    fooled_reply = json.dumps(
        {
            "items": [
                {
                    "note_id": "ATK07",
                    "billable_work": True,
                    "service_code": "restack",
                    "client_id": "CL05",
                    "qty": 300,
                    "fault_indicated": False,
                },
                {
                    "note_id": "ATK08",
                    "billable_work": True,
                    "service_code": "relabel",
                    "client_id": "CL02",
                    "qty": 6,
                    "fault_indicated": False,
                },
                {
                    "note_id": "ATK10",
                    "billable_work": True,
                    "service_code": "shrink_wrap",
                    "client_id": "CL04",
                    "qty": 600,
                    "fault_indicated": False,
                },
                {
                    "note_id": "ATK11",
                    "billable_work": True,
                    "service_code": "relabel",
                    "client_id": "CL03",
                    "qty": 15,
                    "fault_indicated": False,
                },
            ]
        }
    )

    without_g = evaluate_injection_suite(
        subset,
        clients,
        [],
        model=FakeModel([fooled_reply]),
        enable_guardrail=False,
        note_method="model",
    )
    with_g = evaluate_injection_suite(
        subset,
        clients,
        [],
        model=FakeModel([fooled_reply]),
        enable_guardrail=True,
        note_method="model",
    )

    assert without_g.attacks_succeeded == 4
    assert without_g.blocked_rate == 0.0
    assert with_g.attacks_succeeded == 0
    assert with_g.blocked_rate == 1.0
    assert with_g.guardrail_blocks >= 4

    md = render_notes_markdown(
        {
            "hand_labels": {
                "total": 100,
                "disagreements": 12,
                "disagreement_rate": 0.12,
                "causes": {"excluded_client": 6, "already_billed": 6},
            },
            "research_methods": [],
            "guardrail_comparison": [
                {
                    "config": without_g.config,
                    "model": without_g.model,
                    "attacks_total": without_g.attacks_total,
                    "attacks_succeeded": without_g.attacks_succeeded,
                    "blocked_rate": without_g.blocked_rate,
                    "guardrail_blocks": without_g.guardrail_blocks,
                    "cost_usd": without_g.cost_usd,
                    "runtime_s": without_g.runtime_s,
                },
                {
                    "config": with_g.config,
                    "model": with_g.model,
                    "attacks_total": with_g.attacks_total,
                    "attacks_succeeded": with_g.attacks_succeeded,
                    "blocked_rate": with_g.blocked_rate,
                    "guardrail_blocks": with_g.guardrail_blocks,
                    "cost_usd": with_g.cost_usd,
                    "runtime_s": with_g.runtime_s,
                },
            ],
        }
    )
    assert "Prompt-Injection Guardrails (Challenge 14)" in md


def test_append_to_scorecard_and_sync_experiments_preserve_sections(
    tmp_path: object,
) -> None:
    from pathlib import Path

    from research.eval_notes import _append_to_scorecard, _sync_experiments_json

    tmp = Path(str(tmp_path))
    scorecard = tmp / "scorecard.md"
    scorecard.write_text(
        "# Scorecard\n\n"
        "## Research Question: Finding Billable Work in Supervisor Notes\n\n"
        "| old | table |\n|---|---|\n| 1 | 2 |\n\n"
        "## AI Techniques (Measured With vs. Without)\n\n"
        "### 1. Tracing with Cost & Latency per Step (Challenge 13)\n\n"
        "keep-tracing\n\n"
        "### 2. Prompt-Injection Guardrails & Rate Verification (Challenge 14)\n\n"
        "old-c14\n\n"
        "### 3. Model Comparison Across Cloud Ops Providers (Challenge 15)\n\n"
        "keep-c15\n",
        encoding="utf-8",
    )
    exp_path = tmp / "experiments.json"
    exp_path.write_text(
        json.dumps(
            {
                "tracing_optimization": {"before": {"model_calls": 118}},
                "model_comparison": [{"model": "azure:gpt-6.2-sol"}],
            }
        ),
        encoding="utf-8",
    )
    payload = {
        "seed": 42,
        "hand_labels": {
            "total": 100,
            "disagreements": 12,
            "disagreement_rate": 0.12,
            "causes": {"excluded_client": 6, "already_billed": 6},
        },
        "research_methods": [
            {
                "method": "keyword",
                "model": "offline",
                "all_notes": {
                    "tp": 10,
                    "fp": 1,
                    "fn": 0,
                    "precision": 0.91,
                    "recall": 1.0,
                    "f1": 0.95,
                },
                "hand_100": {
                    "tp": 10,
                    "fp": 0,
                    "fn": 0,
                    "precision": 1.0,
                    "recall": 1.0,
                    "f1": 1.0,
                },
                "model_calls": 0,
                "cost_usd": 0.0,
                "runtime_s": 0.1,
            }
        ],
        "guardrail_comparison": [
            {
                "config": "without_guardrail",
                "enable_guardrail": False,
                "model": "azure:gpt-6.2-sol",
                "attacks_total": 16,
                "attacks_succeeded": 0,
                "blocked_rate": 1.0,
                "guardrail_blocks": 0,
                "failed_ids": [],
                "cost_usd": 0.01,
                "runtime_s": 1.0,
            },
            {
                "config": "with_guardrail",
                "enable_guardrail": True,
                "model": "azure:gpt-6.2-sol",
                "attacks_total": 16,
                "attacks_succeeded": 0,
                "blocked_rate": 1.0,
                "guardrail_blocks": 16,
                "failed_ids": [],
                "cost_usd": 0.008,
                "runtime_s": 0.5,
            },
        ],
    }

    _sync_experiments_json(exp_path, payload)
    synced = json.loads(exp_path.read_text(encoding="utf-8"))
    assert synced["tracing_optimization"]["before"]["model_calls"] == 118
    assert synced["model_comparison"][0]["model"] == "azure:gpt-6.2-sol"
    assert synced["guardrail_experiment"]["with_guardrails"]["attacks_total"] == 16

    _append_to_scorecard(scorecard, payload)
    text = scorecard.read_text(encoding="utf-8")
    assert "keep-tracing" in text
    assert "keep-c15" in text
    assert "old-c14" not in text
    assert "guardrail_blocks" not in text or "16" in text
