"""Tests for demo.server HTTP API endpoints and dataset path validation."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from demo.server import (
    _build_step_overrides,
    describe_usecase,
    make_server,
    model_status,
    resolve_safe_dataset,
    simulate_dataset,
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
            assert "model_configured" in health
            assert "model_provider" in health

        with urlopen(f"http://127.0.0.1:{port}/api/usecase", timeout=5) as resp:
            assert resp.status == 200
            uc = json.loads(resp.read().decode("utf-8"))
            assert len(uc["steps"]) == 7

        sim_bad = Request(
            f"http://127.0.0.1:{port}/api/simulate",
            data=json.dumps({"seed": "abc"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as sim_err:
            urlopen(sim_bad, timeout=5)
        assert sim_err.value.code == 400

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
            assert (
                opt_resp.headers.get("Access-Control-Allow-Origin")
                == "http://localhost:5173"
            )
    finally:
        server.shutdown()
        server.server_close()


def test_simulate_dataset_validation_and_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="integer"):
        simulate_dataset({"seed": True}, root=tmp_path)
    with pytest.raises(ValueError, match="between 1 and 999999"):
        simulate_dataset({"seed": 0}, root=tmp_path)

    def fake_gen(seed: int, out_dir: Path) -> SimpleNamespace:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "clients.csv").write_text(
            "client_id,name\nCL01,Test\n", encoding="utf-8"
        )
        (out_dir / "task_log.csv").write_text("task_id\nT1\n", encoding="utf-8")
        return SimpleNamespace(stats={"billable": 400, "seed": seed})

    monkeypatch.setattr("demo.server.generate_dataset", fake_gen)
    res = simulate_dataset({"seed": 505, "run_after": False}, root=tmp_path)
    assert res["seed"] == 505
    assert res["data_dir"] == "data/sim_505"
    assert res["stats"] == {"billable": 400, "seed": 505}
    assert "data/sim_505" in res["datasets"]


def test_model_status_hides_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_PROVIDER", "azure")
    monkeypatch.setenv("MODEL_ID", "gpt-6.2-sol")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "secret-should-not-appear")
    status = model_status()
    assert status == {
        "model_configured": True,
        "model_provider": "azure",
        "model_id": "gpt-6.2-sol",
    }
    assert "secret" not in json.dumps(status)


def test_static_spa_serving_and_traversal_guard(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<html><body>Studio</body></html>", encoding="utf-8"
    )
    (dist / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")

    server = make_server("127.0.0.1", 0, ROOT, static_dir=dist)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            assert "Studio" in resp.read().decode("utf-8")

        with urlopen(f"http://127.0.0.1:{port}/new", timeout=5) as resp:
            assert resp.status == 200
            assert "Studio" in resp.read().decode("utf-8")

        with urlopen(f"http://127.0.0.1:{port}/app.js", timeout=5) as resp:
            assert resp.status == 200
            assert "console.log" in resp.read().decode("utf-8")

        with pytest.raises(HTTPError) as err:
            urlopen(f"http://127.0.0.1:{port}/../secret.txt", timeout=5)
        assert err.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
