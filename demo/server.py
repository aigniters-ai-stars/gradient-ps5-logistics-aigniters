"""Local HTTP API server connecting ROIzor Studio to the Statement 5 7-block pipeline.

Run:
    uv run python -m demo.server --port 8787
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from contract.manifest import load_manifest
from contract.scoring import key_path, load_key
from data.generate import generate as generate_dataset
from research.eval import score_statement5
from usecase.run import ROOT, load_usecase, run_usecase

USECASE_PATH = ROOT / "usecase" / "usecase.yaml"
RUNS_DIR = ROOT / "runs"
MAX_BODY_BYTES = 65_536
_RUN_LOCK = threading.Lock()
_LAST_EXECUTE_CACHE: dict[str, dict[str, Any]] = {}


def discover_datasets(root: Path = ROOT) -> list[str]:
    """List valid dataset folders inside the workspace root."""
    datasets: list[str] = []
    candidates = [root / "data" / "out", *sorted(root.iterdir())]
    if (root / "data").is_dir():
        candidates.extend(sorted((root / "data").iterdir()))
    seen: set[Path] = set()
    for path in candidates:
        if not path.is_dir():
            continue
        resolved = path.resolve()
        if resolved in seen or not resolved.is_relative_to(root.resolve()):
            continue
        if (resolved / "clients.csv").is_file() and (
            resolved / "task_log.csv"
        ).is_file():
            seen.add(resolved)
            datasets.append(str(resolved.relative_to(root.resolve())))
    return datasets


def resolve_safe_dataset(raw_dir: str | None, root: Path = ROOT) -> Path:
    """Resolve and validate a dataset directory inside the workspace root."""
    root_resolved = root.resolve()
    target = (root_resolved / (raw_dir or "data/out")).resolve()
    if not target.is_relative_to(root_resolved):
        raise ValueError("dataset path must stay inside the repository root")
    if not (target / "clients.csv").is_file():
        raise ValueError(f"dataset folder is missing clients.csv: {target.name}")
    return target


def describe_usecase(root: Path = ROOT) -> dict[str, Any]:
    """Return usecase YAML steps enriched with each block's manifest metadata."""
    uc_path = root / "usecase" / "usecase.yaml"
    usecase = load_usecase(uc_path)
    blocks_dir = root / usecase.blocks_dir
    steps_meta: list[dict[str, Any]] = []
    for step in usecase.steps:
        entry: dict[str, Any] = {
            "id": step.id,
            "type": step.type,
            "block": step.block,
            "settings": step.settings,
            "inputs": step.inputs,
        }
        if step.block:
            manifest = load_manifest(blocks_dir / step.block / "manifest.yaml")
            entry["manifest"] = {
                "name": manifest.name,
                "version": manifest.version,
                "description": manifest.description.strip(),
                "data_needed": manifest.data_needed,
                "writes": manifest.writes,
                "needs_approval": manifest.needs_approval,
                "use_case_types": manifest.use_case_types,
            }
        steps_meta.append(entry)
    return {
        "name": usecase.name,
        "statement": usecase.statement,
        "description": usecase.description,
        "data_dir": usecase.data_dir,
        "datasets": discover_datasets(root),
        "steps": steps_meta,
    }


def list_run_records(
    runs_dir: Path = RUNS_DIR, limit: int = 10
) -> list[dict[str, Any]]:
    """Return recent run summaries from runs/*.json (newest first)."""
    if not runs_dir.is_dir():
        return []
    files = sorted(runs_dir.glob("*.json"), reverse=True)[:limit]
    items: list[dict[str, Any]] = []
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items.append(
            {
                "run_id": raw.get("run_id", path.stem),
                "usecase": raw.get("usecase"),
                "started_at": raw.get("started_at"),
                "finished_at": raw.get("finished_at"),
                "status": raw.get("status"),
                "dry_run": raw.get("dry_run"),
                "model": raw.get("model"),
                "data_dir": raw.get("data_dir"),
                "total_model_calls": raw.get("total_model_calls", 0),
                "total_cost_usd": raw.get("total_cost_usd", 0.0),
                "steps": [
                    {
                        "step_id": s.get("step_id"),
                        "block": s.get("block"),
                        "status": s.get("status"),
                        "seconds": s.get("seconds", 0.0),
                        "notes": (s.get("record") or {}).get("notes", []),
                        "model_calls": len(
                            (s.get("record") or {}).get("model_calls", [])
                        ),
                        "cost_usd": (s.get("record") or {}).get("cost_usd", 0.0),
                    }
                    for s in raw.get("steps", [])
                ],
            }
        )
    return items


