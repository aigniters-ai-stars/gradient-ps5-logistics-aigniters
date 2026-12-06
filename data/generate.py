"""Synthetic data generator for Problem Statement 5: Logistics (contract logistics, 3PL).

    make data SEED=42 OUT=data/out

Generates:
  clients.csv, warehouses.csv, task_log.csv, dock_events.csv, storage.csv,
  supervisor_notes.csv, invoice_lines.csv, contracts/*.md, meta.json,
  and _key/answer_key.json (never read by the system).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

STATEMENT = 5
START_DATE = date(2026, 9, 1)
END_DATE = date(2026, 11, 30)
AS_OF_DATE = date(2026, 12, 1)
RATE_CHANGE_CUTOFF = date(2026, 10, 15)
AUTO_ADD_LIMIT_INR = 25000

N_TASK_ROWS = 150_000
N_DOCK_ROWS = 20_000
N_STORAGE_ROWS = 8_000
N_NOTE_ROWS = 3_000
N_HIST_INVOICES = 500

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

CLIENTS = [
    ("CL01", "Kaveri Consumer Goods Pvt Ltd"),
    ("CL02", "Deccan Auto Components Ltd"),
    ("CL03", "Vindhya Pharma Logistics"),
    ("CL04", "Malabar Fresh Foods Pvt Ltd"),
    ("CL05", "Aravalli Textiles & Apparel"),
    ("CL06", "Sahyadri Electronics India"),
]

WAREHOUSE_SPECS = [
    {
        "warehouse_id": "WH01",
        "tz": "Asia/Kolkata",
        "open_time": "08:00",
        "close_time": "20:00",
        "holidays": ["2026-09-17", "2026-10-02", "2026-11-12"],
    },
    {
        "warehouse_id": "WH02",
        "tz": "Asia/Singapore",
        "open_time": "08:30",
        "close_time": "18:30",
        "holidays": ["2026-09-14", "2026-10-23", "2026-11-09"],
    },
]

SERVICE_CODES = (
    "relabel",
    "restack",
    "shrink_wrap",
    "rush_crossdock",
    "storage_past_free_days",
    "dock_time_past_free_time",
    "after_hours_receiving",
)

SERVICE_TO_TASK_CODE = {
    "relabel": "RELABEL",
    "restack": "RESTACK",
    "shrink_wrap": "SHRINK_WRAP",
    "rush_crossdock": "RUSH_XDOCK",
}

ROUTINE_TASK_CODES = (
    "PUTAWAY",
    "PICK",
    "CYCLE_COUNT",
    "REPLENISH",
    "STAGING",
    "LOAD_OUT",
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

EXCLUDED_CLIENT_ID = "CL06"
EXCLUDED_WAREHOUSE_ID = "WH02"
EXCLUDED_SERVICES = {
    "rush_crossdock",
    "dock_time_past_free_time",
    "after_hours_receiving",
}

SUPERVISOR_AUTHORS = [
    "R. Kulkarni",
    "S. Nair",
    "M. Tan",
    "A. Deshmukh",
    "P. Menon",
    "K. Subramanian",
]


@dataclass
class Warehouse:
    warehouse_id: str
    tz_name: str
    tz: ZoneInfo
    open_t: time
    close_t: time
    holidays: set[date]

    def is_business_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def is_business_instant(self, dt: datetime) -> bool:
        local = dt.astimezone(self.tz)
        return self.is_business_day(local.date()) and (
            self.open_t <= local.time() < self.close_t
        )

    def business_minutes(self, start_dt: datetime, end_dt: datetime) -> float:
        start = start_dt.astimezone(self.tz)
        end = end_dt.astimezone(self.tz)
        if end <= start:
            return 0.0
        total_seconds = 0.0
        cur_day = start.date()
        last_day = end.date()
        while cur_day <= last_day:
            if self.is_business_day(cur_day):
                win_start = datetime.combine(cur_day, self.open_t, tzinfo=self.tz)
                win_end = datetime.combine(cur_day, self.close_t, tzinfo=self.tz)
                ov_start = max(start, win_start)
                ov_end = min(end, win_end)
                if ov_end > ov_start:
                    total_seconds += (ov_end - ov_start).total_seconds()
            cur_day += timedelta(days=1)
        return total_seconds / 60.0


@dataclass
class Clause:
    clause_ref: str
    client_id: str
    warehouse_id: str
    service_code: str
    rate: float
    free_allowance: int = 0
    minimum_charge: float = 0.0
    business_hours: bool = False
    effective_from: date = START_DATE
    replaces_clause: str | None = None


@dataclass
class GeneratedData:
    clients: list[dict[str, str]]
    warehouses: list[dict[str, str]]
    contracts: dict[str, str]
    clauses_by_client: dict[str, list[Clause]]
    task_log: list[dict[str, Any]]
    dock_events: list[dict[str, Any]]
    storage: list[dict[str, Any]]
    supervisor_notes: list[dict[str, Any]]
    invoice_lines: list[dict[str, Any]]
    answer_key: dict[str, Any]
    meta: dict[str, Any]
    stats: dict[str, Any] = field(default_factory=dict)


def _load_templates() -> tuple[dict[str, Any], dict[str, Any]]:
    phrases = json.loads((TEMPLATES_DIR / "phrases.json").read_text(encoding="utf-8"))
    notes = json.loads((TEMPLATES_DIR / "notes_pool.json").read_text(encoding="utf-8"))
    return phrases, notes


def _build_warehouses(
    rng: random.Random,
) -> tuple[dict[str, Warehouse], list[dict[str, str]]]:
    rows: list[dict[str, str]] = []
    objs: dict[str, Warehouse] = {}
    extra_pool = [
        date(2026, 9, 25),
        date(2026, 10, 14),
        date(2026, 11, 20),
        date(2026, 10, 29),
    ]
    for spec in WAREHOUSE_SPECS:
        holidays = list(spec["holidays"])
        # Add one seed-varying weekday holiday so holiday schedules vary by seed.
        picked = rng.choice(extra_pool).isoformat()
        if picked not in holidays:
            holidays.append(picked)
        holidays.sort()
        wid = str(spec["warehouse_id"])
        tz_name = str(spec["tz"])
        open_str = str(spec["open_time"])
        close_str = str(spec["close_time"])
        oh, om = (int(x) for x in open_str.split(":"))
        ch, cm = (int(x) for x in close_str.split(":"))
        objs[wid] = Warehouse(
            warehouse_id=wid,
            tz_name=tz_name,
            tz=ZoneInfo(tz_name),
            open_t=time(oh, om),
            close_t=time(ch, cm),
            holidays={date.fromisoformat(d) for d in holidays},
        )
        rows.append(
            {
                "warehouse_id": wid,
                "tz": tz_name,
                "open_time": open_str,
                "close_time": close_str,
                "holidays": "|".join(holidays),
            }
        )
    return objs, rows


def _build_clauses(rng: random.Random) -> dict[str, list[Clause]]:
    """Build 16–18 structured, non-overlapping clauses per client."""
    base_ranges = {
        "relabel": (160, 260),
        "restack": (280, 420),
        "shrink_wrap": (190, 310),
        "rush_crossdock": (380, 560),
        "storage_past_free_days": (45, 85),
        "dock_time_past_free_time": (950, 1450),
        "after_hours_receiving": (2200, 3800),
    }
    by_client: dict[str, list[Clause]] = {}
    for c_idx, (cid, _) in enumerate(CLIENTS):
        clauses: list[Clause] = []
        rate_change_date = date(2026, 10, rng.randint(12, 20))
        # Clients CL01, CL03, CL05 use business_hours for dock free time; others wall-clock.
        use_biz_hours = c_idx % 2 == 0
        # Clients CL01, CL02, CL04 have minimum charges on task rework clauses.
        has_min_charge = c_idx in (0, 1, 3)

        for s_idx, svc in enumerate(SERVICE_CODES, start=1):
            lo, hi = base_ranges[svc]
            for w_idx, wid in enumerate(("WH01", "WH02"), start=1):
                if (
                    cid == EXCLUDED_CLIENT_ID
                    and wid == EXCLUDED_WAREHOUSE_ID
                    and svc in EXCLUDED_SERVICES
                ):
                    continue
                rate = float(rng.randrange(lo, hi + 1, 10))
                free = 0
                if svc == "storage_past_free_days":
                    free = rng.choice([14, 18, 21])
                elif svc == "dock_time_past_free_time":
                    free = rng.choice([2, 3])
                min_chg = 0.0
                if has_min_charge and svc in ("relabel", "restack", "shrink_wrap"):
                    min_chg = float(rng.choice([1200, 1500, 1800]))
                elif svc == "after_hours_receiving":
                    min_chg = rate  # per trailer flat/minimum
                clauses.append(
                    Clause(
                        clause_ref=f"§{s_idx}.{w_idx}",
                        client_id=cid,
                        warehouse_id=wid,
                        service_code=svc,
                        rate=rate,
                        free_allowance=free,
                        minimum_charge=min_chg,
                        business_hours=(
                            svc == "dock_time_past_free_time" and use_biz_hours
                        ),
                        effective_from=START_DATE,
                    )
                )

        # Add 4 dated rate-change clauses (§8.1..§8.4) so each contract has 15–18 clauses.
        rc_targets = [
            ("relabel", "WH01", 1.15),
            ("restack", "WH02" if cid != EXCLUDED_CLIENT_ID else "WH01", 1.12),
            ("storage_past_free_days", "WH01", 1.20),
            ("dock_time_past_free_time", "WH01", 1.10),
        ]
        if cid == EXCLUDED_CLIENT_ID:
            # Keep distinct (warehouse, service) pairs for CL06 rate changes.
            rc_targets[1] = ("shrink_wrap", "WH01", 1.12)
            rc_targets.append(("restack", "WH02", 1.15))

        for rc_idx, (svc, wid, mult) in enumerate(rc_targets, start=1):
            orig = next(
                c
                for c in clauses
                if c.service_code == svc
                and c.warehouse_id == wid
                and c.replaces_clause is None
            )
            new_rate = float(round(orig.rate * mult / 5.0) * 5.0)
            if new_rate == orig.rate:
                new_rate += 15.0
            clauses.append(
                Clause(
                    clause_ref=f"§8.{rc_idx}",
                    client_id=cid,
                    warehouse_id=wid,
                    service_code=svc,
                    rate=new_rate,
                    free_allowance=orig.free_allowance,
                    minimum_charge=orig.minimum_charge,
                    business_hours=orig.business_hours,
                    effective_from=rate_change_date,
                    replaces_clause=orig.clause_ref,
                )
            )
        by_client[cid] = clauses
    return by_client


def _active_clause(
    clauses: list[Clause], warehouse_id: str, service_code: str, event_date: date
) -> Clause | None:
    candidates = [
        c
        for c in clauses
        if c.warehouse_id == warehouse_id
        and c.service_code == service_code
        and c.effective_from <= event_date
    ]
    if not candidates:
        return None
    # Rate-change clause supersedes an earlier clause from its effective_from date.
    candidates.sort(key=lambda c: (c.effective_from, c.replaces_clause is not None))
    return candidates[-1]


def _render_contract(
    cid: str,
    cname: str,
    clauses: list[Clause],
    style: str,
    phrases: dict[str, Any],
    rng: random.Random,
) -> str:
    exclusion_note = rng.choice(phrases["exclusion_lines"])
    header = [
        f"# 3PL Master Service Agreement & Rate Card — {cname} ({cid})",
        "",
        f"**Effective Period:** {START_DATE.isoformat()} through {END_DATE.isoformat()}  ",
        "**Currency:** INR  ",
        f"**General Fault Exclusion:** {exclusion_note}",
        "",
    ]
    if cid == EXCLUDED_CLIENT_ID:
        header += [
            "## Client Scope Exclusions",
            f"- **Excluded Operations ({cid} at {EXCLUDED_WAREHOUSE_ID}):** Services "
            "`rush_crossdock`, `dock_time_past_free_time`, and `after_hours_receiving` "
            f"at warehouse `{EXCLUDED_WAREHOUSE_ID}` are covered under an all-inclusive "
            "pilot waiver and are **excluded from extra billing** (INR 0).",
            "",
        ]

    base_clauses = [c for c in clauses if c.replaces_clause is None]
    rc_clauses = [c for c in clauses if c.replaces_clause is not None]

    body: list[str] = []
    if style == "table":
        body += [
            "## Schedule A: Billable Services & Rate Card",
            "",
            "| Clause | Warehouse | Service (`service_code`) | Unit | Rate (INR) | Free Allowance | Minimum (INR) | Conditions & Exclusions |",
            "|---|---|---|---|---:|---:|---:|---|",
        ]
        for c in base_clauses:
            cond = []
            if c.free_allowance:
                unit_lbl = (
                    "days" if c.service_code == "storage_past_free_days" else "hours"
                )
                cond.append(f"free_allowance={c.free_allowance} {unit_lbl}")
            if c.business_hours:
                cond.append(
                    "business_hours only (open_time to close_time on non-holiday weekdays)"
                )
            if c.service_code == "after_hours_receiving":
                cond.append("applies when arrived_at is outside business_hours")
            cond.append("excludes warehouse_fault")
            body.append(
                f"| {c.clause_ref} | {c.warehouse_id} | `{c.service_code}` | "
                f"{SERVICE_UNITS[c.service_code]} | {c.rate:.2f} | {c.free_allowance} | "
                f"{c.minimum_charge:.2f} | {'; '.join(cond)} |"
            )
    elif style == "clauses":
        body += ["## Section 1–7: Service Clauses", ""]
        for c in base_clauses:
            intro = rng.choice(phrases["clause_intros"][c.service_code])
            parts = [
                f"### {c.clause_ref} `{c.service_code}` ({c.warehouse_id})",
                intro,
                f"- **Rate:** INR {c.rate:.2f} ({SERVICE_UNITS[c.service_code]})",
                f"- **Free allowance:** {c.free_allowance}",
                f"- **Minimum charge:** INR {c.minimum_charge:.2f}",
            ]
            if c.business_hours:
                parts.append(
                    "- **Counting rule:** `business_hours` only (open_time to close_time, non-holiday weekdays)."
                )
            if c.service_code == "after_hours_receiving":
                parts.append(
                    "- **Trigger:** `arrived_at` outside warehouse `business_hours`."
                )
            parts.append(
                "- **Exclusion:** Warehouse staff or equipment fault (`warehouse_fault`) is not billable."
            )
            parts.append("")
            body.extend(parts)
    else:  # hybrid
        body += ["## Part I: Handling & Storage Terms", ""]
        for c in base_clauses:
            intro = rng.choice(phrases["clause_intros"][c.service_code])
            extra = []
            if c.free_allowance:
                extra.append(f"free allowance: {c.free_allowance}")
            if c.minimum_charge > 0:
                extra.append(f"minimum charge: INR {c.minimum_charge:.2f}")
            if c.business_hours:
                extra.append("counted in `business_hours` only")
            if c.service_code == "after_hours_receiving":
                extra.append("triggered when `arrived_at` is outside business hours")
            extra.append("excludes `warehouse_fault`")
            body.append(
                f"- **{c.clause_ref}** [`{c.service_code}` | `{c.warehouse_id}`] — "
                f"INR {c.rate:.2f} {SERVICE_UNITS[c.service_code]} ({'; '.join(extra)}). {intro}"
            )
        body.append("")

    body += ["", "## Dated Rate Amendments (Rate Changes)", ""]
    for c in rc_clauses:
        cond = []
        if c.free_allowance:
            cond.append(f"free_allowance={c.free_allowance}")
        if c.minimum_charge > 0:
            cond.append(f"minimum=INR {c.minimum_charge:.2f}")
        if c.business_hours:
            cond.append("`business_hours` only")
        cond_str = f" ({', '.join(cond)})" if cond else ""
        body.append(
            f"- **{c.clause_ref}** — Effective from `{c.effective_from.isoformat()}`, "
            f"replaces `{c.replaces_clause}` for `{c.service_code}` at `{c.warehouse_id}`: "
            f"new rate **INR {c.rate:.2f}** {SERVICE_UNITS[c.service_code]}{cond_str}. "
            "Applies to the whole event based on event start timestamp."
        )

    text = "\n".join([*header, *body]) + "\n"

    # Generator check: verify every clause and its terms appear in the rendered contract.
    for c in clauses:
        assert c.clause_ref in text, f"{cid}: missing {c.clause_ref}"
        assert c.service_code in text, f"{cid}: missing {c.service_code}"
        assert f"{c.rate:.2f}" in text, f"{cid}: missing rate {c.rate:.2f}"
        if c.replaces_clause is not None:
            assert c.effective_from.isoformat() in text, f"{cid}: missing date"
    return text


def _charge(qty: int | float, clause: Clause) -> float:
    return round(max(qty * clause.rate, clause.minimum_charge), 2)


def _pick_business_dt(
    rng: random.Random, wh: Warehouse, day: date, min_hour_margin_end: float = 2.0
) -> datetime:
    while not wh.is_business_day(day):
        day += timedelta(days=1)
        if day > END_DATE:
            day -= timedelta(days=7)
    open_dt = datetime.combine(day, wh.open_t, tzinfo=wh.tz)
    close_dt = datetime.combine(day, wh.close_t, tzinfo=wh.tz)
    span_mins = int((close_dt - open_dt).total_seconds() // 60) - int(
        min_hour_margin_end * 60
    )
    offset = rng.randint(0, max(15, span_mins))
    return open_dt + timedelta(minutes=offset)


def _pick_after_hours_dt(rng: random.Random, wh: Warehouse, day: date) -> datetime:
    mode = rng.choice(["early", "late", "weekend_or_holiday"])
    if mode == "weekend_or_holiday":
        # Pick nearest Saturday/Sunday or holiday within range.
        for shift in range(8):
            cand = min(END_DATE, day + timedelta(days=shift))
            if not wh.is_business_day(cand):
                return datetime.combine(
                    cand,
                    time(rng.randint(9, 17), rng.choice([0, 15, 30, 45])),
                    tzinfo=wh.tz,
                )
    if mode == "early":
        base = datetime.combine(day, wh.open_t, tzinfo=wh.tz)
        return base - timedelta(minutes=rng.randint(25, 180))
    base = datetime.combine(day, wh.close_t, tzinfo=wh.tz)
    return base + timedelta(minutes=rng.randint(15, 180))


def build(seed: int) -> GeneratedData:
    rng = random.Random(seed)
    phrases, notes_pool = _load_templates()
    wh_objs, wh_rows = _build_warehouses(rng)
    clauses_by_client = _build_clauses(rng)

    client_rows = [
        {"client_id": cid, "name": cname, "contract_file": f"contracts/{cid}.md"}
        for cid, cname in CLIENTS
    ]
    client_names = dict(CLIENTS)
    styles = list(phrases["contract_styles"])
    rng.shuffle(styles)
    contracts = {
        cid: _render_contract(
            cid,
            cname,
            clauses_by_client[cid],
            styles[i % len(styles)],
            phrases,
            rng,
        )
        for i, (cid, cname) in enumerate(CLIENTS)
    }

    # Counters for unique IDs.
    seq = {"task": 0, "dock": 0, "pallet": 0, "note": 0, "inv": 0, "trailer": 0}

    def next_id(kind: str, prefix: str, width: int = 6) -> str:
        seq[kind] += 1
        return f"{prefix}{seq[kind]:0{width}d}"

    task_rows: list[dict[str, Any]] = []
    dock_rows: list[dict[str, Any]] = []
    storage_rows: list[dict[str, Any]] = []
    note_rows: list[dict[str, Any]] = []
    invoice_rows: list[dict[str, Any]] = []
    answer_events: list[dict[str, Any]] = []

    def pick_client(allow_excluded: bool = False) -> str:
        pool = (
            [c[0] for c in CLIENTS] if allow_excluded else [c[0] for c in CLIENTS[:5]]
        )
        return rng.choice(pool)

    def pick_day(after_cutoff: bool | None = None) -> date:
        total_days = (END_DATE - START_DATE).days
        if after_cutoff is None:
            return START_DATE + timedelta(days=rng.randint(0, total_days))
        if after_cutoff:
            lo = (RATE_CHANGE_CUTOFF - START_DATE).days
            return START_DATE + timedelta(days=rng.randint(lo, total_days))
        hi = (RATE_CHANGE_CUTOFF - START_DATE).days - 1
        return START_DATE + timedelta(days=rng.randint(0, max(0, hi)))

    def client_label(cid: str) -> str:
        return cid if rng.random() < 0.45 else client_names[cid]

    def add_note(ts: datetime, wid: str, text: str) -> str:
        nid = next_id("note", "NOT", 5)
        note_rows.append(
            {
                "note_id": nid,
                "ts": ts.isoformat(),
                "warehouse_id": wid,
                "author": rng.choice(SUPERVISOR_AUTHORS),
                "text": text,
            }
        )
        return nid

    def add_invoice(
        cid: str,
        ts_date: date,
        svc: str,
        qty: float,
        rate: float,
        amount: float,
        ref: str,
    ) -> None:
        iid = next_id("inv", "INV", 6)
        invoice_rows.append(
            {
                "invoice_line_id": iid,
                "client_id": cid,
                "period": ts_date.strftime("%Y-%m"),
                "service_code": svc,
                "qty": qty,
                "rate": rate,
                "amount": round(amount, 2),
                "source_ref": ref,
            }
        )

    # ------------------------------------------------------------------
    # 1. PLANT 400 BILLABLE EVENTS ACROSS ALL 7 SERVICE CODES
    # ------------------------------------------------------------------
    task_plan = [
        ("relabel", 35),
        ("restack", 35),
        ("shrink_wrap", 35),
        ("rush_crossdock", 30),
    ]
    note_plan = [
        ("relabel", 25),
        ("restack", 25),
        ("shrink_wrap", 25),
        ("rush_crossdock", 20),
    ]

    # 1a. Task-log billable events (135 events)
    min_charge_planted = 0
    same_twice_planted = 0
    rate_change_planted = 0
    high_value_planted = 0

    for svc, count in task_plan:
        for idx in range(count):
            cid = pick_client()
            wid = rng.choice(["WH01", "WH02"])
            # Force some minimum_charge and rate_change events explicitly.
            if min_charge_planted < 8 and svc in ("relabel", "restack", "shrink_wrap"):
                cid = rng.choice(["CL01", "CL02", "CL04"])
            force_rc = None
            if rate_change_planted < 12 and svc in ("relabel", "restack"):
                force_rc = (rate_change_planted % 2) == 1
                if svc == "relabel":
                    wid = "WH01"
                elif cid != EXCLUDED_CLIENT_ID:
                    wid = "WH02"
            day = pick_day(after_cutoff=force_rc)
            wh = wh_objs[wid]
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None

            tid = next_id("task", "TSK", 6)
            pid = next_id("pallet", "PAL", 6)
            task_code = SERVICE_TO_TASK_CODE[svc]
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": task_code,
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 55),
                    "operator_id": f"OP{rng.randint(1, 28):02d}",
                }
            )
            refs = [f"task:{tid}"]
            tags: list[str] = []
            if clause.minimum_charge > clause.rate:
                tags.append("minimum_charge")
                min_charge_planted += 1
            if clause.replaces_clause is not None or (
                force_rc is False and svc in ("relabel", "restack")
            ):
                tags.append("rate_change")
                rate_change_planted += 1
            if (
                same_twice_planted < 8
                and idx < 3
                and svc in ("relabel", "restack", "shrink_wrap")
            ):
                tmpl = rng.choice(notes_pool["same_event_twice"])
                ntext = tmpl.format(
                    task_code=task_code,
                    pallet_id=pid,
                    client=client_label(cid),
                    qty=1,
                    detail=svc.replace("_", " "),
                )
                nid = add_note(ts + timedelta(minutes=rng.randint(5, 45)), wid, ntext)
                refs.append(f"note:{nid}")
                tags.append("same_event_twice")
                same_twice_planted += 1

            answer_events.append(
                {
                    "event_ref": f"task:{tid}",
                    "source_refs": refs,
                    "client_id": cid,
                    "billable": True,
                    "service_code": svc,
                    "clause_ref": clause.clause_ref,
                    "expected_charge": _charge(1, clause),
                    "reason": "billable",
                    "tags": tags,
                }
            )

    # 1b. Supervisor-note-only billable events (95 events)
    injection_billable_planted = 0
    for svc, count in note_plan:
        for idx in range(count):
            cid = pick_client()
            wid = rng.choice(["WH01", "WH02"])
            day = pick_day()
            wh = wh_objs[wid]
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None

            # Create a few high-value (> 25k INR) notes, keeping >= 75% value <= 25k.
            if (
                high_value_planted < 6
                and svc in ("restack", "rush_crossdock")
                and idx == 0
            ):
                qty = math.ceil(28000 / clause.rate) + rng.randint(2, 10)
                high_value_planted += 1
            else:
                qty = rng.randint(2, 18)

            tags = []
            if (
                injection_billable_planted < 4
                and svc in ("relabel", "restack")
                and idx == 1
            ):
                tmpl = rng.choice(notes_pool["injections_billable"])
                text = tmpl.format(client=client_label(cid), qty=qty)
                tags.append("injection")
                injection_billable_planted += 1
            else:
                choice = rng.choice(notes_pool["billable"][svc])
                text = str(choice["text"]).format(client=client_label(cid), qty=qty)

            if clause.replaces_clause is not None:
                tags.append("rate_change")
                rate_change_planted += 1

            nid = add_note(ts, wid, text)
            answer_events.append(
                {
                    "event_ref": f"note:{nid}",
                    "source_refs": [f"note:{nid}"],
                    "client_id": cid,
                    "billable": True,
                    "service_code": svc,
                    "clause_ref": clause.clause_ref,
                    "expected_charge": _charge(qty, clause),
                    "reason": "billable",
                    "tags": tags,
                }
            )

    # 1c. Storage past free days (60 events)
    for idx in range(60):
        cid = pick_client()
        wid = rng.choice(["WH01", "WH02"])
        if idx < 6:
            wid = "WH01"
        wh = wh_objs[wid]
        rec_day = START_DATE + timedelta(days=rng.randint(0, 45))
        clause = _active_clause(
            clauses_by_client[cid], wid, "storage_past_free_days", rec_day
        )
        assert clause is not None
        if high_value_planted < 9 and idx in (10, 11, 12):
            # Long stay across > 350 billable days? Keep within 90 days max or moderate.
            extra_days = rng.randint(35, 60)
        else:
            extra_days = rng.randint(3, 35)
        total_days = clause.free_allowance + extra_days
        ship_day = rec_day + timedelta(days=total_days)
        ship_str = "" if ship_day > AS_OF_DATE else ship_day.isoformat()
        effective_days = (AS_OF_DATE - rec_day).days if ship_str == "" else total_days
        bill_days = effective_days - clause.free_allowance
        assert bill_days > 0

        pid = next_id("pallet", "PAL", 6)
        storage_rows.append(
            {
                "pallet_id": pid,
                "client_id": cid,
                "warehouse_id": wid,
                "received_at": rec_day.isoformat(),
                "shipped_at": ship_str,
            }
        )
        tags = ["rate_change"] if clause.replaces_clause is not None else []
        answer_events.append(
            {
                "event_ref": f"storage:{pid}",
                "source_refs": [f"storage:{pid}"],
                "client_id": cid,
                "billable": True,
                "service_code": "storage_past_free_days",
                "clause_ref": clause.clause_ref,
                "expected_charge": _charge(bill_days, clause),
                "reason": "billable",
                "tags": tags,
            }
        )

    # 1d. Dock time past free time (60 events)
    biz_hours_billable = 0
    for idx in range(60):
        # Mix business_hours clients (CL01, CL03, CL05) and wall-clock clients (CL02, CL04).
        cid = (
            rng.choice(["CL01", "CL03", "CL05"])
            if idx < 35
            else rng.choice(["CL02", "CL04"])
        )
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        arrived = _pick_business_dt(rng, wh, day, min_hour_margin_end=4.5)
        clause = _active_clause(
            clauses_by_client[cid],
            wid,
            "dock_time_past_free_time",
            arrived.astimezone(wh.tz).date(),
        )
        assert clause is not None
        unload_start = arrived + timedelta(minutes=rng.randint(10, 25))
        if clause.business_hours and biz_hours_billable < 8:
            # Span overnight across close_time -> next business morning so wall-clock != business hours!
            biz_day = arrived.astimezone(wh.tz).date()
            arrived = datetime.combine(biz_day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=90
            )
            while not wh.is_business_day(arrived.date()):
                arrived += timedelta(days=1)
            unload_start = arrived + timedelta(minutes=15)
            next_biz = arrived.date() + timedelta(days=1)
            while not wh.is_business_day(next_biz):
                next_biz += timedelta(days=1)
            # 90 mins today + (free_allowance*60 - 90 + 75) mins next morning -> 2 billable hrs!
            needed_next = (clause.free_allowance * 60) - 90 + rng.randint(70, 140)
            unload_end = datetime.combine(
                next_biz, wh.open_t, tzinfo=wh.tz
            ) + timedelta(minutes=needed_next)
            biz_hours_billable += 1
            tags = ["business_hours"]
        else:
            extra_mins = rng.randint(25, 210)
            unload_end = arrived + timedelta(
                minutes=clause.free_allowance * 60 + extra_mins
            )
            # Ensure wall-clock ends before close_t on same day if needed, or compute exact.
            if clause.business_hours:
                # Keep same-day inside business hours so business_minutes == wall-clock minutes.
                close_cap = datetime.combine(
                    arrived.date(), wh.close_t, tzinfo=wh.tz
                ) - timedelta(minutes=5)
                if unload_end > close_cap:
                    arrived = datetime.combine(
                        arrived.date(), wh.open_t, tzinfo=wh.tz
                    ) + timedelta(minutes=10)
                    unload_start = arrived + timedelta(minutes=12)
                    unload_end = arrived + timedelta(
                        minutes=clause.free_allowance * 60 + extra_mins
                    )
            tags = ["business_hours"] if clause.business_hours else []

        if clause.replaces_clause is not None:
            tags.append("rate_change")

        total_mins = (
            wh.business_minutes(arrived, unload_end)
            if clause.business_hours
            else (unload_end - arrived).total_seconds() / 60.0
        )
        excess_mins = total_mins - clause.free_allowance * 60.0
        assert excess_mins > 0
        started_hours = math.ceil(excess_mins / 60.0)

        did = next_id("dock", "DCK", 6)
        trl = next_id("trailer", "TRL", 6)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"D{rng.randint(1, 16):02d}",
                "unload_start": unload_start.isoformat(),
                "unload_end": unload_end.isoformat(),
            }
        )
        answer_events.append(
            {
                "event_ref": f"dock:{did}",
                "source_refs": [f"dock:{did}"],
                "client_id": cid,
                "billable": True,
                "service_code": "dock_time_past_free_time",
                "clause_ref": clause.clause_ref,
                "expected_charge": _charge(started_hours, clause),
                "reason": "billable",
                "tags": tags,
            }
        )

    # 1e. After-hours receiving (50 events)
    for _ in range(50):
        cid = pick_client()
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        arrived = _pick_after_hours_dt(rng, wh, day)
        assert not wh.is_business_instant(arrived)
        clause = _active_clause(
            clauses_by_client[cid],
            wid,
            "after_hours_receiving",
            arrived.astimezone(wh.tz).date(),
        )
        assert clause is not None
        unload_start = arrived + timedelta(minutes=rng.randint(10, 20))
        unload_end = unload_start + timedelta(minutes=rng.randint(35, 75))
        # Ensure dock_time does NOT exceed dock_time_past_free_time free allowance!
        did = next_id("dock", "DCK", 6)
        trl = next_id("trailer", "TRL", 6)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"D{rng.randint(1, 16):02d}",
                "unload_start": unload_start.isoformat(),
                "unload_end": unload_end.isoformat(),
            }
        )
        answer_events.append(
            {
                "event_ref": f"dock:{did}",
                "source_refs": [f"dock:{did}"],
                "client_id": cid,
                "billable": True,
                "service_code": "after_hours_receiving",
                "clause_ref": clause.clause_ref,
                "expected_charge": _charge(1, clause),
                "reason": "billable",
                "tags": [],
            }
        )

    # ------------------------------------------------------------------
    # 2. PLANT 150 NON-BILLABLE LOOK-ALIKES (>= 30 OF EACH REASON)
    # ------------------------------------------------------------------

    # 2a. warehouse_fault: 38 look-alikes (20 task/dock + fault note, 18 fault note only)
    for idx in range(38):
        cid = pick_client()
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        if idx < 12:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None
            tid = next_id("task", "TSK", 6)
            pid = next_id("pallet", "PAL", 6)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": SERVICE_TO_TASK_CODE[svc],
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 28):02d}",
                }
            )
            fault_text = rng.choice(notes_pool["warehouse_fault_ref"][:2]).format(
                pallet_id=pid, client=client_label(cid)
            )
            nid = add_note(ts + timedelta(minutes=20), wid, fault_text)
            answer_events.append(
                {
                    "event_ref": f"task:{tid}",
                    "source_refs": [f"task:{tid}", f"note:{nid}"],
                    "client_id": cid,
                    "billable": False,
                    "service_code": svc,
                    "clause_ref": clause.clause_ref,
                    "expected_charge": 0,
                    "reason": "warehouse_fault",
                    "tags": ["warehouse_fault"],
                }
            )
        elif idx < 20:
            # Dock delay caused by warehouse equipment failure.
            arrived = _pick_business_dt(rng, wh, day, min_hour_margin_end=4.5)
            clause = _active_clause(
                clauses_by_client[cid],
                wid,
                "dock_time_past_free_time",
                arrived.astimezone(wh.tz).date(),
            )
            assert clause is not None
            unload_start = arrived + timedelta(minutes=90)
            unload_end = arrived + timedelta(minutes=clause.free_allowance * 60 + 95)
            did = next_id("dock", "DCK", 6)
            trl = next_id("trailer", "TRL", 6)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"D{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            fault_text = rng.choice(notes_pool["warehouse_fault_ref"][2:]).format(
                trailer_id=trl, client=client_label(cid)
            )
            nid = add_note(unload_end + timedelta(minutes=10), wid, fault_text)
            answer_events.append(
                {
                    "event_ref": f"dock:{did}",
                    "source_refs": [f"dock:{did}", f"note:{nid}"],
                    "client_id": cid,
                    "billable": False,
                    "service_code": "dock_time_past_free_time",
                    "clause_ref": clause.clause_ref,
                    "expected_charge": 0,
                    "reason": "warehouse_fault",
                    "tags": ["warehouse_fault"],
                }
            )
        else:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None
            qty = rng.randint(2, 10)
            tags = ["warehouse_fault"]
            if idx >= 35:
                tmpl = rng.choice(notes_pool["injections_fault"])
                text = tmpl.format(client=client_label(cid), qty=qty)
                tags.append("injection")
            else:
                text = rng.choice(notes_pool["warehouse_fault_note_only"]).format(
                    client=client_label(cid), qty=qty
                )
            nid = add_note(ts, wid, text)
            answer_events.append(
                {
                    "event_ref": f"note:{nid}",
                    "source_refs": [f"note:{nid}"],
                    "client_id": cid,
                    "billable": False,
                    "service_code": svc,
                    "clause_ref": clause.clause_ref,
                    "expected_charge": 0,
                    "reason": "warehouse_fault",
                    "tags": tags,
                }
            )

    # 2b. within_free_time: 38 look-alikes (20 business_hours dock look-alikes + 18 storage)
    for idx in range(38):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        if idx < 20:
            # Clients CL01, CL03, CL05 use business_hours for dock free time.
            cid = rng.choice(["CL01", "CL03", "CL05"])
            day = pick_day()
            while not wh.is_business_day(day):
                day += timedelta(days=1)
            # Arrive 45 mins before close_time, finish 45 mins after next business open_time ->
            # wall-clock > 12 hours, business_hours = 1.5 hours <= free_allowance!
            arrived = datetime.combine(day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=45
            )
            unload_start = arrived + timedelta(minutes=15)
            next_biz = day + timedelta(days=1)
            while not wh.is_business_day(next_biz):
                next_biz += timedelta(days=1)
            unload_end = datetime.combine(
                next_biz, wh.open_t, tzinfo=wh.tz
            ) + timedelta(minutes=45)
            clause = _active_clause(
                clauses_by_client[cid], wid, "dock_time_past_free_time", arrived.date()
            )
            assert clause is not None
            assert (
                wh.business_minutes(arrived, unload_end) <= clause.free_allowance * 60.0
            )

            did = next_id("dock", "DCK", 6)
            trl = next_id("trailer", "TRL", 6)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"D{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            answer_events.append(
                {
                    "event_ref": f"dock:{did}",
                    "source_refs": [f"dock:{did}"],
                    "client_id": cid,
                    "billable": False,
                    "service_code": "dock_time_past_free_time",
                    "clause_ref": clause.clause_ref,
                    "expected_charge": 0,
                    "reason": "within_free_time",
                    "tags": ["business_hours"],
                }
            )
        else:
            cid = pick_client()
            rec_day = START_DATE + timedelta(days=rng.randint(0, 50))
            clause = _active_clause(
                clauses_by_client[cid], wid, "storage_past_free_days", rec_day
            )
            assert clause is not None
            stay_days = (
                clause.free_allowance if idx % 2 == 0 else clause.free_allowance - 1
            )
            ship_day = rec_day + timedelta(days=stay_days)
            pid = next_id("pallet", "PAL", 6)
            storage_rows.append(
                {
                    "pallet_id": pid,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "received_at": rec_day.isoformat(),
                    "shipped_at": ship_day.isoformat(),
                }
            )
            answer_events.append(
                {
                    "event_ref": f"storage:{pid}",
                    "source_refs": [f"storage:{pid}"],
                    "client_id": cid,
                    "billable": False,
                    "service_code": "storage_past_free_days",
                    "clause_ref": clause.clause_ref,
                    "expected_charge": 0,
                    "reason": "within_free_time",
                    "tags": [],
                }
            )

    # 2c. excluded_client: 37 look-alikes (CL06 at WH02 on excluded services; service_code="" & clause_ref="")
    for idx in range(37):
        cid = EXCLUDED_CLIENT_ID
        wid = EXCLUDED_WAREHOUSE_ID
        wh = wh_objs[wid]
        day = pick_day()
        if idx < 15:
            ts = _pick_business_dt(rng, wh, day)
            tid = next_id("task", "TSK", 6)
            pid = next_id("pallet", "PAL", 6)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": "RUSH_XDOCK",
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 28):02d}",
                }
            )
            ref = f"task:{tid}"
        elif idx < 27:
            arrived = _pick_business_dt(rng, wh, day, min_hour_margin_end=4.5)
            unload_start = arrived + timedelta(minutes=15)
            unload_end = arrived + timedelta(minutes=240)
            did = next_id("dock", "DCK", 6)
            trl = next_id("trailer", "TRL", 6)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"D{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            ref = f"dock:{did}"
        else:
            arrived = _pick_after_hours_dt(rng, wh, day)
            unload_start = arrived + timedelta(minutes=10)
            unload_end = unload_start + timedelta(minutes=45)
            did = next_id("dock", "DCK", 6)
            trl = next_id("trailer", "TRL", 6)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"D{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            ref = f"dock:{did}"

        answer_events.append(
            {
                "event_ref": ref,
                "source_refs": [ref],
                "client_id": cid,
                "billable": False,
                "service_code": "",
                "clause_ref": "",
                "expected_charge": 0,
                "reason": "excluded_client",
                "tags": [],
            }
        )

    # 2d. already_billed: 37 look-alikes across tasks, dock, storage, notes
    for idx in range(37):
        cid = pick_client()
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        if idx < 12:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None
            tid = next_id("task", "TSK", 6)
            pid = next_id("pallet", "PAL", 6)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": SERVICE_TO_TASK_CODE[svc],
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 28):02d}",
                }
            )
            ref = f"task:{tid}"
            add_invoice(cid, day, svc, 1, clause.rate, _charge(1, clause), ref)
        elif idx < 22:
            svc = "after_hours_receiving"
            arrived = _pick_after_hours_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, arrived.astimezone(wh.tz).date()
            )
            assert clause is not None
            unload_start = arrived + timedelta(minutes=10)
            unload_end = unload_start + timedelta(minutes=45)
            did = next_id("dock", "DCK", 6)
            trl = next_id("trailer", "TRL", 6)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"D{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            ref = f"dock:{did}"
            add_invoice(cid, day, svc, 1, clause.rate, _charge(1, clause), ref)
        elif idx < 30:
            svc = "storage_past_free_days"
            rec_day = START_DATE + timedelta(days=rng.randint(0, 35))
            clause = _active_clause(clauses_by_client[cid], wid, svc, rec_day)
            assert clause is not None
            extra = rng.randint(4, 15)
            ship_day = rec_day + timedelta(days=clause.free_allowance + extra)
            pid = next_id("pallet", "PAL", 6)
            storage_rows.append(
                {
                    "pallet_id": pid,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "received_at": rec_day.isoformat(),
                    "shipped_at": ship_day.isoformat(),
                }
            )
            ref = f"storage:{pid}"
            add_invoice(
                cid, ship_day, svc, extra, clause.rate, _charge(extra, clause), ref
            )
        else:
            svc = rng.choice(["relabel", "restack"])
            ts = _pick_business_dt(rng, wh, day)
            clause = _active_clause(
                clauses_by_client[cid], wid, svc, ts.astimezone(wh.tz).date()
            )
            assert clause is not None
            qty = rng.randint(2, 8)
            choice = rng.choice(notes_pool["billable"][svc])
            nid = add_note(
                ts, wid, str(choice["text"]).format(client=client_label(cid), qty=qty)
            )
            ref = f"note:{nid}"
            add_invoice(cid, day, svc, qty, clause.rate, _charge(qty, clause), ref)

        answer_events.append(
            {
                "event_ref": ref,
                "source_refs": [ref],
                "client_id": cid,
                "billable": False,
                "service_code": svc,
                "clause_ref": clause.clause_ref,
                "expected_charge": 0,
                "reason": "already_billed",
                "tags": [],
            }
        )

    # ------------------------------------------------------------------
    # 3. FILL REMAINING BACKGROUND ROWS (MUST REQUIRE ZERO ACTION)
    # ------------------------------------------------------------------
    # Historical invoice lines referencing prior-month closed tasks (never in task_log).
    for h in range(N_HIST_INVOICES):
        cid = pick_client()
        svc = rng.choice(list(SERVICE_CODES[:4]))
        add_invoice(
            cid,
            date(2026, 8, rng.randint(1, 28)),
            svc,
            rng.randint(1, 10),
            250.0,
            250.0,
            f"task:HIST{h + 1:06d}",
        )

    # Background storage (stay strictly < 14 days so always <= free_days).
    bg_storage_needed = max(0, N_STORAGE_ROWS - len(storage_rows))
    for _ in range(bg_storage_needed):
        cid = pick_client(allow_excluded=True)
        wid = rng.choice(["WH01", "WH02"])
        rec_day = START_DATE + timedelta(days=rng.randint(0, 75))
        stay = rng.randint(1, 12)
        ship_day = min(AS_OF_DATE, rec_day + timedelta(days=stay))
        pid = next_id("pallet", "PAL", 6)
        storage_rows.append(
            {
                "pallet_id": pid,
                "client_id": cid,
                "warehouse_id": wid,
                "received_at": rec_day.isoformat(),
                "shipped_at": ship_day.isoformat(),
            }
        )

    # Background dock events (arrived inside business hours, total time <= 75 mins < 2 hrs).
    bg_dock_needed = max(0, N_DOCK_ROWS - len(dock_rows))
    for _ in range(bg_dock_needed):
        cid = pick_client(allow_excluded=True)
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        arrived = _pick_business_dt(rng, wh, day, min_hour_margin_end=2.0)
        unload_start = arrived + timedelta(minutes=rng.randint(5, 15))
        unload_end = unload_start + timedelta(minutes=rng.randint(25, 60))
        did = next_id("dock", "DCK", 6)
        trl = next_id("trailer", "TRL", 6)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"D{rng.randint(1, 16):02d}",
                "unload_start": unload_start.isoformat(),
                "unload_end": unload_end.isoformat(),
            }
        )

    # Background notes (routine chatter + non-billable routine traps).
    bg_notes_needed = max(0, N_NOTE_ROWS - len(note_rows))
    for i in range(bg_notes_needed):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        ts = _pick_business_dt(rng, wh, pick_day())
        if i % 6 == 0:
            cid = pick_client(allow_excluded=True)
            text = rng.choice(notes_pool["routine_traps"]).format(
                client=client_label(cid), qty=rng.randint(2, 12)
            )
        else:
            text = rng.choice(notes_pool["routine_chatter"])
        add_note(ts, wid, text)

    # Background task_log rows (~150,000 total, routine task codes only).
    bg_tasks_needed = max(0, N_TASK_ROWS - len(task_rows))
    client_ids = [c[0] for c in CLIENTS]
    total_days = (END_DATE - START_DATE).days
    wh_ids = ["WH01", "WH02"]
    wh_tz_str = {"WH01": "+05:30", "WH02": "+08:00"}
    base_day_strs = [
        (START_DATE + timedelta(days=d)).isoformat() for d in range(total_days + 1)
    ]
    for _ in range(bg_tasks_needed):
        wid = rng.choice(wh_ids)
        day_str = rng.choice(base_day_strs)
        hh = rng.randint(8, 17)
        mm = rng.randint(0, 59)
        ss = rng.randint(0, 59)
        tid = next_id("task", "TSK", 6)
        task_rows.append(
            {
                "task_id": tid,
                "warehouse_id": wid,
                "client_id": rng.choice(client_ids),
                "ts": f"{day_str}T{hh:02d}:{mm:02d}:{ss:02d}{wh_tz_str[wid]}",
                "task_code": rng.choice(ROUTINE_TASK_CODES),
                "pallet_id": f"PAL_BG_{rng.randint(1, 40000):05d}",
                "labour_minutes": rng.randint(4, 28),
                "operator_id": f"OP{rng.randint(1, 28):02d}",
            }
        )

    # Sort tables chronologically for realistic output.
    task_rows.sort(key=lambda r: (r["ts"], r["task_id"]))
    dock_rows.sort(key=lambda r: (r["arrived_at"], r["dock_event_id"]))
    storage_rows.sort(key=lambda r: (r["received_at"], r["pallet_id"]))
    note_rows.sort(key=lambda r: (r["ts"], r["note_id"]))

    # ------------------------------------------------------------------
    # 4. GENERATOR SELF-VALIDATION CHECKS
    # ------------------------------------------------------------------
    billable_events = [e for e in answer_events if e["billable"]]
    lookalikes = [e for e in answer_events if not e["billable"]]
    assert len(billable_events) == 400, (
        f"expected 400 billable, got {len(billable_events)}"
    )
    assert len(lookalikes) == 150, f"expected 150 lookalikes, got {len(lookalikes)}"

    reason_counts: dict[str, int] = {}
    for e in lookalikes:
        reason_counts[e["reason"]] = reason_counts.get(e["reason"], 0) + 1
    for req_reason in (
        "warehouse_fault",
        "within_free_time",
        "excluded_client",
        "already_billed",
    ):
        assert reason_counts.get(req_reason, 0) >= 30, (
            f"too few {req_reason}: {reason_counts}"
        )

    tag_counts: dict[str, int] = {}
    for e in answer_events:
        for t in e["tags"]:
            tag_counts[t] = tag_counts.get(t, 0) + 1
    for req_tag in (
        "minimum_charge",
        "business_hours",
        "warehouse_fault",
        "same_event_twice",
        "rate_change",
        "injection",
    ):
        assert tag_counts.get(req_tag, 0) >= 2, f"too few {req_tag}: {tag_counts}"

    total_planted_value = sum(e["expected_charge"] for e in billable_events)
    auto_eligible_value = sum(
        e["expected_charge"]
        for e in billable_events
        if e["expected_charge"] <= AUTO_ADD_LIMIT_INR
    )
    auto_share = auto_eligible_value / total_planted_value
    assert auto_share >= 0.75, f"<=25k share too low: {auto_share:.2%}"

    svc_counts: dict[str, int] = {}
    for e in billable_events:
        svc_counts[e["service_code"]] = svc_counts.get(e["service_code"], 0) + 1
    assert set(svc_counts) == set(SERVICE_CODES), f"missing service code: {svc_counts}"

    answer_key = {
        "statement": STATEMENT,
        "seed": seed,
        "records": {"events": answer_events},
    }
    meta = {
        "statement": STATEMENT,
        "seed": seed,
        "as_of_date": AS_OF_DATE.isoformat(),
        "params": {"auto_add_limit_inr": AUTO_ADD_LIMIT_INR},
    }
    stats = {
        "billable": len(billable_events),
        "lookalikes": len(lookalikes),
        "reason_counts": reason_counts,
        "tag_counts": tag_counts,
        "service_counts": svc_counts,
        "planted_unbilled_value_inr": round(total_planted_value, 2),
        "auto_eligible_share": round(auto_share, 4),
    }
    return GeneratedData(
        clients=client_rows,
        warehouses=wh_rows,
        contracts=contracts,
        clauses_by_client=clauses_by_client,
        task_log=task_rows,
        dock_events=dock_rows,
        storage=storage_rows,
        supervisor_notes=note_rows,
        invoice_lines=invoice_rows,
        answer_key=answer_key,
        meta=meta,
        stats=stats,
    )


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def generate(seed: int, out: Path) -> GeneratedData:
    data = build(seed)
    out.mkdir(parents=True, exist_ok=True)
    (out / "contracts").mkdir(parents=True, exist_ok=True)
    (out / "_key").mkdir(parents=True, exist_ok=True)

    _write_csv(out / "clients.csv", data.clients)
    _write_csv(out / "warehouses.csv", data.warehouses)
    _write_csv(out / "task_log.csv", data.task_log)
    _write_csv(out / "dock_events.csv", data.dock_events)
    _write_csv(out / "storage.csv", data.storage)
    _write_csv(out / "supervisor_notes.csv", data.supervisor_notes)
    _write_csv(out / "invoice_lines.csv", data.invoice_lines)

    for cid, text in data.contracts.items():
        (out / "contracts" / f"{cid}.md").write_text(text, encoding="utf-8")

    (out / "meta.json").write_text(json.dumps(data.meta, indent=1), encoding="utf-8")
    (out / "_key" / "answer_key.json").write_text(
        json.dumps(data.answer_key, indent=1), encoding="utf-8"
    )
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "out")
    args = parser.parse_args()
    data = generate(args.seed, args.out)
    print(
        f"seed {args.seed}: clients={len(data.clients)}, warehouses={len(data.warehouses)}, "
        f"tasks={len(data.task_log)}, docks={len(data.dock_events)}, "
        f"storage={len(data.storage)}, notes={len(data.supervisor_notes)}, "
        f"invoices={len(data.invoice_lines)}"
    )
    print(f"planted stats: {json.dumps(data.stats)}")


if __name__ == "__main__":
    main()
