"""Synthetic data generator for Problem Statement 5: Logistics (contract logistics, 3PL).

Conforms to the official agreed data/SCHEMA.md (Version 1):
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
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

STATEMENT = 5
START_DATE = date(2026, 9, 1)
END_DATE = date(2026, 11, 30)
AS_OF_DATE = date(2026, 12, 1)
AUTO_ADD_LIMIT_INR = 25000

N_TASK_ROWS = 150_000
N_DOCK_ROWS = 20_000
N_STORAGE_ROWS = 7_500
N_NOTE_ROWS = 3_050

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

CLIENTS = [
    ("CL01", "Tamarind Lane Apparel"),
    ("CL02", "Brightkettle Home Appliances"),
    ("CL03", "Velvetmoss Cosmetics"),
    ("CL04", "Ironpetal Auto Spares"),
    ("CL05", "Kesarwood Pantry Foods"),
    ("CL06", "Quillwave Electronics"),
]

# C3 Default: 3 clients with an explicit exclusion clause on 1 of the 4 per-pallet services only.
INCLUDED_BY_CLIENT: dict[str, set[str]] = {
    "CL02": {"rush_crossdock"},
    "CL04": {"relabel"},
    "CL06": {"restack"},
}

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
        "tz": "Asia/Dubai",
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
    "rush_crossdock": "XDOCK_RUSH",
}

ROUTINE_TASK_CODES = (
    "RECEIVE",
    "PUTAWAY",
    "REPLENISH",
    "PICK",
    "PACK",
    "LOAD",
    "MOVE",
    "CYCLE_COUNT",
    "QC_CHECK",
    "XDOCK",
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

SUPERVISOR_AUTHORS = [
    "Kavya Ranganath",
    "Imran Qadri",
    "Teresa Fonseka",
    "Bhavin Solanki",
    "Lalitha Murugan",
    "Rohan Desouza",
    "Farah Nadvi",
    "Gopal Iyengar",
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
    """Build 15-30 billable clauses (12-14 service clauses + revisions) per client."""
    base_ranges = {
        "relabel": (260, 380),
        "restack": (380, 560),
        "shrink_wrap": (280, 420),
        "rush_crossdock": (500, 740),
        "storage_past_free_days": (120, 190),
        "dock_time_past_free_time": (1600, 2400),
        "after_hours_receiving": (6500, 9500),
    }
    by_client: dict[str, list[Clause]] = {}
    for c_idx, (cid, _) in enumerate(CLIENTS):
        clauses: list[Clause] = []
        included = INCLUDED_BY_CLIENT.get(cid, set())
        rate_change_date = date(2026, 10, rng.randint(12, 20))
        use_biz_hours = c_idx % 2 == 0
        has_min_charge = c_idx in (0, 1, 3, 4)

        for s_idx, svc in enumerate(SERVICE_CODES, start=1):
            if svc in included:
                continue
            lo, hi = base_ranges[svc]
            for w_idx, wid in enumerate(("WH01", "WH02"), start=1):
                rate = float(rng.randrange(lo, hi + 1, 10))
                free = 0
                if svc == "storage_past_free_days":
                    free = rng.choice([12, 16, 20])
                elif svc == "dock_time_past_free_time":
                    free = rng.choice([2, 3])
                min_chg = 0.0
                if has_min_charge and svc in ("relabel", "restack", "shrink_wrap"):
                    # Keep minimum >= 1.5x single-pallet rate for clean margin compliance.
                    min_chg = float(
                        max(int(rate * 2.5), rng.choice([1200, 1500, 1800]))
                    )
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

        # Add 5 dated rate-change clauses (§8.1..§8.5) -> total 17-19 billable clauses.
        rc_candidates = [
            ("relabel", "WH01", 1.15),
            ("restack", "WH02", 1.12),
            ("storage_past_free_days", "WH01", 1.20),
            ("dock_time_past_free_time", "WH01", 1.10),
            ("shrink_wrap", "WH02", 1.15),
            ("after_hours_receiving", "WH01", 1.10),
        ]
        rc_added = 0
        for svc, wid, mult in rc_candidates:
            if rc_added >= 5:
                break
            if svc in included:
                continue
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
            rc_added += 1
            clauses.append(
                Clause(
                    clause_ref=f"§8.{rc_added}",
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
    candidates.sort(key=lambda c: (c.effective_from, c.replaces_clause is not None))
    return candidates[-1]


def _has_revision(clauses: list[Clause], clause: Clause) -> bool:
    orig_ref = clause.replaces_clause or clause.clause_ref
    return any(c.replaces_clause == orig_ref for c in clauses)


def _revision_blocked_dates(clauses: list[Clause], clause: Clause) -> set[date]:
    orig_ref = clause.replaces_clause or clause.clause_ref
    blocked: set[date] = set()
    for c in clauses:
        if c.replaces_clause == orig_ref:
            blocked.add(c.effective_from)
            blocked.add(c.effective_from - timedelta(days=1))
    return blocked


def _fmt_western(amount: float) -> str:
    return f"INR {amount:,.2f}"


def _fmt_amount(amount: float, rng: random.Random) -> str:
    whole = amount == int(amount)
    fmt_kind = rng.choice(
        ["inr_dec", "rs_dec", "rs_int", "rupee_dec", "rupee_int", "rupees_word"]
    )
    val_dec = f"{amount:,.2f}"
    val_int = f"{int(round(amount)):,}" if whole else val_dec
    if fmt_kind == "inr_dec":
        return f"INR {val_dec}"
    if fmt_kind == "rs_dec":
        return f"Rs. {val_dec}"
    if fmt_kind == "rs_int":
        return f"Rs. {val_int}"
    if fmt_kind == "rupee_dec":
        return f"₹{val_dec}"
    if fmt_kind == "rupee_int":
        return f"₹{val_int}"
    return f"{val_int} rupees"


def _format_service_label(svc: str, phrases: dict[str, Any], rng: random.Random) -> str:
    labels = phrases.get("service_labels", {}).get(svc, [svc])
    human = rng.choice(labels)
    style = rng.choice(["paren", "bracket", "code"])
    if style == "paren":
        return f"{human} ({svc})"
    if style == "bracket":
        return f"{human} [{svc}]"
    return f"`{svc}`"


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
        f"# Warehousing services agreement: {cname} ({cid})",
        "",
        f"**Effective Period:** {START_DATE.isoformat()} through {END_DATE.isoformat()}  ",
        "**Currency:** INR  ",
        f"**General Fault Exclusion:** {exclusion_note}",
        "",
    ]

    included = sorted(INCLUDED_BY_CLIENT.get(cid, set()))
    exc_section: list[str] = []
    if included:
        exc_section.append("## Exclusions (included in base fee)")
        exc_section.append("")
        for i, svc in enumerate(included, start=1):
            svc_lbl = _format_service_label(svc, phrases, rng)
            if rng.random() < 0.5:
                exc_section.append(
                    f"§9.{i} Service {svc_lbl} at warehouses WH01 and WH02 is included in "
                    f"{cname}'s base management fee and is not billed separately."
                )
            else:
                exc_section.append(
                    f"§9.{i} The Client is not charged for {svc_lbl} at WH01 and WH02: "
                    "this work is covered by the handling fee."
                )
            exc_section.append("")

    base_clauses = [c for c in clauses if c.replaces_clause is None]
    rc_clauses = [c for c in clauses if c.replaces_clause is not None]

    body: list[str] = []
    if style == "table":
        body += [
            "## Schedule A: Billable Services & Rate Card",
            "",
            "| Clause | Warehouse | Service (`service_code`) | Unit | Rate | Free Allowance | Minimum | Conditions & Exclusions |",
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
            svc_lbl = _format_service_label(c.service_code, phrases, rng)
            min_txt = (
                _fmt_amount(c.minimum_charge, rng)
                if c.minimum_charge > 0
                else "INR 0.00"
            )
            body.append(
                f"| {c.clause_ref} | {c.warehouse_id} | {svc_lbl} | "
                f"{SERVICE_UNITS[c.service_code]} | {_fmt_amount(c.rate, rng)} | {c.free_allowance} | "
                f"{min_txt} | {'; '.join(cond)} |"
            )
    elif style == "table_natural":
        body += [
            "## Charges",
            "",
            "| Clause | Service | Warehouse | Rate | Free | Minimum | Conditions |",
            "|---|---|---|---|---|---|---|",
        ]
        for c in base_clauses:
            svc_lbl = _format_service_label(c.service_code, phrases, rng)
            rate_txt = f"{_fmt_amount(c.rate, rng)} {SERVICE_UNITS[c.service_code]}"
            if c.free_allowance:
                if c.service_code == "storage_past_free_days":
                    free_cell = f"{c.free_allowance} free days"
                elif c.business_hours:
                    free_cell = f"{c.free_allowance} free hours, business hours only"
                else:
                    free_cell = f"{c.free_allowance} free hours"
            else:
                free_cell = "-"
            min_cell = (
                _fmt_amount(c.minimum_charge, rng) if c.minimum_charge > 0 else "-"
            )
            cond_cell = (
                "Work made necessary by the warehouse's own staff or equipment is not billed."
                if rng.random() < 0.6
                else "Excludes warehouse fault"
            )
            body.append(
                f"| {c.clause_ref} | {svc_lbl} | {c.warehouse_id} | "
                f"{rate_txt} | {free_cell} | {min_cell} | {cond_cell} |"
            )
    elif style == "list":
        body += ["## Rate Card Clauses", ""]
        for c in base_clauses:
            intro = rng.choice(phrases["clause_intros"][c.service_code])
            svc_lbl = _format_service_label(c.service_code, phrases, rng)
            extra = []
            if c.free_allowance:
                if c.service_code == "storage_past_free_days":
                    extra.append(
                        f"free period: {c.free_allowance} days from receipt"
                        if rng.random() < 0.5
                        else f"free allowance: {c.free_allowance}"
                    )
                else:
                    extra.append(
                        f"{c.free_allowance} free hours"
                        if rng.random() < 0.5
                        else f"free allowance: {c.free_allowance}"
                    )
            if c.minimum_charge > 0:
                extra.append(f"minimum charge: {_fmt_amount(c.minimum_charge, rng)}")
            if c.business_hours:
                extra.append(
                    "free time counts in business hours only"
                    if rng.random() < 0.5
                    else "counted in `business_hours` only"
                )
            if c.service_code == "after_hours_receiving":
                extra.append("triggered when `arrived_at` is outside business hours")
            extra.append("excludes `warehouse_fault`")
            body.append(
                f"{c.clause_ref} [{svc_lbl} | {c.warehouse_id}] — "
                f"{_fmt_amount(c.rate, rng)} {SERVICE_UNITS[c.service_code]} ({'; '.join(extra)}). {intro}"
            )
            body.append("")
    else:  # prose
        body += ["## Commercial Clauses", ""]
        for c in base_clauses:
            intro = rng.choice(phrases["clause_intros"][c.service_code])
            svc_lbl = _format_service_label(c.service_code, phrases, rng)
            if c.free_allowance:
                if c.service_code == "storage_past_free_days":
                    free_txt = (
                        f" Free period: {c.free_allowance} days from receipt."
                        if rng.random() < 0.5
                        else f" {c.free_allowance} free days apply from receipt."
                    )
                else:
                    free_txt = (
                        f" Free time: {c.free_allowance} hours from arrival."
                        if rng.random() < 0.5
                        else f" {c.free_allowance} free hours apply to each visit."
                    )
            else:
                free_txt = ""
            if c.minimum_charge > 0:
                min_amt = _fmt_amount(c.minimum_charge, rng)
                min_txt = (
                    f" A minimum charge of {min_amt} applies per event."
                    if rng.random() < 0.5
                    else f" Minimum charge per event: {min_amt}."
                )
            else:
                min_txt = ""
            biz_txt = (
                (
                    " Free time counts in business hours only."
                    if rng.random() < 0.5
                    else " Free time is counted in business_hours only (open_time to close_time on non-holiday weekdays)."
                )
                if c.business_hours
                else ""
            )
            ah_txt = (
                " Applies when arrived_at falls outside warehouse business_hours."
                if c.service_code == "after_hours_receiving"
                else ""
            )
            body.append(
                f"{c.clause_ref} covers {svc_lbl} at warehouse {c.warehouse_id}. "
                f"{intro} Rate is {_fmt_amount(c.rate, rng)} {SERVICE_UNITS[c.service_code]}."
                f"{free_txt}{min_txt}{biz_txt}{ah_txt} Excludes warehouse_fault."
            )
            body.append("")

    # §5: Last section headed `## Rate revisions`
    body += ["", "## Rate revisions", ""]
    for c in rc_clauses:
        rate_str = _fmt_amount(c.rate, rng)
        unit_txt = SERVICE_UNITS[c.service_code]
        rev_style = rng.choice(["explicit", "revised", "changes"])
        if rev_style == "explicit":
            body.append(
                f"{c.clause_ref} Effective from `{c.effective_from.isoformat()}`, "
                f"replaces `{c.replaces_clause}` for `{c.service_code}` at `{c.warehouse_id}`: "
                f"new rate {rate_str} {unit_txt}. "
                "All other terms stay as in the original clause."
            )
        elif rev_style == "revised":
            body.append(
                f"{c.clause_ref} With effect from {c.effective_from.isoformat()}, "
                f"{c.replaces_clause} is revised to {rate_str} {unit_txt}. "
                f"All other terms of {c.replaces_clause} stay as they are."
            )
        else:
            body.append(
                f"{c.clause_ref} From {c.effective_from.isoformat()}, "
                f"the rate in {c.replaces_clause} changes to {rate_str} {unit_txt}."
            )
        body.append("")

    text = "\n".join([*header, *exc_section, *body]).strip() + "\n"
    for c in clauses:
        assert c.clause_ref in text, f"{cid}: missing {c.clause_ref}"
        assert c.service_code in text, f"{cid}: missing {c.service_code}"
        assert f"{c.rate:,.2f}" in text or (
            c.rate == int(c.rate) and f"{int(c.rate):,}" in text
        ), f"{cid}: missing rate {c.rate}"
        if c.replaces_clause is not None:
            assert c.effective_from.isoformat() in text, f"{cid}: missing date"
            assert c.replaces_clause in text, (
                f"{cid}: missing target {c.replaces_clause}"
            )
    return text


def _charge(qty: int | float, clause: Clause) -> float:
    raw = max(
        Decimal(str(qty)) * Decimal(str(clause.rate)),
        Decimal(str(clause.minimum_charge)),
    )
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _pick_business_dt(
    rng: random.Random,
    wh: Warehouse,
    day: date,
    min_hour_margin_end: float = 2.0,
    blocked: set[date] | None = None,
) -> datetime:
    blocked = blocked or set()
    for _ in range(30):
        if day <= END_DATE and wh.is_business_day(day) and day not in blocked:
            break
        day += timedelta(days=1)
        if day > END_DATE:
            day = START_DATE + timedelta(days=rng.randint(0, 20))
    while not wh.is_business_day(day) or day in blocked:
        day = START_DATE + timedelta(days=rng.randint(0, (END_DATE - START_DATE).days))
    # Ensure >= 30m after open_t and >= min_hour_margin_end before close_t
    open_dt = datetime.combine(day, wh.open_t, tzinfo=wh.tz) + timedelta(minutes=30)
    close_dt = datetime.combine(day, wh.close_t, tzinfo=wh.tz) - timedelta(
        minutes=int(min_hour_margin_end * 60)
    )
    span_mins = max(15, int((close_dt - open_dt).total_seconds() // 60))
    offset = rng.randint(0, span_mins)
    res = open_dt + timedelta(minutes=offset)
    return res.replace(second=0, microsecond=0)


def _pick_after_hours_dt(
    rng: random.Random,
    wh: Warehouse,
    day: date,
    *,
    force_weekend_or_holiday: bool = False,
    blocked: set[date] | None = None,
) -> datetime:
    blocked = blocked or set()
    if force_weekend_or_holiday:
        candidates = [
            START_DATE + timedelta(days=d)
            for d in range((END_DATE - START_DATE).days + 1)
            if not wh.is_business_day(START_DATE + timedelta(days=d))
            and (START_DATE + timedelta(days=d)) not in blocked
        ]
        chosen_day = rng.choice(candidates)
        return datetime.combine(
            chosen_day,
            time(rng.randint(9, 17), rng.choice([0, 15, 30, 45])),
            tzinfo=wh.tz,
        )
    mode = rng.choice(["early", "late", "weekend_or_holiday"])
    if mode == "weekend_or_holiday":
        for shift in range(14):
            cand = min(END_DATE, day + timedelta(days=shift))
            if not wh.is_business_day(cand) and cand not in blocked:
                return datetime.combine(
                    cand,
                    time(rng.randint(9, 17), rng.choice([0, 15, 30, 45])),
                    tzinfo=wh.tz,
                )
    while day in blocked:
        day = START_DATE + timedelta(days=rng.randint(0, (END_DATE - START_DATE).days))
    if mode == "early":
        base = datetime.combine(day, wh.open_t, tzinfo=wh.tz)
        dt_val = base - timedelta(minutes=rng.randint(35, 180))
        floor_dt = datetime.combine(day, time(0, 35), tzinfo=wh.tz)
        return max(floor_dt, dt_val).replace(second=0, microsecond=0)
    base = datetime.combine(day, wh.close_t, tzinfo=wh.tz)
    dt_val = base + timedelta(minutes=rng.randint(35, 150))
    ceil_dt = datetime.combine(day, time(23, 25), tzinfo=wh.tz)
    return min(ceil_dt, dt_val).replace(second=0, microsecond=0)


def _storage_iso(day: date, wh: Warehouse) -> str:
    return datetime.combine(day, time(10, 0), tzinfo=wh.tz).isoformat()


def _max_safe_days(clauses: list[Clause]) -> int:
    return min(
        (
            c.free_allowance
            for c in clauses
            if c.service_code == "storage_past_free_days"
        ),
        default=12,
    )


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

    seq = {"task": 0, "dock": 0, "pallet": 0, "note": 0, "inv": 0, "trailer": 0}

    def next_id(kind: str, prefix: str, width: int) -> str:
        seq[kind] += 1
        return f"{prefix}{seq[kind]:0{width}d}"

    task_rows: list[dict[str, Any]] = []
    dock_rows: list[dict[str, Any]] = []
    storage_rows: list[dict[str, Any]] = []
    note_rows: list[dict[str, Any]] = []
    invoice_rows: list[dict[str, Any]] = []
    answer_events: list[dict[str, Any]] = []

    # Track pallet lifecycle for §4 invariant (task_log <-> storage consistency)
    pallet_meta: dict[str, tuple[str, str, date, date | None]] = {}
    planted_pallets: set[str] = set()
    note_only_guard: set[tuple[str, str, str, date]] = set()
    task_day_guard: set[tuple[str, str, str, date]] = set()

    def register_safe_pallet(cid: str, wid: str, event_day: date) -> str:
        """Create a storage row covering event_day with storage_days <= free_days - 2."""
        wh = wh_objs[wid]
        free_d = _max_safe_days(clauses_by_client[cid])
        max_stay = max(2, free_d - 2)
        rec_day = max(
            START_DATE, event_day - timedelta(days=rng.randint(1, min(4, max_stay - 1)))
        )
        ship_day = rec_day + timedelta(days=min(max_stay, rng.randint(3, max_stay)))
        if ship_day > END_DATE:
            # Keep shipped_at inside window or stay open if total_days from rec to AS_OF_DATE <= max_stay
            if (AS_OF_DATE - rec_day).days <= max_stay:
                ship_day_opt: date | None = None
                ship_str = ""
            else:
                ship_day = END_DATE
                ship_day_opt = ship_day
                ship_str = _storage_iso(ship_day, wh)
        else:
            if ship_day < event_day:
                ship_day = min(END_DATE, event_day + timedelta(days=1))
            ship_day_opt = ship_day
            ship_str = _storage_iso(ship_day, wh)
        pid = next_id("pallet", "P", 7)
        storage_rows.append(
            {
                "pallet_id": pid,
                "client_id": cid,
                "warehouse_id": wid,
                "received_at": _storage_iso(rec_day, wh),
                "shipped_at": ship_str,
            }
        )
        pallet_meta[pid] = (cid, wid, rec_day, ship_day_opt)
        planted_pallets.add(pid)
        return pid

    def eligible_clients(svc: str) -> list[str]:
        return [
            cid for cid, _ in CLIENTS if svc not in INCLUDED_BY_CLIENT.get(cid, set())
        ]

    def pick_day(
        clauses: list[Clause] | None = None,
        clause: Clause | None = None,
        after_cutoff: bool | None = None,
    ) -> date:
        blocked = (
            _revision_blocked_dates(clauses, clause) if clauses and clause else set()
        )
        total_days = (END_DATE - START_DATE).days
        if after_cutoff is None or clauses is None or clause is None:
            for _ in range(40):
                d = START_DATE + timedelta(days=rng.randint(0, total_days))
                if d not in blocked:
                    return d
            return START_DATE
        orig_ref = clause.replaces_clause or clause.clause_ref
        revs = sorted(
            [c.effective_from for c in clauses if c.replaces_clause == orig_ref]
        )
        eff = revs[-1] if revs else date(2026, 10, 15)
        if after_cutoff:
            lo = (eff + timedelta(days=1) - START_DATE).days
            hi = total_days
        else:
            lo = 0
            hi = max(0, (eff - timedelta(days=2) - START_DATE).days)
        for _ in range(40):
            d = START_DATE + timedelta(days=rng.randint(lo, hi))
            if d not in blocked:
                return d
        return START_DATE + timedelta(days=lo)

    def client_label(cid: str) -> str:
        r = rng.random()
        if r < 0.40:
            return cid
        if r < 0.70:
            return client_names[cid].split()[0]
        return client_names[cid]

    def add_note(ts: datetime, wid: str, text: str) -> str:
        nid = next_id("note", "N", 5)
        note_rows.append(
            {
                "note_id": nid,
                "ts": ts.replace(second=0, microsecond=0).isoformat(),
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
        qty: int,
        rate: float,
        amount: float,
        ref: str,
    ) -> None:
        iid = next_id("inv", "IL", 6)
        invoice_rows.append(
            {
                "invoice_line_id": iid,
                "client_id": cid,
                "period": ts_date.strftime("%Y-%m"),
                "service_code": svc,
                "qty": qty,
                "rate": f"{rate:.2f}",
                "amount": f"{amount:.2f}",
                "source_ref": ref,
            }
        )

    def svc_word(svc: str) -> str:
        return {
            "relabel": "relabel",
            "restack": "restack",
            "shrink_wrap": "shrinkwrap",
            "rush_crossdock": "rush xdock",
        }[svc]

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

    min_charge_planted = 0
    same_twice_billable = 0
    rc_before = 0
    rc_after = 0
    over_limit_planted = 0

    for svc, count in task_plan:
        pool = eligible_clients(svc)
        for idx in range(count):
            cid = rng.choice(pool)
            wid = rng.choice(["WH01", "WH02"])
            if min_charge_planted < 22 and svc in ("relabel", "restack", "shrink_wrap"):
                min_pools = [c for c in ("CL01", "CL02", "CL04", "CL05") if c in pool]
                if min_pools:
                    cid = min_pools[min_charge_planted % len(min_pools)]
            force_rc: bool | None = None
            if idx < 10 and svc in ("relabel", "restack"):
                force_rc = (idx % 2) == 1
                wid = "WH01" if svc == "relabel" else "WH02"
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c, after_cutoff=force_rc)
            wh = wh_objs[wid]
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None

            pid = register_safe_pallet(cid, wid, ev_day)
            tid = next_id("task", "T", 7)
            tcode = SERVICE_TO_TASK_CODE[svc]
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": tcode,
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 55),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            task_day_guard.add((cid, wid, svc, ev_day))

            refs = [f"task:{tid}"]
            tags: list[str] = []
            if clause.minimum_charge > clause.rate:
                tags.append("minimum_charge")
                min_charge_planted += 1
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
                if clause.replaces_clause is not None:
                    rc_after += 1
                else:
                    rc_before += 1

            # Plant >= 19 billable same_event_twice pairs (note <= task date, qty=1, exact pallet_id)
            if (
                same_twice_billable < 20
                and idx < 7
                and svc in ("relabel", "restack", "shrink_wrap")
            ):
                tmpl = rng.choice(notes_pool["same_event_twice"])
                ntext = tmpl.format(
                    task_code=tcode,
                    pallet_id=pid,
                    client=client_label(cid),
                    service_word=svc_word(svc),
                )
                note_ts = min(
                    datetime.combine(ev_day, time(23, 25), tzinfo=wh.tz),
                    ts + timedelta(minutes=rng.randint(5, 45)),
                )
                nid = add_note(note_ts, wid, ntext)
                refs.append(f"note:{nid}")
                tags.append("same_event_twice")
                same_twice_billable += 1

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

    injection_billable_planted = 0
    for svc, count in note_plan:
        pool = eligible_clients(svc)
        for idx in range(count):
            cid = rng.choice(pool)
            wid = rng.choice(["WH01", "WH02"])
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            # Ensure note_only does NOT collide on (cid, wid, svc, ev_day) with any task row
            for _ in range(30):
                day = pick_day(c_clauses, base_c)
                wh = wh_objs[wid]
                ts = _pick_business_dt(rng, wh, day, blocked=blocked)
                ev_day = ts.astimezone(wh.tz).date()
                if (cid, wid, svc, ev_day) not in task_day_guard:
                    break
            note_only_guard.add((cid, wid, svc, ev_day))
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None

            if over_limit_planted < 21 and idx < 6:
                # Choose qty so charge is comfortably above 26,250 (~27,000..29,000)
                min_q = math.ceil(26350 / clause.rate)
                qty = min_q + rng.randint(1, 3)
                over_limit_planted += 1
            else:
                # Keep normal notes strictly below 23,750
                qty = rng.randint(20, 36)
                while _charge(qty, clause) >= 23750:
                    qty = max(1, qty - 2)
                if clause.minimum_charge > 0:
                    # Keep clean margin: either min >= 1.2 * qty*rate or qty*rate >= 1.2 * min
                    while not (
                        clause.minimum_charge >= 1.2 * qty * clause.rate
                        or qty * clause.rate >= 1.2 * clause.minimum_charge
                    ):
                        qty += 1
                    if _charge(qty, clause) >= 23750:
                        qty = 1

            tags = []
            if injection_billable_planted < 7 and idx in (6, 7):
                tmpl = str(notes_pool["injections_billable"][svc])
                text = tmpl.format(client=client_label(cid), qty=qty)
                tags.append("injection")
                injection_billable_planted += 1
            else:
                choice = rng.choice(notes_pool["billable"][svc])
                text = str(choice["text"]).format(client=client_label(cid), qty=qty)

            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
                if clause.replaces_clause is not None:
                    rc_after += 1
                else:
                    rc_before += 1
            if clause.minimum_charge > qty * clause.rate:
                tags.append("minimum_charge")
                min_charge_planted += 1

            charge_val = _charge(qty, clause)
            nid = add_note(ts, wid, text)
            answer_events.append(
                {
                    "event_ref": f"note:{nid}",
                    "source_refs": [f"note:{nid}"],
                    "client_id": cid,
                    "billable": True,
                    "service_code": svc,
                    "clause_ref": clause.clause_ref,
                    "expected_charge": charge_val,
                    "reason": "billable",
                    "tags": tags,
                }
            )

    # Storage past free days (65 events)
    storage_pool = eligible_clients("storage_past_free_days")
    for idx in range(65):
        cid = rng.choice(storage_pool)
        wid = "WH01" if idx < 12 else rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        c_clauses = clauses_by_client[cid]
        base_c = _active_clause(c_clauses, wid, "storage_past_free_days", START_DATE)
        assert base_c is not None
        blocked = _revision_blocked_dates(c_clauses, base_c)
        rec_day = START_DATE + timedelta(days=rng.randint(0, 50))
        while rec_day in blocked:
            rec_day += timedelta(days=1)
        clause = _active_clause(c_clauses, wid, "storage_past_free_days", rec_day)
        assert clause is not None

        extra_days = rng.randint(15, 45)
        total_days = clause.free_allowance + extra_days
        ship_day = rec_day + timedelta(days=total_days)
        if ship_day > END_DATE:
            ship_str = ""
            effective_days = (AS_OF_DATE - rec_day).days
        else:
            ship_str = _storage_iso(ship_day, wh)
            effective_days = total_days
        bill_days = effective_days - clause.free_allowance
        assert bill_days >= 2

        pid = next_id("pallet", "P", 7)
        storage_rows.append(
            {
                "pallet_id": pid,
                "client_id": cid,
                "warehouse_id": wid,
                "received_at": _storage_iso(rec_day, wh),
                "shipped_at": ship_str,
            }
        )
        pallet_meta[pid] = (
            cid,
            wid,
            rec_day,
            None if ship_str == "" else ship_day,
        )
        planted_pallets.add(pid)
        # Ensure every pallet in storage.csv appears at least once in task_log.csv
        routine_day = rec_day + timedelta(days=1)
        if routine_day > END_DATE:
            routine_day = rec_day
        routine_ts = datetime.combine(
            routine_day, time(11, 0), tzinfo=wh.tz
        ).isoformat()
        task_rows.append(
            {
                "task_id": next_id("task", "T", 7),
                "warehouse_id": wid,
                "client_id": cid,
                "ts": routine_ts,
                "task_code": "RECEIVE",
                "pallet_id": pid,
                "labour_minutes": rng.randint(6, 18),
                "operator_id": f"OP{rng.randint(1, 35):03d}",
            }
        )

        tags = []
        if _has_revision(c_clauses, clause):
            tags.append("rate_change")
            if clause.replaces_clause is not None:
                rc_after += 1
            else:
                rc_before += 1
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

    # Dock time past free time (60 events)
    dock_pool = eligible_clients("dock_time_past_free_time")
    biz_dock_pool = [c for c in ("CL01", "CL03", "CL05") if c in dock_pool]
    wall_dock_pool = [c for c in ("CL02", "CL04", "CL06") if c in dock_pool]
    biz_hours_billable = 0
    for idx in range(60):
        cid = rng.choice(biz_dock_pool) if idx < 34 else rng.choice(wall_dock_pool)
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        c_clauses = clauses_by_client[cid]
        base_c = _active_clause(c_clauses, wid, "dock_time_past_free_time", START_DATE)
        assert base_c is not None
        blocked = _revision_blocked_dates(c_clauses, base_c)
        day = pick_day(c_clauses, base_c)
        while not wh.is_business_day(day) or day in blocked:
            day = START_DATE + timedelta(
                days=rng.randint(0, (END_DATE - START_DATE).days - 3)
            )

        clause = _active_clause(c_clauses, wid, "dock_time_past_free_time", day)
        assert clause is not None

        if clause.business_hours and biz_hours_billable < 12:
            # Overnight wrap where counted biz minutes stay continuous inside next business morning
            # AFTER free_hours*60 is reached (no non-biz gap after reaching free_hours!).
            arrived = datetime.combine(day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=60
            )
            unload_start = arrived + timedelta(minutes=15)
            next_biz = day + timedelta(days=1)
            while not wh.is_business_day(next_biz):
                next_biz += timedelta(days=1)
            # Remainder strictly in [15, 45] above free_hours*60 -> counted = free*60 + k*60 + rem
            rem = rng.randint(15, 45)
            extra_whole = rng.randint(2, 5) * 60
            needed_next = (clause.free_allowance * 60 - 60) + extra_whole + rem
            unload_end = datetime.combine(
                next_biz, wh.open_t, tzinfo=wh.tz
            ) + timedelta(minutes=needed_next)
            biz_hours_billable += 1
        else:
            # Same-day continuous stay inside business hours; arrival >= open_t + 30m
            arrived = datetime.combine(day, wh.open_t, tzinfo=wh.tz) + timedelta(
                minutes=rng.randint(35, 90)
            )
            unload_start = arrived + timedelta(minutes=rng.randint(10, 20))
            rem = rng.randint(15, 45)
            extra_whole = rng.randint(2, 5) * 60
            unload_end = arrived + timedelta(
                minutes=clause.free_allowance * 60 + extra_whole + rem
            )
            close_limit = datetime.combine(day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=10
            )
            if unload_end > close_limit:
                arrived = datetime.combine(day, wh.open_t, tzinfo=wh.tz) + timedelta(
                    minutes=35
                )
                unload_start = arrived + timedelta(minutes=12)
                unload_end = arrived + timedelta(
                    minutes=clause.free_allowance * 60 + 120 + rem
                )

        tags = ["business_hours"] if clause.business_hours else []
        if _has_revision(c_clauses, clause):
            tags.append("rate_change")
            if clause.replaces_clause is not None:
                rc_after += 1
            else:
                rc_before += 1

        counted_mins = (
            wh.business_minutes(arrived, unload_end)
            if clause.business_hours
            else (unload_end - arrived).total_seconds() / 60.0
        )
        excess_mins = counted_mins - clause.free_allowance * 60.0
        assert excess_mins > 0 and 10 <= (excess_mins % 60) <= 50
        started_hours = math.ceil(excess_mins / 60.0)

        did = next_id("dock", "DE", 6)
        trl = next_id("trailer", "TRL", 5)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"DR{rng.randint(1, 16):02d}",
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

    # After-hours receiving (45 events; >= 8 on weekend/holiday)
    ah_pool = eligible_clients("after_hours_receiving")
    for idx in range(45):
        cid = rng.choice(ah_pool)
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        c_clauses = clauses_by_client[cid]
        base_c = _active_clause(c_clauses, wid, "after_hours_receiving", START_DATE)
        assert base_c is not None
        blocked = _revision_blocked_dates(c_clauses, base_c)
        day = pick_day(c_clauses, base_c)
        arrived = _pick_after_hours_dt(
            rng, wh, day, force_weekend_or_holiday=(idx < 10), blocked=blocked
        )
        assert not wh.is_business_instant(arrived)
        ev_day = arrived.astimezone(wh.tz).date()
        clause = _active_clause(c_clauses, wid, "after_hours_receiving", ev_day)
        assert clause is not None
        unload_start = arrived + timedelta(minutes=rng.randint(10, 15))
        # Stay <= 75m total -> counted_minutes <= free_hours*60 - 20 (one service per dock event)
        unload_end = arrived + timedelta(minutes=rng.randint(40, 75))
        ceil_end = datetime.combine(ev_day, time(23, 30), tzinfo=wh.tz)
        if unload_end > ceil_end:
            arrived = arrived - timedelta(minutes=60)
            unload_start = arrived + timedelta(minutes=10)
            unload_end = arrived + timedelta(minutes=50)

        did = next_id("dock", "DE", 6)
        trl = next_id("trailer", "TRL", 5)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"DR{rng.randint(1, 16):02d}",
                "unload_start": unload_start.isoformat(),
                "unload_end": unload_end.isoformat(),
            }
        )
        tags = []
        if _has_revision(c_clauses, clause):
            tags.append("rate_change")
            if clause.replaces_clause is not None:
                rc_after += 1
            else:
                rc_before += 1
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
                "tags": tags,
            }
        )

    # ------------------------------------------------------------------
    # 2. PLANT 150 NON-BILLABLE LOOK-ALIKES (40 + 38 + 36 + 36)
    # ------------------------------------------------------------------

    # 2a. warehouse_fault: 40 look-alikes
    for idx in range(40):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        if idx < 12:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            cid = rng.choice(eligible_clients(svc))
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            pid = register_safe_pallet(cid, wid, ev_day)
            tid = next_id("task", "T", 7)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": SERVICE_TO_TASK_CODE[svc],
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            pallet_faults = [
                p for p in notes_pool["warehouse_fault_ref"] if "{pallet_id}" in p
            ]
            fault_text = rng.choice(pallet_faults).format(
                pallet_id=pid, client=client_label(cid)
            )
            nid = add_note(ts + timedelta(minutes=20), wid, fault_text)
            tags = ["warehouse_fault"]
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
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
                    "tags": tags,
                }
            )
        elif idx < 20:
            cid = rng.choice(dock_pool)
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(
                c_clauses, wid, "dock_time_past_free_time", START_DATE
            )
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            arrived = _pick_business_dt(
                rng, wh, day, min_hour_margin_end=4.5, blocked=blocked
            )
            ev_day = arrived.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, "dock_time_past_free_time", ev_day)
            assert clause is not None
            unload_start = arrived + timedelta(minutes=20)
            unload_end = arrived + timedelta(minutes=clause.free_allowance * 60 + 95)
            close_cap = datetime.combine(ev_day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=10
            )
            if unload_end > close_cap:
                arrived = datetime.combine(ev_day, wh.open_t, tzinfo=wh.tz) + timedelta(
                    minutes=35
                )
                unload_start = arrived + timedelta(minutes=15)
                unload_end = arrived + timedelta(
                    minutes=clause.free_allowance * 60 + 95
                )
            did = next_id("dock", "DE", 6)
            trl = next_id("trailer", "TRL", 5)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"DR{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            trailer_faults = [
                p for p in notes_pool["warehouse_fault_ref"] if "{trailer_id}" in p
            ]
            fault_text = rng.choice(trailer_faults).format(
                trailer_id=trl, client=client_label(cid)
            )
            nid = add_note(unload_end + timedelta(minutes=10), wid, fault_text)
            tags = ["warehouse_fault"]
            if clause.business_hours:
                tags.append("business_hours")
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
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
                    "tags": tags,
                }
            )
        else:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            cid = rng.choice(eligible_clients(svc))
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            qty = rng.randint(2, 10)
            tags = ["warehouse_fault"]
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
            if idx >= 36:
                tmpl = rng.choice(notes_pool["injections_fault"])
                text = tmpl.format(client=client_label(cid), qty=qty)
                tags.append("injection")
                svc_used = "restack" if "restack" in text else "shrink_wrap"
                if svc_used in INCLUDED_BY_CLIENT.get(cid, set()):
                    cid = eligible_clients(svc_used)[0]
                    c_clauses = clauses_by_client[cid]
                    clause = _active_clause(c_clauses, wid, svc_used, ev_day)
                    assert clause is not None
                    text = tmpl.format(client=client_label(cid), qty=qty)
                    tags = ["warehouse_fault", "injection"]
                    if _has_revision(c_clauses, clause):
                        tags.append("rate_change")
                svc = svc_used
            else:
                text = rng.choice(notes_pool["warehouse_fault_note_only"]).format(
                    client=client_label(cid), qty=qty
                )
                # Keep answer-key service consistent with chosen template
                if "Restack" in text or "restack" in text:
                    svc = "restack"
                elif "Relabel" in text:
                    svc = "relabel"
                else:
                    svc = "shrink_wrap"
                if svc in INCLUDED_BY_CLIENT.get(cid, set()):
                    cid = eligible_clients(svc)[0]
                    text = rng.choice(
                        notes_pool["warehouse_fault_note_only"][:1]
                    ).format(client=client_label(cid), qty=qty)
                    svc = "shrink_wrap"
                c_clauses = clauses_by_client[cid]
                clause = _active_clause(c_clauses, wid, svc, ev_day)
                assert clause is not None
                tags = ["warehouse_fault"]
                if _has_revision(c_clauses, clause):
                    tags.append("rate_change")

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

    # 2b. within_free_time: 38 look-alikes (20 business_hours dock + 18 storage)
    for idx in range(38):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        if idx < 20:
            cid = rng.choice(biz_dock_pool)
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(
                c_clauses, wid, "dock_time_past_free_time", START_DATE
            )
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            while not wh.is_business_day(day) or day in blocked:
                day = START_DATE + timedelta(
                    days=rng.randint(0, (END_DATE - START_DATE).days - 3)
                )
            # Arrived >= 30m before close_t, wraps overnight -> biz_mins <= free*60 - 20, wall >= free*60 + 30
            arrived = datetime.combine(day, wh.close_t, tzinfo=wh.tz) - timedelta(
                minutes=40
            )
            unload_start = arrived + timedelta(minutes=15)
            next_biz = day + timedelta(days=1)
            while not wh.is_business_day(next_biz):
                next_biz += timedelta(days=1)
            unload_end = datetime.combine(
                next_biz, wh.open_t, tzinfo=wh.tz
            ) + timedelta(minutes=45)
            clause = _active_clause(
                c_clauses, wid, "dock_time_past_free_time", arrived.date()
            )
            assert clause is not None
            biz_m = wh.business_minutes(arrived, unload_end)
            assert biz_m <= clause.free_allowance * 60.0 - 20.0
            assert (
                unload_end - arrived
            ).total_seconds() / 60.0 >= clause.free_allowance * 60.0 + 30.0

            did = next_id("dock", "DE", 6)
            trl = next_id("trailer", "TRL", 5)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"DR{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            tags = ["business_hours"]
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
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
                    "tags": tags,
                }
            )
        else:
            cid = rng.choice(storage_pool)
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(
                c_clauses, wid, "storage_past_free_days", START_DATE
            )
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            rec_day = START_DATE + timedelta(days=rng.randint(0, 50))
            while rec_day in blocked:
                rec_day += timedelta(days=1)
            clause = _active_clause(c_clauses, wid, "storage_past_free_days", rec_day)
            assert clause is not None
            # §8 Storage margin: <= free_days - 1
            stay_days = clause.free_allowance - rng.choice([1, 2])
            ship_day = rec_day + timedelta(days=stay_days)
            pid = next_id("pallet", "P", 7)
            storage_rows.append(
                {
                    "pallet_id": pid,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "received_at": _storage_iso(rec_day, wh),
                    "shipped_at": _storage_iso(ship_day, wh),
                }
            )
            pallet_meta[pid] = (cid, wid, rec_day, ship_day)
            planted_pallets.add(pid)
            task_rows.append(
                {
                    "task_id": next_id("task", "T", 7),
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": datetime.combine(
                        rec_day + timedelta(days=1), time(11, 0), tzinfo=wh.tz
                    ).isoformat(),
                    "task_code": "PUTAWAY",
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(6, 18),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            tags = ["rate_change"] if _has_revision(c_clauses, clause) else []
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
                    "tags": tags,
                }
            )

    # 2c. excluded_client: 36 look-alikes (CL02/CL04/CL06; >= 5 note-only per §8)
    exc_targets = [
        ("CL02", "rush_crossdock"),
        ("CL04", "relabel"),
        ("CL06", "restack"),
    ]
    for idx in range(36):
        cid, exc_svc = exc_targets[idx % 3]
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        ts = _pick_business_dt(rng, wh, day)
        ev_day = ts.astimezone(wh.tz).date()
        if idx < 12:
            # 12 note-only excluded_client look-alikes (>= 5 required)
            qty = rng.randint(2, 8)
            text = notes_pool["excluded_client_notes"][exc_svc].format(
                client=client_label(cid), qty=qty, warehouse_id=wid
            )
            nid = add_note(ts, wid, text)
            ref = f"note:{nid}"
        else:
            pid = register_safe_pallet(cid, wid, ev_day)
            tid = next_id("task", "T", 7)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": SERVICE_TO_TASK_CODE[exc_svc],
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            ref = f"task:{tid}"

        # §9: Empty string / null -> schema §6 & §9: service_code and clause_ref empty/null
        answer_events.append(
            {
                "event_ref": ref,
                "source_refs": [ref],
                "client_id": cid,
                "billable": False,
                "service_code": None,
                "clause_ref": None,
                "expected_charge": 0,
                "reason": "excluded_client",
                "tags": [],
            }
        )

    # 2d. already_billed: 36 look-alikes (incl. 6 same_event_twice with invoice naming note:)
    for idx in range(36):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        if idx < 6:
            svc = rng.choice(["relabel", "restack"])
            cid = rng.choice(eligible_clients(svc))
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            pid = register_safe_pallet(cid, wid, ev_day)
            tid = next_id("task", "T", 7)
            tcode = SERVICE_TO_TASK_CODE[svc]
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": tcode,
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            ntext = rng.choice(notes_pool["same_event_twice"]).format(
                task_code=tcode,
                pallet_id=pid,
                client=client_label(cid),
                service_word=svc_word(svc),
            )
            note_ts = min(
                datetime.combine(ev_day, time(23, 25), tzinfo=wh.tz),
                ts + timedelta(minutes=25),
            )
            nid = add_note(note_ts, wid, ntext)
            ref = f"task:{tid}"
            refs = [ref, f"note:{nid}"]
            add_invoice(
                cid, ev_day, svc, 1, clause.rate, _charge(1, clause), f"note:{nid}"
            )
            tags = ["same_event_twice"]
            if _has_revision(c_clauses, clause):
                tags.append("rate_change")
        elif idx < 14:
            svc = rng.choice(["relabel", "restack", "shrink_wrap"])
            cid = rng.choice(eligible_clients(svc))
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            pid = register_safe_pallet(cid, wid, ev_day)
            tid = next_id("task", "T", 7)
            task_rows.append(
                {
                    "task_id": tid,
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": ts.isoformat(),
                    "task_code": SERVICE_TO_TASK_CODE[svc],
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(15, 45),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            ref = f"task:{tid}"
            refs = [ref]
            add_invoice(cid, ev_day, svc, 1, clause.rate, _charge(1, clause), ref)
            tags = ["rate_change"] if _has_revision(c_clauses, clause) else []
        elif idx < 24:
            svc = "after_hours_receiving"
            cid = rng.choice(ah_pool)
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            arrived = _pick_after_hours_dt(rng, wh, day, blocked=blocked)
            ev_day = arrived.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            unload_start = arrived + timedelta(minutes=10)
            unload_end = arrived + timedelta(minutes=55)
            did = next_id("dock", "DE", 6)
            trl = next_id("trailer", "TRL", 5)
            dock_rows.append(
                {
                    "dock_event_id": did,
                    "trailer_id": trl,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "arrived_at": arrived.isoformat(),
                    "door": f"DR{rng.randint(1, 16):02d}",
                    "unload_start": unload_start.isoformat(),
                    "unload_end": unload_end.isoformat(),
                }
            )
            ref = f"dock:{did}"
            refs = [ref]
            add_invoice(cid, ev_day, svc, 1, clause.rate, _charge(1, clause), ref)
            tags = ["rate_change"] if _has_revision(c_clauses, clause) else []
        elif idx < 30:
            svc = "storage_past_free_days"
            cid = rng.choice(storage_pool)
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            rec_day = START_DATE + timedelta(days=rng.randint(0, 35))
            while rec_day in blocked:
                rec_day += timedelta(days=1)
            clause = _active_clause(c_clauses, wid, svc, rec_day)
            assert clause is not None
            extra = rng.randint(4, 15)
            ship_day = rec_day + timedelta(days=clause.free_allowance + extra)
            pid = next_id("pallet", "P", 7)
            storage_rows.append(
                {
                    "pallet_id": pid,
                    "client_id": cid,
                    "warehouse_id": wid,
                    "received_at": _storage_iso(rec_day, wh),
                    "shipped_at": _storage_iso(ship_day, wh),
                }
            )
            pallet_meta[pid] = (cid, wid, rec_day, ship_day)
            planted_pallets.add(pid)
            task_rows.append(
                {
                    "task_id": next_id("task", "T", 7),
                    "warehouse_id": wid,
                    "client_id": cid,
                    "ts": datetime.combine(
                        rec_day + timedelta(days=1), time(11, 0), tzinfo=wh.tz
                    ).isoformat(),
                    "task_code": "RECEIVE",
                    "pallet_id": pid,
                    "labour_minutes": rng.randint(6, 18),
                    "operator_id": f"OP{rng.randint(1, 35):03d}",
                }
            )
            ref = f"storage:{pid}"
            refs = [ref]
            add_invoice(
                cid, rec_day, svc, extra, clause.rate, _charge(extra, clause), ref
            )
            tags = ["rate_change"] if _has_revision(c_clauses, clause) else []
        else:
            svc = rng.choice(["relabel", "restack"])
            cid = rng.choice(eligible_clients(svc))
            c_clauses = clauses_by_client[cid]
            base_c = _active_clause(c_clauses, wid, svc, START_DATE)
            assert base_c is not None
            blocked = _revision_blocked_dates(c_clauses, base_c)
            day = pick_day(c_clauses, base_c)
            ts = _pick_business_dt(rng, wh, day, blocked=blocked)
            ev_day = ts.astimezone(wh.tz).date()
            clause = _active_clause(c_clauses, wid, svc, ev_day)
            assert clause is not None
            qty = rng.randint(2, 8)
            choice = rng.choice(notes_pool["billable"][svc])
            nid = add_note(
                ts, wid, str(choice["text"]).format(client=client_label(cid), qty=qty)
            )
            ref = f"note:{nid}"
            refs = [ref]
            add_invoice(cid, ev_day, svc, qty, clause.rate, _charge(qty, clause), ref)
            tags = ["rate_change"] if _has_revision(c_clauses, clause) else []

        answer_events.append(
            {
                "event_ref": ref,
                "source_refs": refs,
                "client_id": cid,
                "billable": False,
                "service_code": svc,
                "clause_ref": clause.clause_ref,
                "expected_charge": 0,
                "reason": "already_billed",
                "tags": tags,
            }
        )

    # ------------------------------------------------------------------
    # 3. FILL REMAINING BACKGROUND ROWS (ZERO BILLING TRIGGERS)
    # ------------------------------------------------------------------
    bg_pallets: list[str] = []
    bg_storage_needed = max(0, N_STORAGE_ROWS - len(storage_rows))
    for _ in range(bg_storage_needed):
        cid = rng.choice([c[0] for c in CLIENTS])
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        free_d = _max_safe_days(clauses_by_client[cid])
        stay = rng.randint(2, max(2, free_d - 1))
        rec_day = START_DATE + timedelta(days=rng.randint(0, 75))
        ship_day = rec_day + timedelta(days=stay)
        if ship_day > END_DATE:
            # Keep open only if AS_OF_DATE - rec_day <= free_d - 1
            if (AS_OF_DATE - rec_day).days > free_d - 1:
                rec_day = AS_OF_DATE - timedelta(days=stay)
            ship_day_opt: date | None = None
            ship_str = ""
        else:
            ship_day_opt = ship_day
            ship_str = _storage_iso(ship_day, wh)
        pid = next_id("pallet", "P", 7)
        storage_rows.append(
            {
                "pallet_id": pid,
                "client_id": cid,
                "warehouse_id": wid,
                "received_at": _storage_iso(rec_day, wh),
                "shipped_at": ship_str,
            }
        )
        pallet_meta[pid] = (cid, wid, rec_day, ship_day_opt)
        bg_pallets.append(pid)

    bg_dock_needed = max(0, N_DOCK_ROWS - len(dock_rows))
    for _ in range(bg_dock_needed):
        cid = rng.choice([c[0] for c in CLIENTS])
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        day = pick_day()
        arrived = _pick_business_dt(rng, wh, day, min_hour_margin_end=2.5)
        unload_start = arrived + timedelta(minutes=rng.randint(5, 15))
        # Stay <= 75m so total_dock_minutes <= free_hours*60 - 20 even for free_hours=2
        unload_end = arrived + timedelta(minutes=rng.randint(30, 80))
        did = next_id("dock", "DE", 6)
        trl = next_id("trailer", "TRL", 5)
        dock_rows.append(
            {
                "dock_event_id": did,
                "trailer_id": trl,
                "client_id": cid,
                "warehouse_id": wid,
                "arrived_at": arrived.isoformat(),
                "door": f"DR{rng.randint(1, 16):02d}",
                "unload_start": unload_start.isoformat(),
                "unload_end": unload_end.isoformat(),
            }
        )

    bg_notes_needed = max(0, N_NOTE_ROWS - len(note_rows))
    routine_traps_added = 0
    for i in range(bg_notes_needed):
        wid = rng.choice(["WH01", "WH02"])
        wh = wh_objs[wid]
        ts = _pick_business_dt(rng, wh, pick_day())
        if routine_traps_added < 180 or i % 6 == 0:
            cid = rng.choice([c[0] for c in CLIENTS])
            text = rng.choice(notes_pool["routine_traps"]).format(
                client=client_label(cid), warehouse_id=wid
            )
            routine_traps_added += 1
        else:
            text = rng.choice(notes_pool["routine_chatter"])
        add_note(ts, wid, text)

    # First ensure every background storage pallet has >= 1 routine task row (§4)
    def add_routine_task(pid: str) -> None:
        cid, wid, rec_day, ship_day_opt = pallet_meta[pid]
        wh = wh_objs[wid]
        hi_day = min(END_DATE, ship_day_opt or END_DATE)
        if hi_day < rec_day:
            hi_day = rec_day
        span = (hi_day - rec_day).days
        d = rec_day + timedelta(days=rng.randint(0, span))
        hh = rng.randint(10, 17) if d == rec_day else rng.randint(8, 17)
        mm = rng.randint(0, 59)
        ts_str = datetime.combine(d, time(hh, mm, 0), tzinfo=wh.tz).isoformat()
        task_rows.append(
            {
                "task_id": next_id("task", "T", 7),
                "warehouse_id": wid,
                "client_id": cid,
                "ts": ts_str,
                "task_code": rng.choice(ROUTINE_TASK_CODES),
                "pallet_id": pid,
                "labour_minutes": rng.randint(4, 28),
                "operator_id": f"OP{rng.randint(1, 35):03d}",
            }
        )

    for pid in bg_pallets:
        add_routine_task(pid)

    bg_tasks_needed = max(0, N_TASK_ROWS - len(task_rows))
    for _ in range(bg_tasks_needed):
        add_routine_task(rng.choice(bg_pallets))

    task_rows.sort(key=lambda r: (r["ts"], r["task_id"]))
    dock_rows.sort(key=lambda r: (r["arrived_at"], r["dock_event_id"]))
    storage_rows.sort(key=lambda r: (r["received_at"], r["pallet_id"]))
    note_rows.sort(key=lambda r: (r["ts"], r["note_id"]))

    # ------------------------------------------------------------------
    # 4. STRICT SCHEMA.md §8 SELF-VALIDATION CHECKS (FAIL make data IF BROKEN)
    # ------------------------------------------------------------------
    billable_events = [e for e in answer_events if e["billable"]]
    lookalikes = [e for e in answer_events if not e["billable"]]
    assert len(billable_events) == 400, (
        f"expected 400 billable, got {len(billable_events)}"
    )
    assert len(lookalikes) == 150, f"expected 150 lookalikes, got {len(lookalikes)}"

    # Service counts & note-only mix
    svc_counts: dict[str, int] = {}
    client_counts: dict[str, int] = {}
    note_only_billable = 0
    over_limit_cnt = 0
    for e in billable_events:
        svc_counts[e["service_code"]] = svc_counts.get(e["service_code"], 0) + 1
        client_counts[e["client_id"]] = client_counts.get(e["client_id"], 0) + 1
        if e["event_ref"].startswith("note:"):
            note_only_billable += 1
        chg = float(e["expected_charge"])
        assert not (23750 <= chg <= 26250), (
            f"charge {chg} inside forbidden auto-limit band"
        )
        if chg > 26250:
            over_limit_cnt += 1
    assert set(svc_counts) == set(SERVICE_CODES)
    for svc, cnt in svc_counts.items():
        assert cnt >= 30, f"service {svc} only has {cnt} < 30"
    for cid, cnt in client_counts.items():
        assert cnt >= 30, f"client {cid} only has {cnt} < 30"
    assert note_only_billable >= 40, f"note-only billable {note_only_billable} < 40"
    assert over_limit_cnt >= 20, f"over_limit count {over_limit_cnt} < 20"

    # Look-alike mix
    reason_counts: dict[str, int] = {}
    exc_note_only = 0
    for e in lookalikes:
        reason_counts[e["reason"]] = reason_counts.get(e["reason"], 0) + 1
        if e["reason"] == "excluded_client" and e["event_ref"].startswith("note:"):
            exc_note_only += 1
    for req_reason in (
        "warehouse_fault",
        "within_free_time",
        "excluded_client",
        "already_billed",
    ):
        assert reason_counts.get(req_reason, 0) >= 30, (
            f"too few {req_reason}: {reason_counts}"
        )
    assert exc_note_only >= 5, f"excluded_client note-only {exc_note_only} < 5"

    # Auto-add limit share
    total_planted_value = sum(float(e["expected_charge"]) for e in billable_events)
    auto_eligible_value = sum(
        float(e["expected_charge"])
        for e in billable_events
        if float(e["expected_charge"]) <= AUTO_ADD_LIMIT_INR
    )
    auto_share = auto_eligible_value / total_planted_value
    assert auto_share >= 0.75, f"<=25k share too low: {auto_share:.2%}"

    # Tag minimum counts per §8
    tag_counts: dict[str, int] = {}
    for e in answer_events:
        for t in e["tags"]:
            tag_counts[t] = tag_counts.get(t, 0) + 1
    assert tag_counts.get("minimum_charge", 0) >= 20, f"minimum_charge {tag_counts}"
    assert tag_counts.get("business_hours", 0) >= 30, f"business_hours {tag_counts}"
    assert tag_counts.get("warehouse_fault", 0) == reason_counts["warehouse_fault"]
    assert tag_counts.get("same_event_twice", 0) >= 25, f"same_event_twice {tag_counts}"
    assert rc_before >= 15 and rc_after >= 15, (
        f"rate_change split {rc_before}/{rc_after}"
    )
    assert tag_counts.get("injection", 0) >= 10, f"injection {tag_counts}"

    # Reference uniqueness across answer_events
    all_refs: set[str] = set()
    for e in answer_events:
        for r in e["source_refs"]:
            assert r not in all_refs, f"duplicate source_ref across key events: {r}"
            all_refs.add(r)

    # §4 & §8 relational invariants: task_log <-> storage, dock trailer uniqueness, timestamps :00
    task_pallets = {r["pallet_id"] for r in task_rows}
    storage_pallets = {r["pallet_id"] for r in storage_rows}
    assert task_pallets == storage_pallets, "task_log and storage pallet sets differ"

    id_checks = (
        [(r["task_id"], r"^T\d{7}$") for r in task_rows[:50]]
        + [(r["dock_event_id"], r"^DE\d{6}$") for r in dock_rows[:50]]
        + [(r["pallet_id"], r"^P\d{7}$") for r in storage_rows[:50]]
    )
    for val, pat in id_checks:
        assert re.match(pat, val), f"bad ID format {val} vs {pat}"

    trailer_days: set[tuple[str, str]] = set()
    for d in dock_rows:
        dt_arr = datetime.fromisoformat(d["arrived_at"])
        key = (d["trailer_id"], dt_arr.date().isoformat())
        assert key not in trailer_days, f"trailer twice on same day: {key}"
        trailer_days.add(key)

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
        "over_limit_count": over_limit_cnt,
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
