from __future__ import annotations

import json
from pathlib import Path

from contract.block import make_context
from contract.model import FakeModel
from contract.store import Store

from .block import ClientIn, ParseContractRules, ParseContractsInput


def test_parses_varied_formats_and_repairs_bad_clause(tmp_path: Path) -> None:
    (tmp_path / "contracts").mkdir()
    # Table + dated amendment + one non-standard clause needing model repair
    (tmp_path / "contracts" / "CL01.md").write_text(
        "# Agreement CL01\n"
        "## Included services\n"
        "- `rush_crossdock` is included in base fee.\n"
        "| Clause | Warehouse | Service | Unit | Rate | Free | Minimum | Cond |\n"
        "|---|---|---|---|---:|---:|---:|---|\n"
        "| §1.1 | W01 | `relabel` | per pallet | 200.00 | 0 | 1200.00 | excludes warehouse_fault |\n"
        "### §6.1 `dock_time_past_free_time` (W01)\n"
        "- **Rate:** INR 1050.00 (per started hour)\n"
        "- **Free allowance:** 2\n"
        "- **Minimum charge:** INR 0.00\n"
        "- **Counting rule:** `business_hours` only\n"
        "§3.1 covers `shrink_wrap` at warehouse W02. Rate is INR 220.00 per pallet, with free allowance: 0 and minimum charge: INR 0.00.\n"
        "- **§8.1** — Effective from `2026-10-16`, replaces `§1.1` for `relabel` at `W01`: "
        "new rate **INR 230.00** per pallet (minimum=INR 1200.00).\n"
        "- **§2.1** custom phrasing missing currency prefix at W02 restack rate two hundred fifty\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL01,Acme,contracts/CL01.md\n",
        encoding="utf-8",
    )

    repaired_json = json.dumps(
        {
            "client_id": "CL01",
            "clause_ref": "§2.1",
            "warehouse_id": "WH02",
            "service_code": "restack",
            "unit": "per pallet",
            "rate": 250.0,
            "free_allowance": 0,
            "minimum_charge": 0.0,
            "business_hours": False,
            "effective_from": "1900-01-01",
            "replaces_clause": None,
            "exclusions": ["warehouse_fault"],
            "quote": "§2.1 restack WH02 INR 250",
        }
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    ctx = make_context(store=store, model=FakeModel([repaired_json]))

    out = (
        ParseContractRules()
        .run(
            ParseContractsInput(
                clients=[
                    ClientIn(
                        client_id="CL01",
                        name="Acme",
                        contract_file="contracts/CL01.md",
                    )
                ]
            ),
            ctx,
        )
        .output
    )

    assert len(out.rules) == 5
    assert out.repaired_count == 1
    assert out.failed_clauses == []
    dock_rule = next(r for r in out.rules if r.clause_ref == "§6.1")
    assert dock_rule.warehouse_id == "W01"
    assert dock_rule.free_allowance == 2
    assert dock_rule.business_hours is True
    prose_rule = next(r for r in out.rules if r.clause_ref == "§3.1")
    assert prose_rule.warehouse_id == "W02"
    assert prose_rule.rate == 220.0
    rc = next(r for r in out.rules if r.clause_ref == "§8.1")
    assert rc.replaces_clause == "§1.1"
    assert rc.effective_from == "2026-10-16"
    assert rc.rate == 230.0
    stored = store.query("SELECT COUNT(*) AS n FROM clean.contract_rules")
    assert stored[0]["n"] == 5


def test_handles_indian_currency_exclusion_clauses_and_revision_inheritance(
    tmp_path: Path,
) -> None:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "CL02.md").write_text(
        "# Warehousing services agreement: Brightkettle Home Appliances (CL02)\n"
        "## Exclusions\n"
        "§9.1 Service `rush_crossdock` at WH01 and WH02 is included in the base fee and not billed separately.\n"
        "## Clauses\n"
        "§1.1 covers `relabel` at WH01. Rate is Rs. 1,250 per pallet. Minimum charge: ₹2,500.\n"
        "§6.1 covers `dock_time_past_free_time` at WH01. Rate is 1,500 rupees per started hour. Free allowance: 2. Counted in business_hours only.\n"
        "## Rate revisions\n"
        "§8.1 Effective 2026-10-15, replaces §6.1 for `dock_time_past_free_time` at WH01: new rate ₹1,750 per started hour.\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL02,Brightkettle Home Appliances,contracts/CL02.md\n",
        encoding="utf-8",
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    out = (
        ParseContractRules()
        .run(
            ParseContractsInput(
                clients=[
                    ClientIn(
                        client_id="CL02",
                        name="Brightkettle Home Appliances",
                        contract_file="contracts/CL02.md",
                    )
                ]
            ),
            make_context(store=store),
        )
        .output
    )
    assert out.failed_clauses == []
    assert len(out.rules) == 3
    rev = next(r for r in out.rules if r.clause_ref == "§8.1")
    assert rev.rate == 1750.0
    assert rev.free_allowance == 2
    assert rev.business_hours is True


def test_cross_team_seven_column_table_prose_and_section90_revision(
    tmp_path: Path,
) -> None:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "CL03.md").write_text(
        "# Warehousing Services Agreement\n"
        "## Rate Schedule\n"
        "| Clause | Service | Warehouse | Rate | Free | Minimum | Conditions |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| §1.1 | extended storage (storage_past_free_days) | WH01 | ₹45 per pallet per calendar day | 17 free days | - | Excludes warehouse fault |\n"
        "| §2.2 | detention (dock_time_past_free_time) | WH01 | 222 rupees per hour | 3 free hours, business hours only | ₹900 | Excludes warehouse fault |\n"
        "| §3.1 | Relabeling (relabel) | WH01 | 159 rupees per pallet | - | - | Excludes warehouse fault |\n"
        "## Exclusions\n"
        "§4.1 Re-wrapping [shrink_wrap] at WH01 and WH02 is included in the monthly handling fee and is not charged separately.\n"
        "§5.1 The Client is not charged for restacking [restack] at WH01 and WH02: this work is covered by the handling fee.\n"
        "## Prose\n"
        "§6.1 Extra storage (storage_past_free_days) at WH02 is billed at INR 50 per pallet per calendar day.\n"
        "Free period: 13 days from receipt.\n"
        "A minimum charge of Rs. 600 applies per event.\n"
        "Free time counts in business hours only.\n"
        "## Rate revisions\n"
        "§90.1 With effect from 2026-10-17, §3.1 is revised to 399 rupees for each pallet. All other terms of §3.1 stay as they are.\n",
        encoding="utf-8",
    )
    (tmp_path / "clients.csv").write_text(
        "client_id,name,contract_file\nCL03,Velvetmoss Cosmetics,contracts/CL03.md\n",
        encoding="utf-8",
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    out = (
        ParseContractRules()
        .run(
            ParseContractsInput(
                clients=[
                    ClientIn(
                        client_id="CL03",
                        name="Velvetmoss Cosmetics",
                        contract_file="contracts/CL03.md",
                    )
                ]
            ),
            make_context(store=store),
        )
        .output
    )
    assert out.failed_clauses == []
    assert len(out.rules) == 5
    by_ref = {r.clause_ref: r for r in out.rules}
    assert by_ref["§1.1"].service_code == "storage_past_free_days"
    assert by_ref["§1.1"].warehouse_id == "WH01"
    assert by_ref["§1.1"].rate == 45.0
    assert by_ref["§1.1"].free_allowance == 17
    assert by_ref["§2.2"].business_hours is True
    assert by_ref["§2.2"].minimum_charge == 900.0
    assert by_ref["§6.1"].free_allowance == 13
    assert by_ref["§6.1"].minimum_charge == 600.0
    assert by_ref["§6.1"].business_hours is True
    assert by_ref["§90.1"].replaces_clause == "§3.1"
    assert by_ref["§90.1"].service_code == "relabel"
    assert by_ref["§90.1"].rate == 399.0
    assert by_ref["§90.1"].effective_from == "2026-10-17"


def test_dynamic_warehouses_and_custom_contract_file_path(tmp_path: Path) -> None:
    (tmp_path / "agreements").mkdir()
    (tmp_path / "agreements" / "acme_2026.md").write_text(
        "# Agreement\n"
        "§1.1 covers `relabel` at MUM_HUB1. Rate is INR 310.00 per pallet.\n",
        encoding="utf-8",
    )
    (tmp_path / "warehouses.csv").write_text(
        "warehouse_id,tz,open_time,close_time,holidays\n"
        "MUM_HUB1,Asia/Kolkata,08:00,20:00,\n",
        encoding="utf-8",
    )
    store = Store(dry_run=True)
    store.load_dir(tmp_path)
    store.write_query("clean.warehouses", "SELECT * FROM raw.warehouses")
    out = (
        ParseContractRules()
        .run(
            ParseContractsInput(
                clients=[
                    ClientIn(
                        client_id="ACME99",
                        name="Acme Logistics",
                        contract_file="agreements/acme_2026.md",
                    )
                ]
            ),
            make_context(store=store),
        )
        .output
    )
    assert len(out.rules) == 1
    assert out.rules[0].client_id == "ACME99"
    assert out.rules[0].warehouse_id == "MUM_HUB1"
    assert out.rules[0].rate == 310.0
