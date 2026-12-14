# demo/ — Statement 5 (3PL Contract Billing) Demo Server & ROIzor Studio UI

This folder provides a lightweight HTTP API ([`demo/server.py`](server.py)) that wraps the real 7-block pipeline (`usecase.run.run_usecase(Path("usecase/usecase.yaml"), ...)`), the synthetic seed Simulator (`data.generate`), and Pass-Test scoring (`research.eval.score_statement5`) for ROIzor Studio.

## Running Locally (Dev Mode)

1. Start the Python Statement 5 demo API (port `8787`):
   ```bash
   make demo-api
   # or with an .env model key:
   uv run --env-file .env python -m demo.server --port 8787
   ```
2. Start ROIzor Studio (`Node 20.19+`):
   ```bash
   cd frontend/roizor-studio
   npm install
   npm run dev
   ```
3. Open `http://localhost:5173`, select **Templates → 3PL unbilled extra-work billing (Statement 5)** (under **3PL Contract Billing**), and open **Test run**:
   - Use **Runs** / **Timeline** to inspect real DuckDB + block execution timings.
   - Use **Payload** to switch datasets (`data/out`, `data-LogiNex`, `data/sim_*`), toggle **Dry run** vs. live outbox writes, or enter any seed (`1–999999`) and click **Generate & Run Seed**.
   - Open **Report** to inspect recovered INR KPIs, breakdowns by client/clause, and the **Statement 5 Pass Test** + tagged edge-case results.

## Production / Single-Origin Mode (Built SPA + API)

When `frontend/roizor-studio/dist` exists (via `npm run build`), `demo.server` serves both the UI and `/api/*` on a single port:

```bash
cd frontend/roizor-studio && npm run build && cd ../..
HOST=0.0.0.0 PORT=8080 uv run --env-file .env python -m demo.server
```

## Endpoints (`demo/server.py`)
- `GET /api/health` — service health, discovered datasets, and non-secret `MODEL_PROVIDER` / `MODEL_ID` status
- `GET /api/usecase` — 7-block pipeline graph enriched with `blocks/*/manifest.yaml` metadata
- `GET /api/runs` — recent run summaries from `runs/*.json`
- `GET /api/latest` — latest scorecard, experiment snapshot, and cached execution summary
- `POST /api/run` — runs `usecase/usecase.yaml` unattended on the selected `data_dir` with optional overrides (`dry_run`, `note_method`, `use_agent`, `max_agent_cases`, `limit_override_inr`, `currency`)
- `POST /api/simulate` — generates `data/sim_<seed>` via `data.generate` (`seed: 1..999999`) and optionally runs + scores it (`run_after=true`)
