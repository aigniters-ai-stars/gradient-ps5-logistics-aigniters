# Gradient 2026 · Statement 5: 3PL Contract Billing Agent

**Team AIgniters** — Problem Statement 5 (*Logistics: Bill the extra work the contract already allows*).  
**Live Deployment (Azure Container Apps):** https://gradient-ps5-agent.victoriouspond-09573bed.eastus.azurecontainerapps.io/  
An end-to-end **Contract-to-Execution** Process Automation solution made up of three integrated components:

| Component | Location | Role |
|---|---|---|
| **Back-end (7-Block Agent + API)** | `blocks/`, `usecase/`, `contract/`, `demo/server.py` | Normalizes warehouse telemetry in DuckDB, builds a Knowledge Graph, parses markdown contracts, extracts billable events from tasks/docks/storage/notes, adjudicates via rules + bounded `Agent`, enforces the INR 25,000 auto-add limit, and exposes HTTP endpoints (`POST /api/run`, `POST /api/simulate`, `GET /api/*`). |
| **Agent Front-end (ROIzor Studio)** | `frontend/roizor-studio/` | Interactive React + TypeScript workflow studio where users compose/inspect the 7-block flow, configure parameters, trigger pipeline runs & synthetic seed simulations, inspect step-by-step timing/logs, and review KPI & Pass-Test scorecards. |
| **Simulator & Evaluator** | `data/generate.py`, `research/` | Deterministic synthetic 3PL warehouse data simulator (`--seed`), Pass-Test evaluator (`research/eval.py`), supervisor-note & prompt-injection benchmark (`research/eval_notes.py`), and model comparison runner (`research/experiments.py`). |

---

## 1. Repository Layout

| Folder / File | Purpose |
|---|---|
| `contract/` | Block contract, model adapters (`azure`, `foundry`, `bedrock`, `anthropic`, `openai`, offline), DuckDB `Store`, `Graph`, `Agent` loop, run record, and scoring helpers (unmodified starter contract). |
| `blocks/` | Seven contract-compliant blocks (`load_logistics_kpi`, `build_knowledge_graph`, `parse_contract_rules`, `find_structured_events`, `classify_supervisor_notes`, `decide_and_price`, `route_and_report`), each with `block.py`, `manifest.yaml`, and `test_block.py`. |
| `usecase/` | `usecase.yaml` (chains the 7 blocks and writes `research/results.json`) and `run.py` (pipeline runner). |
| `data/` | `SCHEMA.md` (agreed Statement 5 schema), `generate.py` (seed simulator), `templates/` (contract & note phrasing pools). Generated outputs (`data/out/`, `data/sim_*/`) are gitignored. |
| `demo/` | `server.py` (HTTP backend + Simulator API + SPA static asset server) and `test_server.py`. |
| `docs/` | [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) — standalone step-by-step cloud & local deployment guide. |
| `frontend/roizor-studio/` | ROIzor Studio UI connected to `/api/*` (`src/lib/backendApi.ts`, `RunPanel.tsx`, `ReportView.tsx`). |
| `research/` | `eval.py`, `eval_notes.py`, `experiments.py`, `decision_note.md`, `scorecard.md`, `experiments.json`, and `hand_labels.csv`. |
| `tests/` | Contract, manifest, model, store, graph, runner, scoring, and eval-notes test suites. |
| `Dockerfile` | Multi-stage production container (Node 22 UI build + Python 3.12 `uv` backend + pre-seeded `data/out`). |

---

## 2. Prerequisites & Configuration

