"""Tests for demo.server HTTP API endpoints and dataset path validation."""

from __future__ import annotations

import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from demo.server import (
    _build_step_overrides,
    describe_usecase,
    make_server,
    resolve_safe_dataset,
)
from usecase.run import ROOT


def test_build_step_overrides_filters_and_validates() -> None:
    overrides = _build_step_overrides(
        {
            "note_method": "model_with_clauses",
            "use_agent": False,
            "max_agent_cases": 15,
            "max_steps_per_case": 4,
            "default_free_dock_hours": 3,
            "default_free_storage_days": 10,
            "currency": "usd",
            "limit_override_inr": 30000,
        }
    )
    assert overrides == {
        "structured_events": {
            "default_free_dock_hours": 3.0,
            "default_free_storage_days": 10,
        },
        "notes": {"note_method": "model_with_clauses"},
        "priced": {"use_agent": False, "max_agent_cases": 15, "max_steps_per_case": 4},
        "route": {"currency": "USD", "limit_override_inr": 30000.0},
    }


def test_resolve_safe_dataset_rejects_traversal() -> None:
    with pytest.raises(ValueError, match="inside the repository root"):
        resolve_safe_dataset("../../etc", root=ROOT)


def test_describe_usecase_returns_seven_blocks() -> None:
    info = describe_usecase(ROOT)
    assert info["statement"] == 5
    assert [s["block"] for s in info["steps"]] == [
        "load_logistics_kpi",
        "build_knowledge_graph",
        "parse_contract_rules",
        "find_structured_events",
        "classify_supervisor_notes",
        "decide_and_price",
        "route_and_report",
    ]


def test_http_health_and_usecase_endpoints() -> None:
    server = make_server("127.0.0.1", 0, ROOT)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
            assert resp.status == 200
            health = json.loads(resp.read().decode("utf-8"))
            assert health["statement"] == 5
            assert "data/out" in health["datasets"]

        with urlopen(f"http://127.0.0.1:{port}/api/usecase", timeout=5) as resp:
            assert resp.status == 200
            uc = json.loads(resp.read().decode("utf-8"))
            assert len(uc["steps"]) == 7

        req = Request(
            f"http://127.0.0.1:{port}/api/run",
            data=json.dumps({"data_dir": "../../etc"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as err:
            urlopen(req, timeout=5)
        assert err.value.code == 400

        opt_req = Request(
            f"http://127.0.0.1:{port}/api/run",
            headers={"Origin": "http://localhost:5173"},
            method="OPTIONS",
        )
        with urlopen(opt_req, timeout=5) as opt_resp:
            assert opt_resp.status == 204
            assert opt_resp.read() == b""
            assert opt_resp.headers.get("Access-Control-Allow-Origin") == "http://localhost:5173"
    finally:
        server.shutdown()
        server.server_close()
