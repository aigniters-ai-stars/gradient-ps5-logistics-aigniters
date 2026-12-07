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