- **Python**: `3.11+` (`3.12` recommended) and **[uv](https://docs.astral.sh/uv/)** (`curl -LsSf https://astral.sh/uv/install.sh | sh`)
- **Node.js**: `20.19+` (`22` recommended) and `npm` (for building/running `frontend/roizor-studio`)
- **Memory**: `2 GB+` RAM recommended for 150,000-row DuckDB processing and synthetic seed generation
- **Docker** *(optional, for container/cloud deployment)*

### Environment Variables (`.env`)

Copy `.env.example` to `.env` (gitignored; never commit keys):

```bash
cp .env.example .env
```

Key settings (leave `MODEL_PROVIDER=` empty to run on the deterministic/fuzzy offline fallback):

| Variable | Values / Purpose |
|---|---|
| `MODEL_PROVIDER` | `azure`, `foundry`, `bedrock`, `anthropic`, `openai`, or empty (offline) |
| `MODEL_ID` | Provider model or deployment name (e.g. `gpt-6.2-sol`, `claude-sonnet-5-5`) |
| `AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY` | Required when `MODEL_PROVIDER=azure` |
| `ANTHROPIC_FOUNDRY_RESOURCE` / `ANTHROPIC_FOUNDRY_API_KEY` | Required when `MODEL_PROVIDER=foundry` |
| `AWS_REGION` + `AWS_SHARED_CREDENTIALS_FILE` or IAM role | Required when `MODEL_PROVIDER=bedrock` |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | Required for direct `openai` / `anthropic` |
| `MODEL_BUDGET_USD` / `MODEL_PRICE_PER_MTOK` / `MODEL_TIMEOUT_S` | Per-run USD cap (default `2.0`), token pricing (`in,out`), and request timeout (`60`s) |
| `HOST` / `PORT` | Bind address & port for `demo.server` (defaults: `127.0.0.1` / `8787`; set `0.0.0.0` / `8080` in containers) |
| `ROIZOR_STATIC_DIR` / `CORS_ORIGIN` | Optional override for built SPA directory and allowed CORS origins |

---

## 3. Running Locally (Step by Step)

### Step 1 — Install Python dependencies & verify contract suite
```bash
make setup
make check
```
`make check` verifies formatting (`ruff format --check .`), linting (`ruff check .`), strict typing (`mypy`), and all unit + contract tests (`MODEL_PROVIDER= uv run pytest`).

### Step 2 — Run the Simulator & Back-end CLI
```bash
# 1. Generate synthetic warehouse data + answer key (SEED=42 -> data/out)
make data SEED=42 OUT=data/out

# 2. Dry-run the 7-block pipeline
make demo DATA_DIR=data/out

# 3. Run unattended evaluation -> writes research/results.json and research/scorecard.md
make eval DATA_DIR=data/out

# 4. Run live outbox mode (writes outbox/auto_added_invoice_lines.json, analyst_exception_queue.json, revenue_recovery_report.md)
uv run python -m usecase.run usecase/usecase.yaml --no-dry-run --approve ask --data-dir data/out
```
*(Pass `--env-file .env` after `uv run` when invoking `python -m usecase.run` outside `make` with a live LLM.)*

### Step 3 — Run the Full-Stack Agent Front-end + Back-end + Simulator
**Option A: Development mode (two terminals)**
```bash
# Terminal 1: Start Python API + Simulator server on :8787
make demo-api
# or with .env loaded:
uv run --env-file .env python -m demo.server --port 8787

# Terminal 2: Start ROIzor Studio UI on :5173 (proxies /api -> :8787)
cd frontend/roizor-studio
npm install
npm run dev
```
Open `http://localhost:5173`, sign in with any email, select **Templates → 3PL unbilled extra-work billing (Statement 5)**, and use **Test run** (plus **Payload → Simulator** to pick datasets, toggle Dry run, or generate/score any new seed `1–999999`) and **Report** (KPIs + **Statement 5 Pass Test**).

**Option B: Single-server production mode (one command)**
```bash
cd frontend/roizor-studio && npm ci && npm run build && cd ../..
HOST=0.0.0.0 PORT=8080 uv run --env-file .env python -m demo.server
```
Open `http://localhost:8080` (serves both the built ROIzor Studio SPA and `/api/*`).

---

## 4. Running in Any Supported Cloud Environment

> For the full standalone cloud deployment, environment variable, and post-deploy smoke test guide, see **[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)**.

The provided multi-stage [`Dockerfile`](Dockerfile) packages the built **Agent Front-end**, **Back-end + 7 blocks**, and **Simulator** (`data/generate.py` + pre-seeded `data/out`) into one stateless HTTP service listening on `0.0.0.0:$PORT` (default `8080`) with health check `GET /api/health`.

### Option 1 — Any Container Host / Docker Engine
```bash
# 1. Build the unified image
docker build -t gradient-ps5-agent:latest .

# 2a. Run offline without needing a .env file (deterministic + fuzzy rules)
docker run --rm -p 8080:8080 gradient-ps5-agent:latest

# 2b. Or run with live LLM credentials from .env
docker run --rm -p 8080:8080 --env-file .env gradient-ps5-agent:latest
```
Open `http://<HOST_IP>:8080` and verify `curl http://localhost:8080/api/health`.

### Option 2 — Microsoft Azure (Azure Container Apps + ACR + Azure AI Foundry)
```bash
RESOURCE_GROUP="subhasis-hack26"
ACR_NAME="<your-acr-name>"
APP_NAME="gradient-ps5-agent"

# 1. Build and push image to Azure Container Registry
az acr build --registry "$ACR_NAME" --image "${APP_NAME}:latest" .

# 2. Deploy Container App with external HTTPS ingress on port 8080
az containerapp up \
  --name "$APP_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --registry-server "${ACR_NAME}.azurecr.io" \
  --image "${ACR_NAME}.azurecr.io/${APP_NAME}:latest" \
  --target-port 8080 \
  --ingress external \
  --env-vars \
    HOST=0.0.0.0 \
    PORT=8080 \
    MODEL_PROVIDER=azure \
    MODEL_ID=gpt-6.2-sol \
    AZURE_OPENAI_ENDPOINT="https://<your-resource>.services.ai.azure.com/openai/v1/responses" \
    AZURE_OPENAI_API_KEY="<your-azure-api-key>"
```
*(For Claude on Microsoft Foundry, set `MODEL_PROVIDER=foundry`, `MODEL_ID=<deployment-name>`, `ANTHROPIC_FOUNDRY_RESOURCE=<resource>`, and `ANTHROPIC_FOUNDRY_API_KEY=<key>`.)*

### Option 3 — Amazon Web Services (ECR + App Runner / ECS / EC2 + Bedrock)
1. Push image to Amazon ECR:
   ```bash
   aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com
   docker build -t <ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com/gradient-ps5-agent:latest .
   docker push <ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com/gradient-ps5-agent:latest
   ```
2. Run in **App Runner / ECS Fargate** (port `8080`, health check `GET /api/health`) with an IAM Task Role granting Bedrock `InvokeModel` and environment variables `HOST=0.0.0.0`, `PORT=8080`, `MODEL_PROVIDER=bedrock`, `AWS_REGION=us-east-1`, `MODEL_ID=global.anthropic.claude-sonnet-5-5` (or deploy directly on **EC2** using `docker run` or Option B).

### Option 4 — Google Cloud Platform (Cloud Run)
```bash
gcloud builds submit --tag gcr.io/<PROJECT_ID>/gradient-ps5-agent .
gcloud run deploy gradient-ps5-agent \
  --image gcr.io/<PROJECT_ID>/gradient-ps5-agent \
  --port 8080 \
  --allow-unauthenticated \
  --memory 2Gi \
  --set-env-vars "HOST=0.0.0.0,MODEL_PROVIDER=<provider>,MODEL_ID=<model-id>"
```

### Option 5 — Any Linux Cloud VM (Ubuntu / Debian)
```bash
# Install Node 22 + uv + Python 3.12, then:
make setup
make data SEED=42 OUT=data/out
cd frontend/roizor-studio && npm ci && npm run build && cd ../..
HOST=0.0.0.0 PORT=8080 uv run --env-file .env python -m demo.server
```

---

## 5. Verification & Post-Deployment Smoke Checks

1. **Automated test & lint gate:** `make check` (`256` tests incl. block contract tests) + `uv run pytest demo/test_server.py`.
2. **Health check:** `GET /api/health` returns `{"status": "ok", "statement": 5, "datasets": [...], "model_configured": ...}`.
3. **Interactive simulator check:** `POST /api/simulate` with `{"seed": 303, "run_after": true}` generates `data/sim_303`, runs all 7 blocks, and returns Pass-Test metrics (`total_recovery_rate >= 0.85`, `auto_recovery_rate >= 0.60`, `auto_right_rate >= 0.95`, `double_billed_events == 0`, `passed: true`).
4. **Judging parity (`_key/` removed):** `make eval DATA_DIR=<path>` continues to write `research/results.json` cleanly when `_key/` is removed.

---

## 6. Block Contract Rules (Preserved from Starter)

- **Isolation:** Every block in `blocks/` receives `ctx.store`, `ctx.graph`, `ctx.model`, `ctx.settings`, `ctx.dry_run`, `ctx.log`, and `ctx.outbox`. Blocks never import each other, `duckdb`, HTTP/SDK clients, or `os.environ`, and never access `_key/` (`tests/test_contract.py`).
- **Typed I/O & Manifest Parity:** Every block defines Pydantic `input_model`, `output_model`, and `settings_model` matching `manifest.yaml`.
- **Dry-run & Outbox:** `make eval` and `make demo` are dry runs (`outbox/` stays untouched unless `--no-dry-run` is passed). Every run records telemetry in `runs/<timestamp>.json` and appends cost tracking to `runs/spend.csv`.
