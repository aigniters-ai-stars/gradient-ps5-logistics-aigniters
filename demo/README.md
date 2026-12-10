# demo/ — Statement 5 (3PL Contract Billing) Demo Server & ROIzor Studio UI

This folder provides a lightweight HTTP API ([`demo/server.py`](server.py)) that wraps the real 7-block pipeline (`usecase.run.run_usecase(Path("usecase/usecase.yaml"), ...)`) for the ROIzor Studio front end.

## Running the Full-Stack Studio Demo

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
3. Open `http://localhost:5173`, select **Templates → 3PL unbilled extra-work billing (Statement 5)** (under **3PL Contract Billing**), and click **Test run** to execute the live 7-block DuckDB pipeline and inspect step timings, client/clause revenue breakdown, and the analyst exception queue under **Report**.

## Endpoints (`demo/server.py`)
- `GET /api/health` — workspace status and discovered datasets (`data/out`, `data-LogiNex`, …)
- `GET /api/usecase` — 7-block pipeline graph enriched with `blocks/*/manifest.yaml` metadata
- `GET /api/runs` — recent run summaries from `runs/*.json`
- `GET /api/latest` — latest scorecard & experiment snapshot
- `POST /api/run` — runs `usecase/usecase.yaml` unattended on the selected dataset (`dry_run=true`)
