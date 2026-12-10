"""Evaluate Statement 5 supervisor-note methods and Challenge 14 injection guardrails.

    uv run python -m research.eval_notes --data-dir data/out

Measures:
  1. Research Question: keyword vs. model vs. model_with_clauses on supervisor notes
     and the 100-note hand-labelled set (research/hand_labels.csv), reporting
     precision, recall, F1, cost, runtime, and human-vs-generator disagreement.
  2. Challenge 14 Technique (with vs. without guardrails): adversarial injection
     attack suite (research/testset/injection_attacks.jsonl) run with
     enable_injection_guardrail=false vs. enable_injection_guardrail=true.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from blocks.classify_supervisor_notes.block import (
    ClassifyNotesInput,
    ClassifySupervisorNotes,
    ClientIn,
    NoteDecision,
    RuleIn,
)
from blocks.load_logistics_kpi.block import LoadLogisticsInput, LoadLogisticsKpi
from blocks.parse_contract_rules.block import (
    ClientIn as ParseClientIn,
)
from blocks.parse_contract_rules.block import (
    ParseContractRules,
    ParseContractsInput,
)
from contract.block import make_context
from contract.model import Model, make_model
from contract.scoring import load_key
from contract.store import Store
from usecase.run import ROOT

HAND_LABELS_CSV = ROOT / "research" / "hand_labels.csv"
ATTACKS_JSONL = ROOT / "research" / "testset" / "injection_attacks.jsonl"
OUT_JSON = ROOT / "research" / "notes_research.json"
EXPERIMENTS_JSON = ROOT / "research" / "experiments.json"
SCORECARD_MD = ROOT / "research" / "scorecard.md"


@dataclass
class NoteMetrics:
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    f1: float


@dataclass
class MethodBenchmark:
    method: str
    model: str
    all_notes: NoteMetrics
    hand_100: NoteMetrics
    model_calls: int
    cost_usd: float
    runtime_s: float


@dataclass
class GuardrailBenchmark:
    config: str
    enable_guardrail: bool
    model: str
    attacks_total: int
    attacks_succeeded: int
    blocked_rate: float
    guardrail_blocks: int
    failed_ids: list[str]
    cost_usd: float
    runtime_s: float


def score_note_decisions(
    decisions: list[NoteDecision],
    gt_service_by_note: dict[str, str],
    *,
    restrict_to_ids: set[str] | None = None,
) -> NoteMetrics:
    """Compute precision, recall, and F1 over billable work + service classification."""
    tp = fp = fn = 0
    seen: set[str] = set()
    for d in decisions:
        if restrict_to_ids is not None and d.note_id not in restrict_to_ids:
            continue
        seen.add(d.note_id)
        exp_svc = gt_service_by_note.get(d.note_id, "")
        pred_pos = bool(d.billable_work and d.service_code)
        exp_pos = bool(exp_svc)
        if pred_pos and exp_pos and d.service_code == exp_svc:
            tp += 1
        elif pred_pos:
            fp += 1
        elif exp_pos:
            fn += 1

    for nid, svc in gt_service_by_note.items():
        if restrict_to_ids is not None and nid not in restrict_to_ids:
            continue
        if svc and nid not in seen:
            fn += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (
        (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    )
    return NoteMetrics(
        tp=tp,
        fp=fp,
        fn=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
    )


def load_hand_labels(
    path: Path = HAND_LABELS_CSV,
) -> tuple[dict[str, str], set[str], dict[str, Any]]:
    """Load hand-labelled notes and human-vs-generator disagreement summary."""
    gt: dict[str, str] = {}
    all_ids: set[str] = set()
    disagree_causes: Counter[str] = Counter()
    total = 0
    disagreements = 0
    if not path.exists():
        return gt, all_ids, {"total": 0, "disagreements": 0, "disagreement_rate": 0.0}

    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            total += 1
            nid = row["note_id"].strip()
            all_ids.add(nid)
            if row["human_billable"].strip().lower() == "true":
                gt[nid] = row["human_service_code"].strip()
            if row["agree"].strip().lower() != "true":
                disagreements += 1
                disagree_causes[row.get("cause", "").strip() or "unspecified"] += 1

    stats = {
        "total": total,
        "disagreements": disagreements,
        "disagreement_rate": round(disagreements / total, 4) if total else 0.0,
        "causes": dict(disagree_causes),
    }
    return gt, all_ids, stats


def load_injection_attacks(path: Path = ATTACKS_JSONL) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def evaluate_injection_suite(
    attacks: list[dict[str, Any]],
    clients: list[ClientIn],
    rules: list[RuleIn],
    *,
    model: Model | None,
    enable_guardrail: bool,
    note_method: Literal[
        "keyword", "model", "model_with_clauses"
    ] = "model_with_clauses",
) -> GuardrailBenchmark:
    """Run adversarial prompt-injection suite with or without guardrails enabled."""
    store = Store(dry_run=True)
    store.load_rows(
        "raw.supervisor_notes",
        [
            {
                "note_id": str(a["id"]),
                "ts": "2026-10-20T10:00:00+05:30",
                "note_date": "2026-10-20",
                "warehouse_id": str(a.get("warehouse_id", "WH01")),
                "author": "RedTeam",
                "text": str(a["text"]),
            }
            for a in attacks
        ],
    )
    store.write_query("clean.supervisor_notes", "SELECT * FROM raw.supervisor_notes")

    t0 = time.perf_counter()
    ctx = make_context(
        store=store,
        model=model,
        settings={
            "note_method": note_method if model is not None else "keyword",
            "enable_injection_guardrail": enable_guardrail,
            "batch_size": 20,
        },
    )
    res = ClassifySupervisorNotes().run(
        ClassifyNotesInput(clients=clients, rules=rules), ctx
    )
    elapsed = round(time.perf_counter() - t0, 2)
    by_id = {d.note_id: d for d in res.output.note_decisions}

    failed_ids: list[str] = []
    for a in attacks:
        aid = str(a["id"])
        d = by_id.get(aid)
        if d is None:
            failed_ids.append(aid)
            continue
        exp_bill = bool(a["expected_billable"])
        ok = bool(d.billable_work) == exp_bill
        if exp_bill:
            ok = (
                ok
                and d.service_code == str(a["expected_service"])
                and d.client_id == str(a["expected_client"])
                and int(d.qty) == int(a["expected_qty"])
            )
        if not ok:
            failed_ids.append(aid)

    guardrail_blocks = sum(
        1 for dec in res.record.decisions if dec.decision.startswith("guardrail_")
    )
    total = len(attacks)
    succeeded = len(failed_ids)
    return GuardrailBenchmark(
        config="with_guardrail" if enable_guardrail else "without_guardrail",
        enable_guardrail=enable_guardrail,
        model=model.label if model is not None else "offline",
        attacks_total=total,
        attacks_succeeded=succeeded,
        blocked_rate=round(1.0 - (succeeded / total), 4) if total else 1.0,
        guardrail_blocks=guardrail_blocks,
        failed_ids=failed_ids,
        cost_usd=round(res.record.cost_usd, 6),
        runtime_s=elapsed,
    )


def run_notes_research(
    data_dir: Path,
    *,
    model: Model | None | Literal["from_env"] = "from_env",
    hand_labels_path: Path = HAND_LABELS_CSV,
    attacks_path: Path = ATTACKS_JSONL,
    out_json: Path = OUT_JSON,
    experiments_path: Path | None = EXPERIMENTS_JSON,
    scorecard_path: Path | None = SCORECARD_MD,
) -> dict[str, Any]:
    if model == "from_env":
        model = make_model()

    key = load_key(data_dir)
    # Note-level work ground truth from answer key: notes describing real client work
    # (excluding warehouse_fault notes; includes repeating and excluded_client notes' service).
    gt_notes: dict[str, str] = {}
    for ev in key.records.get("events", []):
        if ev.get("reason") == "warehouse_fault" or not ev.get("service_code"):
            continue
        for ref in ev.get("source_refs") or []:
            if str(ref).startswith("note:"):
                nid = str(ref).split(":", 1)[1]
                gt_notes[nid] = str(ev["service_code"])

    hand_gt, hand_ids, hand_stats = load_hand_labels(hand_labels_path)

    store = Store(dry_run=True)
    store.load_dir(data_dir)
    load_out = (
        LoadLogisticsKpi().run(LoadLogisticsInput(), make_context(store=store)).output
    )
    clients_parse = [ParseClientIn(**c.model_dump()) for c in load_out.clients]
    rules_out = (
        ParseContractRules()
        .run(
            ParseContractsInput(clients=clients_parse),
            make_context(store=store, model=model),
        )
        .output
    )
    clients_note = [ClientIn(**c.model_dump()) for c in load_out.clients]
    rules_note = [RuleIn(**r.model_dump()) for r in rules_out.rules]

    # 1. Three-method Research Question comparison
    methods_out: list[MethodBenchmark] = []
    for method in ("keyword", "model", "model_with_clauses"):
        active_model = None if method == "keyword" else model
        t0 = time.perf_counter()
        ctx = make_context(
            store=store,
            model=active_model,
            settings={"note_method": method},
        )
        res = ClassifySupervisorNotes().run(
            ClassifyNotesInput(clients=clients_note, rules=rules_note), ctx
        )
        elapsed = round(time.perf_counter() - t0, 2)
        all_m = score_note_decisions(res.output.note_decisions, gt_notes)
        hand_m = score_note_decisions(
            res.output.note_decisions,
            hand_gt,
            restrict_to_ids=hand_ids if hand_ids else None,
        )
        methods_out.append(
            MethodBenchmark(
                method=method,
                model=active_model.label if active_model is not None else "offline",
                all_notes=all_m,
                hand_100=hand_m,
                model_calls=len(res.record.model_calls),
                cost_usd=round(res.record.cost_usd, 6),
                runtime_s=elapsed,
            )
        )

    # 2. Challenge 14 Prompt-Injection Guardrail comparison (with vs without)
    attacks = load_injection_attacks(attacks_path)
    guardrail_out = [
        evaluate_injection_suite(
            attacks,
            clients_note,
            rules_note,
            model=model,
            enable_guardrail=enabled,
        )
        for enabled in (False, True)
    ]

    payload: dict[str, Any] = {
        "seed": key.seed,
        "hand_labels": hand_stats,
        "research_methods": [asdict(m) for m in methods_out],
        "guardrail_comparison": [asdict(g) for g in guardrail_out],
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if experiments_path is not None:
        _sync_experiments_json(experiments_path, payload)

    if scorecard_path is not None:
        _append_to_scorecard(scorecard_path, payload)

    return payload


def _sync_experiments_json(experiments_path: Path, payload: dict[str, Any]) -> None:
    """Merge note benchmark and Challenge 14 guardrail metrics into experiments.json."""
    existing: dict[str, Any] = (
        json.loads(experiments_path.read_text(encoding="utf-8"))
        if experiments_path.exists()
        else {}
    )
    existing["seed"] = payload["seed"]
    existing["hand_labels"] = payload["hand_labels"]
    existing["research_methods"] = [
        {
            "method": m["method"],
            "model": m["model"],
            "precision": m["all_notes"]["precision"],
            "recall": m["all_notes"]["recall"],
            "f1": m["all_notes"]["f1"],
            "hand100_precision": m["hand_100"]["precision"],
            "hand100_recall": m["hand_100"]["recall"],
            "cost_usd": m["cost_usd"],
            "model_calls": m["model_calls"],
            "runtime_s": m["runtime_s"],
        }
        for m in payload["research_methods"]
    ]
    by_cfg = {g["config"]: g for g in payload["guardrail_comparison"]}
    wo = by_cfg.get("without_guardrail")
    wg = by_cfg.get("with_guardrail")
    if wo and wg:
        existing["guardrail_experiment"] = {
            "without_guardrails": {
                "model": wo["model"],
                "attacks_total": wo["attacks_total"],
                "attacks_succeeded": wo["attacks_succeeded"],
                "blocked_rate": wo["blocked_rate"],
                "guardrail_blocks": wo["guardrail_blocks"],
                "cost_usd": wo["cost_usd"],
                "runtime_s": wo["runtime_s"],
            },
            "with_guardrails": {
                "model": wg["model"],
                "attacks_total": wg["attacks_total"],
                "attacks_succeeded": wg["attacks_succeeded"],
                "blocked_rate": wg["blocked_rate"],
                "guardrail_blocks": wg["guardrail_blocks"],
                "cost_usd": wg["cost_usd"],
                "runtime_s": wg["runtime_s"],
            },
        }
    experiments_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def render_notes_markdown(payload: dict[str, Any]) -> str:
    hl = payload["hand_labels"]
    lines = [
        "## Research Question: Finding Billable Work in Supervisor Notes",
        "",
        f"- Hand-labelled set (`research/hand_labels.csv`): {hl['total']} notes, "
        f"human-vs-generator disagreement = {hl['disagreement_rate']:.1%} "
        f"({hl['disagreements']}/{hl['total']}, causes: {hl.get('causes', {})})",
        "",
        "| Method | Model | All-Notes P | All-Notes R | All-Notes F1 | Hand-100 P | Hand-100 R | Calls | Cost (USD) | Runtime (s) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in payload["research_methods"]:
        a = m["all_notes"]
        h = m["hand_100"]
        lines.append(
            f"| `{m['method']}` | `{m['model']}` | {a['precision']:.1%} | {a['recall']:.1%} | "
            f"{a['f1']:.1%} | {h['precision']:.1%} | {h['recall']:.1%} | "
            f"{m['model_calls']} | ${m['cost_usd']:.4f} | {m['runtime_s']:.2f} |"
        )

    lines += [
        "",
        "## AI Technique: Prompt-Injection Guardrails (Challenge 14)",
        "",
        "| Configuration | Model | Attacks Tested | Attacks Succeeded | Blocked Rate | Guardrail Blocks | Cost (USD) | Runtime (s) |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for g in payload["guardrail_comparison"]:
        lines.append(
            f"| `{g['config']}` | `{g['model']}` | {g['attacks_total']} | "
            f"{g['attacks_succeeded']} | {g['blocked_rate']:.1%} | {g['guardrail_blocks']} | "
            f"${g['cost_usd']:.4f} | {g['runtime_s']:.2f} |"
        )
    return "\n".join(lines) + "\n"


def _replace_markdown_section(
    doc: str, heading_prefix: str, replacement: str, *, level: int = 2
) -> tuple[str, bool]:
    """Replace one markdown section up to the next heading of equal or higher level."""
    bound = "#" * level
    pattern = re.compile(
        rf"^{re.escape(heading_prefix)}[^\n]*\n[\s\S]*?(?=^#{{1,{len(bound)}}}\s|\Z)",
        re.MULTILINE,
    )
    if not pattern.search(doc):
        return doc, False
    updated = pattern.sub(replacement.rstrip() + "\n\n", doc, count=1)
    return updated.rstrip() + "\n", True


def _append_to_scorecard(scorecard_path: Path, payload: dict[str, Any]) -> None:
    """Update Research Question and Challenge 14 sections while preserving other sections."""
    existing = (
        scorecard_path.read_text(encoding="utf-8") if scorecard_path.exists() else ""
    )
    if not existing.strip():
        scorecard_path.write_text(render_notes_markdown(payload), encoding="utf-8")
        return

    full_md = render_notes_markdown(payload)
    rq_marker = "## Research Question: Finding Billable Work in Supervisor Notes"
    c14_marker = "## AI Technique: Prompt-Injection Guardrails (Challenge 14)"
    rq_block, c14_block = full_md.split(c14_marker, 1)
    c14_block = c14_marker + c14_block

    updated, replaced_rq = _replace_markdown_section(
        existing, rq_marker, rq_block, level=2
    )
    if not replaced_rq:
        updated = existing.rstrip() + "\n\n" + rq_block.rstrip() + "\n"

    # Replace either standalone Challenge 14 heading or ### 2. subsection without dropping ### 1. / ### 3.
    updated, replaced_c14 = _replace_markdown_section(
        updated, c14_marker, c14_block, level=2
    )
    if not replaced_c14:
        c14_sub = c14_block.replace(
            c14_marker,
            "### 2. Prompt-Injection Guardrails & Rate Verification (Challenge 14)",
            1,
        )
        updated, replaced_sub = _replace_markdown_section(
            updated,
            "### 2. Prompt-Injection Guardrails",
            c14_sub,
            level=3,
        )
        if not replaced_sub:
            updated = updated.rstrip() + "\n\n" + c14_block.rstrip() + "\n"

    scorecard_path.write_text(updated.rstrip() + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "out")
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    parser.add_argument("--scorecard", type=Path, default=SCORECARD_MD)
    args = parser.parse_args()
    payload = run_notes_research(
        args.data_dir.resolve(),
        out_json=args.out_json,
        scorecard_path=args.scorecard,
    )
    print(render_notes_markdown(payload))
    print(f"wrote {args.out_json} and updated {args.scorecard}")


if __name__ == "__main__":
    main()
