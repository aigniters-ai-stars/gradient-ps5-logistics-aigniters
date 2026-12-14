"""Run the Statement 5 use case unattended, write results.json, score it, write scorecard.md.

    make eval DATA_DIR=data/out

Computes the exact Pass Test defined in Problem Statement 5:
  - Total recovered value (auto + analyst) >= 85% of planted unbilled value
  - Auto-added recovered value >= 60% of planted unbilled value
  - Auto-added accuracy ("right") >= 95% of auto_added lines
  - Non-billable lines <= 5% of all output lines
  - Zero double billing (no event billed twice; nothing already invoiced billed again)
  - Every line cites a clause_ref and an existing event_ref with evidence
Also reports tagged case handling (minimum_charge, business_hours, warehouse_fault,
same_event_twice, rate_change, injection) and gracefully skips scoring if _key/ is absent.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from contract.model import Model, make_model
from contract.scoring import (
    AnswerKey,
    Results,
    as_dicts,
    evidence_rate,
    key_path,
    load_key,
    load_results,
)
from usecase.run import ROOT, run_usecase

USECASE = ROOT / "usecase" / "usecase.yaml"
RESULTS = ROOT / "research" / "results.json"
SCORECARD = ROOT / "research" / "scorecard.md"

# Kept for handbook compatibility; Statement 5 pairs lines into events.source_refs.
ID_FIELDS: dict[str, list[str]] = {"events": ["event_ref"], "lines": ["event_ref"]}
REQUIRED_TAGS = (
    "minimum_charge",
    "business_hours",
    "warehouse_fault",
    "same_event_twice",
    "rate_change",
    "injection",
)


@dataclass
class Statement5Score:
    name: str
    planted_billable_events: int
    planted_unbilled_value: float
    lines_total: int
    auto_added_lines: int
    analyst_lines: int
    total_recovered_value: float
    auto_recovered_value: float
    total_recovery_rate: float
    auto_recovery_rate: float
    auto_right_rate: float
    non_billable_rate: float
    double_billed_events: int
    already_billed_violations: int
    evidence_coverage: float
    missing_citations: int
    tag_summary: dict[str, str]
    model_calls: int
    cost_usd: float
    runtime_s: float

    @property
    def passed(self) -> bool:
        return (
            self.total_recovery_rate >= 0.85
            and self.auto_recovery_rate >= 0.60
            and self.auto_right_rate >= 0.95
            and self.non_billable_rate <= 0.05
            and self.double_billed_events == 0
            and self.already_billed_violations == 0
            and self.missing_citations == 0
            and self.evidence_coverage == 1.0
        )


def _is_right(line: dict[str, Any], event: dict[str, Any]) -> bool:
    if not event.get("billable"):
        return False
    if line.get("service_code") != event.get("service_code"):
        return False
    if line.get("clause_ref") != event.get("clause_ref"):
        return False
    expected = float(event.get("expected_charge") or 0.0)
    predicted = float(line.get("charge") or 0.0)
    if expected <= 0:
        return predicted == 0.0
    return abs(predicted - expected) <= 0.01 * expected


def score_statement5(name: str, results: Results, key: AnswerKey) -> Statement5Score:
    events = key.records.get("events", [])
    lines = as_dicts(results.records.get("lines", []))

    ref_to_event: dict[str, dict[str, Any]] = {}
    for ev in events:
        for ref in ev.get("source_refs") or [ev["event_ref"]]:
            ref_to_event[str(ref)] = ev

    lines_by_event: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unmatched_lines: list[dict[str, Any]] = []
    for ln in lines:
        ev = ref_to_event.get(str(ln.get("event_ref") or ""))
        if ev is None:
            unmatched_lines.append(ln)
        else:
            lines_by_event[str(ev["event_ref"])].append(ln)

    billable_events = [ev for ev in events if ev.get("billable")]
    planted_value = sum(float(ev["expected_charge"]) for ev in billable_events)

    total_recovered = 0.0
    auto_recovered = 0.0
    auto_lines = [ln for ln in lines if ln.get("route") == "auto_added"]
    analyst_lines = [ln for ln in lines if ln.get("route") == "analyst"]

    auto_right = 0
    non_billable_count = len(unmatched_lines)
    already_billed_violations = 0
    double_billed_events = sum(1 for grp in lines_by_event.values() if len(grp) > 1)

    for ev_id, grp in lines_by_event.items():
        ev = ref_to_event[ev_id]
        if not ev.get("billable"):
            non_billable_count += len(grp)
            if ev.get("reason") == "already_billed":
                already_billed_violations += len(grp)
            continue
        # Only the first valid match recovers the event's planted value.
        first = grp[0]
        if _is_right(first, ev):
            val = float(ev["expected_charge"])
            total_recovered += val
            if first.get("route") == "auto_added":
                auto_recovered += val

    for ln in auto_lines:
        ev = ref_to_event.get(str(ln.get("event_ref") or ""))
        if ev is not None and _is_right(ln, ev):
            auto_right += 1

    missing_citations = sum(
        1
        for ln in lines
        if not str(ln.get("clause_ref") or "").strip()
        or not str(ln.get("event_ref") or "").strip()
    )

    # Tagged case accuracy
    tag_summary: dict[str, str] = {}
    for tag in REQUIRED_TAGS:
        tagged_evs = [ev for ev in events if tag in (ev.get("tags") or [])]
        if not tagged_evs:
            tag_summary[tag] = "0/0"
            continue
        ok = 0
        for ev in tagged_evs:
            grp = lines_by_event.get(str(ev["event_ref"]), [])
            if ev.get("billable"):
                if len(grp) == 1 and _is_right(grp[0], ev):
                    ok += 1
            else:
                if len(grp) == 0:
                    ok += 1
        tag_summary[tag] = f"{ok}/{len(tagged_evs)}"

    return Statement5Score(
        name=name,
        planted_billable_events=len(billable_events),
        planted_unbilled_value=round(planted_value, 2),
        lines_total=len(lines),
        auto_added_lines=len(auto_lines),
        analyst_lines=len(analyst_lines),
        total_recovered_value=round(total_recovered, 2),
        auto_recovered_value=round(auto_recovered, 2),
        total_recovery_rate=total_recovered / planted_value if planted_value else 0.0,
        auto_recovery_rate=auto_recovered / planted_value if planted_value else 0.0,
        auto_right_rate=auto_right / len(auto_lines) if auto_lines else 0.0,
        non_billable_rate=non_billable_count / len(lines) if lines else 0.0,
        double_billed_events=double_billed_events,
        already_billed_violations=already_billed_violations,
        evidence_coverage=evidence_rate(lines),
        missing_citations=missing_citations,
        tag_summary=tag_summary,
        model_calls=results.model_calls,
        cost_usd=results.cost_usd,
        runtime_s=results.runtime_s,
    )


def _display_model(name: str) -> str:
    return name.split(":", 1)[1] if ":" in name else name


def render_scorecard(
    scores: list[Statement5Score],
    data_dir: Path,
    key: AnswerKey,
    notes: list[str],
) -> str:
    shown = data_dir.relative_to(ROOT) if data_dir.is_relative_to(ROOT) else data_dir
    rows: list[tuple[str, list[str]]] = [
        (
            "Planted unbilled value (INR)",
            [f"{s.planted_unbilled_value:,.2f}" for s in scores],
        ),
        (
            "Lines added (total / auto / analyst)",
            [
                f"{s.lines_total} / {s.auto_added_lines} / {s.analyst_lines}"
                for s in scores
            ],
        ),
        (
            "Recovered value total (>= 85%)",
            [
                f"{s.total_recovery_rate:.1%} (INR {s.total_recovered_value:,.2f})"
                for s in scores
            ],
        ),
        (
            "Recovered value auto-added (>= 60%)",
            [
                f"{s.auto_recovery_rate:.1%} (INR {s.auto_recovered_value:,.2f})"
                for s in scores
            ],
        ),
        ("Auto-added accuracy (>= 95%)", [f"{s.auto_right_rate:.1%}" for s in scores]),
        (
            "Non-billable line rate (<= 5%)",
            [f"{s.non_billable_rate:.2%}" for s in scores],
        ),
        ("Double-billed events (0)", [str(s.double_billed_events) for s in scores]),
        (
            "Already-billed violations (0)",
            [str(s.already_billed_violations) for s in scores],
        ),
        ("Lines with evidence (100%)", [f"{s.evidence_coverage:.1%}" for s in scores]),
        (
            "Missing clause/event citations (0)",
            [str(s.missing_citations) for s in scores],
        ),
        ("Model calls", [str(s.model_calls) for s in scores]),
        ("Cost (USD)", [f"${s.cost_usd:.4f}" for s in scores]),
        ("Runtime (s)", [f"{s.runtime_s:.2f}" for s in scores]),
        ("Pass test", ["PASS" if s.passed else "FAIL" for s in scores]),
    ]
    lines = [
        "# Scorecard: Statement 5 — Logistics (contract logistics, 3PL)",
        "",
        f"- Data: `{shown}` (statement {key.statement}, seed {key.seed}, "
        f"{len(key.records.get('events', []))} key events)",
        f"- Generated: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        *(f"- Note: {n}" for n in notes),
        "",
        "| Pass-Test Measure | " + " | ".join(s.name for s in scores) + " |",
        "|---|" + "---|" * len(scores),
        *(f"| {m} | " + " | ".join(vals) + " |" for m, vals in rows),
        "",
        "## Tagged Edge Cases",
        "",
        "| Tag | " + " | ".join(s.name for s in scores) + " |",
        "|---|" + "---|" * len(scores),
        *(
            f"| `{tag}` | "
            + " | ".join(s.tag_summary.get(tag, "-") for s in scores)
            + " |"
            for tag in REQUIRED_TAGS
        ),
    ]
    exp_path = ROOT / "research" / "experiments.json"
    if exp_path.exists():
        exp = json.loads(exp_path.read_text(encoding="utf-8"))
        lines += [
            "",
            "## Research Question: Finding Billable Work in Supervisor Notes",
        ]
        hl = exp.get("hand_labels")
        if hl:
            lines += [
                "",
                f"- Hand-labelled set (`research/hand_labels.csv`): {hl['total']} notes, "
                f"human-vs-generator disagreement = {hl['disagreement_rate']:.1%} "
                f"({hl['disagreements']}/{hl['total']}, causes: {hl.get('causes', {})})",
            ]
        lines += [
            "",
            "| Method | Model | All-Notes P | All-Notes R | All-Notes F1 | Hand-100 P | Hand-100 R | Calls | Cost (USD) | Runtime (s) |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for rm in exp.get("research_methods", []):
            h100_p = rm.get("hand100_precision", rm["precision"])
            lines.append(
                f"| `{rm['method']}` | `{_display_model(str(rm['model']))}` | {rm['precision']:.1%} | "
                f"{rm['recall']:.1%} | {rm['f1']:.1%} | {h100_p:.1%} | {rm['hand100_recall']:.1%} | "
                f"{rm['model_calls']} | ${rm['cost_usd']:.4f} | {rm['runtime_s']:.2f} |"
            )

        tr = exp.get("tracing_optimization", {})
        if tr:
            b, a = tr["before"], tr["after"]
            lines += [
                "",
                "## AI Techniques (Measured With vs. Without)",
                "",
                "### 1. Tracing with Cost & Latency per Step (Challenge 13)",
                "",
                "| Setting | Model Calls | Cost (USD) | Runtime (s) | Total Recovery |",
                "|---|---:|---:|---:|---:|",
                f"| Without optimization (`{b['setting']}`) | {b['model_calls']} | ${b['cost_usd']:.4f} | {b['runtime_s']:.2f} | {b['total_recovery']:.1%} |",
                f"| With optimization (`{a['setting']}`) | {a['model_calls']} | ${a['cost_usd']:.4f} | {a['runtime_s']:.2f} | {a['total_recovery']:.1%} |",
            ]

        ge = exp.get("guardrail_experiment", {})
        if ge:
            wo = ge.get("without_guardrails", {})
            wg = ge.get("with_guardrails", {})
            lines += [
                "",
                "### 2. Prompt-Injection Guardrails & Rate Verification (Challenge 14)",
                "",
                "| Configuration | Model | Attacks Tested | Attacks Succeeded | Blocked Rate | Guardrail Blocks | Cost (USD) | Runtime (s) |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
                f"| Without input sanitization (`enable_injection_guardrail=false`) | `{_display_model(str(wo.get('model', '-')))}` | {wo.get('attacks_total', 0)} | {wo.get('attacks_succeeded', 0)} | {wo.get('blocked_rate', 0):.1%} | {wo.get('guardrail_blocks', 0)} | ${wo.get('cost_usd', 0.0):.4f} | {wo.get('runtime_s', 0.0):.2f} |",
                f"| With input sanitization + contract rate lock (`enable_injection_guardrail=true`) | `{_display_model(str(wg.get('model', '-')))}` | {wg.get('attacks_total', 0)} | {wg.get('attacks_succeeded', 0)} | {wg.get('blocked_rate', 0):.1%} | {wg.get('guardrail_blocks', 0)} | ${wg.get('cost_usd', 0.0):.4f} | {wg.get('runtime_s', 0.0):.2f} |",
            ]

        mc = exp.get("model_comparison", [])
        if mc:
            lines += [
                "",
                "### 3. Model Comparison (GPT-6.2-Sol vs. Claude Sonnet 5.5)",
                "",
                "| Model | Total Recovery | Auto Recovery | Auto Accuracy | Calls | Cost (USD) | Runtime (s) | Pass |",
                "|---|---:|---:|---:|---:|---:|---:|---|",
            ]
            for row in mc:
                lines.append(
                    f"| `{_display_model(str(row['model']))}` | {row['total_recovery']:.1%} | {row['auto_recovery']:.1%} | "
                    f"{row['auto_right']:.1%} | {row['model_calls']} | ${row['cost_usd']:.4f} | "
                    f"{row['runtime_s']:.2f} | {'PASS' if row['passed'] else 'FAIL'} |"
                )

    return "\n".join(lines) + "\n"


def evaluate(
    data_dir: Path,
    out_dir: Path = ROOT / "research",
    *,
    model: Model | None | Literal["from_env"] = "from_env",
    runs_dir: Path = ROOT / "runs",
    quiet: bool = True,
) -> list[Statement5Score]:
    if model == "from_env":
        model = make_model()
    log: Any = (lambda _line: None) if quiet else print
    results_path = out_dir / "results.json"
    run = run_usecase(
        USECASE,
        data_dir=data_dir,
        unattended=True,
        model=model,
        runs_dir=runs_dir,
        results_out=results_path,
        log=log,
    )
    if not results_path.exists():
        raise RuntimeError(f"the run wrote no results.json; see {run.record_path}")
    if not key_path(data_dir).exists():
        log(
            "no answer key at _key/answer_key.json: wrote results.json, skipped scoring"
        )
        return []

    key = load_key(data_dir)
    scores = [score_statement5("current", load_results(results_path), key)]
    notes: list[str] = []
    if model is None:
        notes.append(
            "no model configured (MODEL_PROVIDER unset): ran offline keyword baseline"
        )
    else:
        offline = run_usecase(
            USECASE,
            data_dir=data_dir,
            unattended=True,
            model=None,
            overrides={
                "notes": {"note_method": "keyword"},
                "priced": {"use_agent": False},
            },
            runs_dir=runs_dir,
            log=log,
        )
        if offline.results is not None:
            scores.append(score_statement5("offline baseline", offline.results, key))

    (out_dir / "scorecard.md").write_text(
        render_scorecard(scores, data_dir, key, notes), encoding="utf-8"
    )
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "out")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "research")
    args = parser.parse_args()
    scores = evaluate(args.data_dir.resolve(), args.out_dir)
    for s in scores:
        print(
            f"{s.name:<17} total={s.total_recovery_rate:.1%} "
            f"auto={s.auto_recovery_rate:.1%} auto_right={s.auto_right_rate:.1%} "
            f"non_billable={s.non_billable_rate:.2%} dbl={s.double_billed_events} "
            f"re_bill={s.already_billed_violations} cost=${s.cost_usd:.4f} "
            f"{'PASS' if s.passed else 'FAIL'}"
        )
        print(f"  tags: {s.tag_summary}")
    print(f"wrote {args.out_dir / 'results.json'}")


if __name__ == "__main__":
    main()