def _build_step_overrides(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build validated per-step runtime setting overrides from an API /api/run payload."""
    overrides: dict[str, dict[str, Any]] = {}

    dock_hours = payload.get("default_free_dock_hours")
    storage_days = payload.get("default_free_storage_days")
    se_cfg: dict[str, Any] = {}
    if (
        isinstance(dock_hours, (int, float))
        and not isinstance(dock_hours, bool)
        and dock_hours >= 0
    ):
        se_cfg["default_free_dock_hours"] = float(dock_hours)
    if (
        isinstance(storage_days, int)
        and not isinstance(storage_days, bool)
        and storage_days >= 0
    ):
        se_cfg["default_free_storage_days"] = storage_days
    if se_cfg:
        overrides["structured_events"] = se_cfg

    note_method = payload.get("note_method")
    if note_method in ("keyword", "model", "model_with_clauses"):
        overrides["notes"] = {"note_method": note_method}

    priced_cfg: dict[str, Any] = {}
    if "use_agent" in payload:
        priced_cfg["use_agent"] = bool(payload["use_agent"])
    max_cases = payload.get("max_agent_cases")
    if (
        isinstance(max_cases, int)
        and not isinstance(max_cases, bool)
        and max_cases >= 0
    ):
        priced_cfg["max_agent_cases"] = max_cases
    max_steps = payload.get("max_steps_per_case")
    if (
        isinstance(max_steps, int)
        and not isinstance(max_steps, bool)
        and max_steps >= 1
    ):
        priced_cfg["max_steps_per_case"] = max_steps
    if priced_cfg:
        overrides["priced"] = priced_cfg

    route_cfg: dict[str, Any] = {}
    if "currency" in payload and isinstance(payload["currency"], str):
        cur = payload["currency"].strip().upper()[:8]
        if cur:
            route_cfg["currency"] = cur
    limit_inr = payload.get("limit_override_inr")
    if (
        isinstance(limit_inr, (int, float))
        and not isinstance(limit_inr, bool)
        and limit_inr > 0
    ):
        route_cfg["limit_override_inr"] = float(limit_inr)
    if route_cfg:
        overrides["route"] = route_cfg

    return overrides


def execute_pipeline(payload: dict[str, Any], root: Path = ROOT) -> dict[str, Any]:
    """Run the Statement 5 pipeline synchronously and return Studio-ready telemetry."""
    data_dir = resolve_safe_dataset(payload.get("data_dir"), root=root)
    dry_run = bool(payload.get("dry_run", True))
    overrides = _build_step_overrides(payload)

    logs: list[str] = []
    with _RUN_LOCK:
        run_res = run_usecase(
            root / "usecase" / "usecase.yaml",
            data_dir=data_dir,
            dry_run=dry_run,
            unattended=dry_run,
            approve="auto",
            overrides=overrides,
            log=logs.append,
        )

    score_payload: dict[str, Any] | None = None
    if run_res.results is not None and key_path(data_dir).exists():
        score = score_statement5(data_dir.name, run_res.results, load_key(data_dir))
        score_payload = asdict(score)
        score_payload["passed"] = score.passed

    route_out = run_res.outputs.get("route")
    route_data: dict[str, Any] = {}
    if route_out is not None:
        raw_route = route_out.model_dump(mode="json")
        analyst_lines = [
            ln for ln in raw_route.get("lines", []) if ln.get("route") == "analyst"
        ]
        auto_lines = [
            ln for ln in raw_route.get("lines", []) if ln.get("route") == "auto_added"
        ]
        route_data = {
            "auto_added_count": raw_route.get("auto_added_count", 0),
            "analyst_count": raw_route.get("analyst_count", 0),
            "auto_added_inr": raw_route.get("auto_added_inr", 0.0),
            "analyst_inr": raw_route.get("analyst_inr", 0.0),
            "total_recovered_inr": raw_route.get("total_recovered_inr", 0.0),
            "by_client": raw_route.get("by_client", {}),
            "by_clause": raw_route.get("by_clause", {}),
            "summary": raw_route.get("summary", ""),
            "analyst_sample": analyst_lines[:25],
            "auto_sample": auto_lines[:25],
        }

    rec = run_res.record
    payload_out: dict[str, Any] = {
        "run_id": rec.run_id,
        "status": rec.status,
        "dry_run": rec.dry_run,
        "model": rec.model,
        "data_dir": str(data_dir.relative_to(root.resolve())),
        "total_model_calls": rec.total_model_calls,
        "total_cost_usd": rec.total_cost_usd,
        "runtime_s": run_res.results.runtime_s if run_res.results else 0.0,
        "steps": [
            {
                "step_id": s.step_id,
                "block": s.block,
                "status": s.status,
                "seconds": s.seconds,
                "ms": round(s.seconds * 1000),
                "notes": s.record.notes if s.record else [],
                "model_calls": len(s.record.model_calls) if s.record else 0,
                "cost_usd": s.record.cost_usd if s.record else 0.0,
            }
            for s in rec.steps
        ],
        "route": route_data,
        "score": score_payload,
        "logs": logs,
    }
    _LAST_EXECUTE_CACHE[str(root.resolve())] = payload_out
    cache_path = root / "runs" / ".cache" / "last_execute.json"
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(payload_out), encoding="utf-8")
    except OSError:
        pass
    return payload_out


def _snapshot_from_disk(root: Path) -> dict[str, Any] | None:
    cache_path = root / "runs" / ".cache" / "last_execute.json"
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    res_path = root / "research" / "results.json"
    runs = list_run_records(root / "runs", limit=1)
    if not res_path.is_file() or not runs:
        return None
    try:
        from contract.scoring import as_dicts, load_results

        latest_run = runs[0]
        raw_dir = str(latest_run.get("data_dir") or "data/out")
        data_dir = Path(raw_dir) if Path(raw_dir).is_absolute() else (root / raw_dir)
        results = load_results(res_path)
        if results.model_calls != int(latest_run.get("total_model_calls") or 0):
            return None
        all_lines = as_dicts(results.records.get("lines", []))
        auto_lines = [ln for ln in all_lines if ln.get("route") == "auto_added"]
        analyst_lines = [ln for ln in all_lines if ln.get("route") == "analyst"]
        by_client: dict[str, float] = {}
        by_clause: dict[str, float] = {}
        for ln in all_lines:
            cid = str(ln.get("client_id") or "")
            cref = str(ln.get("clause_ref") or "")
            chg = float(ln.get("charge") or 0.0)
            by_client[cid] = round(by_client.get(cid, 0.0) + chg, 2)
            by_clause[f"{cid}:{cref}"] = round(
                by_clause.get(f"{cid}:{cref}", 0.0) + chg, 2
            )
        auto_inr = round(sum(float(ln.get("charge") or 0.0) for ln in auto_lines), 2)
        analyst_inr = round(
            sum(float(ln.get("charge") or 0.0) for ln in analyst_lines), 2
        )
        score_payload: dict[str, Any] | None = None
        if data_dir.is_dir() and key_path(data_dir).exists():
            key = load_key(data_dir)
            if results.statement != key.statement:
                return None
            sc = score_statement5(data_dir.name, results, key)
            score_payload = asdict(sc)
            score_payload["passed"] = sc.passed
        return {
            "run_id": latest_run.get("run_id", ""),
            "status": latest_run.get("status", "ok"),
            "dry_run": bool(latest_run.get("dry_run", True)),
            "model": latest_run.get("model", "offline"),
            "data_dir": str(data_dir.relative_to(root.resolve()))
            if data_dir.resolve().is_relative_to(root.resolve())
            else data_dir.name,
            "total_model_calls": latest_run.get("total_model_calls", 0),
            "total_cost_usd": latest_run.get("total_cost_usd", 0.0),
            "runtime_s": results.runtime_s,
            "steps": latest_run.get("steps", []),
            "route": {
                "auto_added_count": len(auto_lines),
                "analyst_count": len(analyst_lines),
                "auto_added_inr": auto_inr,
                "analyst_inr": analyst_inr,
                "total_recovered_inr": round(auto_inr + analyst_inr, 2),
                "by_client": by_client,
                "by_clause": by_clause,
                "analyst_sample": analyst_lines[:25],
                "auto_sample": auto_lines[:25],
            },
            "score": score_payload,
            "logs": [],
        }
    except Exception:
        return None


DEFAULT_CORS_ORIGINS = {
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
}


def model_status() -> dict[str, Any]:
    """Return non-secret model configuration status for Studio health telemetry."""
    provider = os.environ.get("MODEL_PROVIDER", "").strip().lower()
    model_id = os.environ.get("MODEL_ID", "").strip() or None
    return {
        "model_configured": bool(provider and provider not in ("none", "offline")),
        "model_provider": provider or "offline",
        "model_id": model_id,
    }


def simulate_dataset(payload: dict[str, Any], root: Path = ROOT) -> dict[str, Any]:
    """Generate a synthetic Statement 5 seed dataset via data.generate and optionally run it."""
    raw_seed = payload.get("seed", 101)
    if isinstance(raw_seed, bool) or not isinstance(raw_seed, int):
        raise ValueError("seed must be an integer between 1 and 999999")
    if raw_seed < 1 or raw_seed > 999_999:
        raise ValueError("seed must be between 1 and 999999")

    root_resolved = root.resolve()
    target_dir = (root_resolved / "data" / f"sim_{raw_seed}").resolve()
    if not target_dir.is_relative_to(root_resolved):
        raise ValueError("simulated dataset path must stay inside the repository root")

    regenerate = bool(payload.get("regenerate", False))
    with _RUN_LOCK:
        if regenerate or not (target_dir / "clients.csv").is_file():
            generated = generate_dataset(raw_seed, target_dir)
            stats: dict[str, Any] = generated.stats
        else:
            key = load_key(target_dir) if key_path(target_dir).exists() else None
            stats = {
                "reused": True,
                "planted_events": len(key.records.get("events", [])) if key else 0,
            }

    rel_dir = str(target_dir.relative_to(root_resolved))
    run_payload: dict[str, Any] | None = None
    if bool(payload.get("run_after", True)):
        run_payload = execute_pipeline({**payload, "data_dir": rel_dir}, root=root)

    return {
        "seed": raw_seed,
        "data_dir": rel_dir,
        "stats": stats,
        "datasets": discover_datasets(root),
        "run": run_payload,
    }


def latest_results_snapshot(root: Path = ROOT) -> dict[str, Any]:
    """Return latest scorecard/results snapshot if already generated on disk."""
    res_path = root / "research" / "results.json"
    sc_path = root / "research" / "scorecard.md"
    exp_path = root / "research" / "experiments.json"
    last_execute = _LAST_EXECUTE_CACHE.get(str(root.resolve())) or _snapshot_from_disk(
        root
    )
    return {
        "runs": list_run_records(root / "runs", limit=8),
        "has_results": res_path.is_file(),
        "scorecard_md": sc_path.read_text(encoding="utf-8")
        if sc_path.is_file()
        else "",
        "experiments": (
            yaml.safe_load(exp_path.read_text(encoding="utf-8"))
            if exp_path.is_file()
            else None
        ),
        "last_execute": last_execute,
    }


class StudioHandler(BaseHTTPRequestHandler):
    root: Path = ROOT
    static_dir: Path | None = None

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _allowed_origins(self) -> set[str]:
        origins = set(DEFAULT_CORS_ORIGINS)
        extra = os.environ.get("CORS_ORIGIN", "").strip()
        if extra:
            origins.update(o.strip() for o in extra.split(",") if o.strip())
        return origins

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin in self._allowed_origins():
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _serve_static(self, req_path: str) -> bool:
        if self.static_dir is None or not self.static_dir.is_dir():
            return False
        static_root = self.static_dir.resolve()
        rel = req_path.lstrip("/")
        candidate = (static_root / (rel or "index.html")).resolve()
        if not candidate.is_relative_to(static_root):
            return False
        target = candidate if candidate.is_file() else None
        if target is None and not Path(rel).suffix:
            fallback = static_root / "index.html"
            if fallback.is_file():
                target = fallback
        if target is None:
            return False
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        return True

    def _read_json_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
            return None
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "payload too large"}
            )
            return None
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
            return None
        if not isinstance(payload, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON object required"})
            return None
        return payload

    def _send_json(self, code: int, data: Any) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "statement": 5,
                    "datasets": discover_datasets(self.root),
                    **model_status(),
                },
            )
            return
        if path == "/api/usecase":
            self._send_json(HTTPStatus.OK, describe_usecase(self.root))
            return
        if path == "/api/runs":
            self._send_json(
                HTTPStatus.OK, {"runs": list_run_records(self.root / "runs", limit=15)}
            )
            return
        if path == "/api/latest":
            self._send_json(HTTPStatus.OK, latest_results_snapshot(self.root))
            return
        if not path.startswith("/api/") and self._serve_static(path):
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in ("/api/run", "/api/simulate"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        payload = self._read_json_body()
        if payload is None:
            return
        try:
            result = (
                simulate_dataset(payload, root=self.root)
                if path == "/api/simulate"
                else execute_pipeline(payload, root=self.root)
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"pipeline failed: {exc}"}
            )
            return
        self._send_json(HTTPStatus.OK, result)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def _default_static_dir(root: Path, override: str | None = None) -> Path | None:
    if override is not None:
        p = Path(override).expanduser().resolve()
        return p if p.is_dir() else None
    env_dir = os.environ.get("ROIZOR_STATIC_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser().resolve()
        return p if p.is_dir() else None
    built = root / "frontend" / "roizor-studio" / "dist"
    return built if (built / "index.html").is_file() else None


def make_server(
    host: str = "127.0.0.1",
    port: int = 8787,
    root: Path = ROOT,
    static_dir: Path | None = None,
) -> ThreadingHTTPServer:
    resolved_static = (
        static_dir if static_dir is not None else _default_static_dir(root)
    )

    class ConfiguredHandler(StudioHandler):
        pass

    ConfiguredHandler.root = root
    ConfiguredHandler.static_dir = resolved_static
    return ReusableThreadingHTTPServer((host, port), ConfiguredHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Statement 5 ROIzor Studio demo API")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")))
    parser.add_argument(
        "--static-dir",
        default=None,
        help="Optional directory of built Studio UI static assets (defaults to frontend/roizor-studio/dist if present)",
    )
    args = parser.parse_args()
    static_dir = _default_static_dir(ROOT, args.static_dir)
    server = make_server(args.host, args.port, ROOT, static_dir=static_dir)
    print(f"Statement 5 Demo API listening on http://{args.host}:{args.port}")
    if static_dir is not None:
        print(f"Serving ROIzor Studio static assets from {static_dir}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
