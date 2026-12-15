# Deployment & Cloud Run Guide — Statement 5 (3PL Contract Billing)

Step-by-step instructions to build, configure, deploy, and verify all three components of the **Team AIgniters** Gradient 2026 Statement 5 solution in local or cloud environments (currently deployed at https://gradient-ps5-agent.victoriouspond-09573bed.eastus.azurecontainerapps.io/):

1. **Agent Front-end:** ROIzor Studio (`frontend/roizor-studio/`, React + TypeScript + Vite)
2. **Back-end + 7-Block Pipeline:** Statement 5 DuckDB blocks (`blocks/`), runner (`usecase/`), and HTTP server (`demo/server.py`)
3. **Simulator & Evaluator:** Synthetic 3PL warehouse data generator (`data/generate.py`), `POST /api/simulate`, and Pass-Test scorer (`research/eval.py`)

---

## 1. Architecture Overview for Deployment

For cloud deployments, the multi-stage [`Dockerfile`](../Dockerfile) packages all three components into **one stateless HTTP service**:

```
Client Browser / Evaluator
        │
        ├── GET  /*              ──▶ Built ROIzor Studio SPA (frontend/roizor-studio/dist)
        ├── GET  /api/health     ──▶ Service health, available datasets, model status
        ├── GET  /api/usecase    ──▶ 7-block pipeline & manifest metadata
        ├── GET  /api/runs       ──▶ Persisted run history (runs/*.json)
        ├── GET  /api/latest     ──▶ Cached results, scorecard & experiment benchmarks
        ├── POST /api/run        ──▶ Executes usecase/usecase.yaml on selected dataset
        └── POST /api/simulate   ──▶ Runs data/generate.py for any seed & scores Pass Test
```

- **Default dataset baked into container:** `data/out` (`seed 42`, 150,000 tasks, 20,000 docks, 7,500 storage rows, 3,050 notes, 6 contracts).
- **Zero-key resilience:** When `MODEL_PROVIDER` is unset or empty, the pipeline automatically uses its deterministic/fuzzy offline engine (`make eval` achieves `100.0%` PASS in ~`1.3s`). When a supported provider key is configured, supervisor-note classification (`model`) and tool-using adjudication (`Agent`) run live with automatic rule fallback on timeout/error.

---

## 2. Resource & Runtime Prerequisites

| Requirement | Minimum | Recommended | Notes |
|---|---|---|---|
| **CPU** | 1 vCPU | 2 vCPU | DuckDB SQL aggregation + Vite build |
| **Memory** | 2 GB RAM | 2–4 GB RAM | Required for 150k-row CSV loading & synthetic seed generation |
| **Python** | 3.11+ | 3.12 | Managed via `uv` (`pyproject.toml`, `uv.lock`) |
| **Node.js** | 20.19+ | 22 LTS | Required only when building `frontend/roizor-studio/` |
| **Port** | Configurable (`$PORT`) | `8080` (cloud) / `8787` (local) | `demo/server.py` reads `HOST` and `PORT` from environment |

---

## 3. Environment Variables Reference

All runtime settings are read by `contract/model.py` (`make_model()`) and `demo/server.py` (never hard-coded inside `blocks/`). Copy `.env.example` to `.env` for local/VM runs, or pass them as secrets/environment variables in your cloud platform.

### Model Provider Variables

| Variable | Description |
|---|---|
| `MODEL_PROVIDER` | `azure`, `foundry`, `bedrock`, `anthropic`, `openai`, or empty (offline fallback) |
| `MODEL_ID` | Deployment or model ID (e.g. `gpt-6.2-sol`, `claude-sonnet-5-5`, `gpt-4o`, etc.) |
| `MODEL_BUDGET_USD` | Spending cap per pipeline run in USD (default: `2.00`) |
| `MODEL_PRICE_PER_MTOK` | Optional `"input,output"` USD cost per 1M tokens for exact cost reporting |
| `MODEL_TIMEOUT_S` | HTTP request timeout per model call in seconds (default: `60.0`) |

### Provider Credentials (set only the block matching `MODEL_PROVIDER`)

- **Azure AI / OpenAI (`MODEL_PROVIDER=azure`):**
  - `AZURE_OPENAI_ENDPOINT` (e.g. `https://<resource>.services.ai.azure.com/openai/v1/responses`)
  - `AZURE_OPENAI_API_KEY`
- **Claude on Microsoft Foundry (`MODEL_PROVIDER=foundry`):**
  - `ANTHROPIC_FOUNDRY_RESOURCE` (`<resource>` name)
  - `ANTHROPIC_FOUNDRY_API_KEY`
- **Claude on AWS Bedrock (`MODEL_PROVIDER=bedrock`):**
  - `AWS_REGION` (e.g. `us-east-1`)
  - IAM Role (`App Runner` / `ECS Task Role` / `EC2 Instance Profile`) **or** `AWS_ACCESS_KEY_ID` + `AWS_SECRET_ACCESS_KEY` (+ optional `AWS_SESSION_TOKEN`) / `AWS_SHARED_CREDENTIALS_FILE`
- **Direct OpenAI (`MODEL_PROVIDER=openai`):** `OPENAI_API_KEY`
- **Direct Anthropic (`MODEL_PROVIDER=anthropic`):** `ANTHROPIC_API_KEY`

### Server & Frontend Variables

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `127.0.0.1` | Set to `0.0.0.0` in Docker, Azure Container Apps, ECS, Cloud Run, and VMs |
| `PORT` | `8787` (`8080` in `Dockerfile`) | Listening HTTP port |
| `ROIZOR_STATIC_DIR` | Auto-detected `frontend/roizor-studio/dist` | Custom path to built Studio SPA assets |
| `CORS_ORIGIN` | `localhost:5173/4173` | Optional comma-separated extra allowed CORS origins if UI is hosted separately |

---

## 4. Pre-Deployment Local Verification

Run these steps once from the repository root to verify code, contracts, simulator, backend, and UI before deploying:

```bash
# 1. Install dependencies & run full test + contract suite (256+ tests)
make setup
make check
uv run pytest demo/test_server.py

# 2. Generate default seed 42 dataset & verify CLI pipeline
make data SEED=42 OUT=data/out
make demo DATA_DIR=data/out
make eval DATA_DIR=data/out

# 3. Build ROIzor Studio UI for production serving
cd frontend/roizor-studio
npm ci
npx tsc --noEmit --noUnusedLocals --noUnusedParameters
npm run build
cd ../..

# 4. Boot unified server locally & test
HOST=127.0.0.1 PORT=8080 uv run python -m demo.server
```

---

## 5. Cloud Deployment Instructions

### A. Docker / Any OCI Container Runtime

1. **Build the image:**
   ```bash
   docker build -t gradient-ps5-agent:latest .
   ```
2. **Run in offline mode (no API keys required):**
   ```bash
   docker run --rm -p 8080:8080 gradient-ps5-agent:latest
   ```
3. **Or run with live LLM credentials:**
   ```bash
   docker run --rm -p 8080:8080 --env-file .env gradient-ps5-agent:latest
   ```
4. **Verify:** Open `http://localhost:8080` or run `curl -fsS http://localhost:8080/api/health`.

---

### B. Microsoft Azure (Azure Container Apps + ACR)

1. **Authenticate & set variables:**
   ```bash
   az login
   RESOURCE_GROUP="subhasis-hack26"
   LOCATION="eastus"
   ACR_NAME="<uniqueacrname>"       # lowercase alphanumeric, 5-50 chars
   APP_NAME="gradient-ps5-agent"
   ```
2. **Create Azure Container Registry (skip if ACR already exists) & build image remotely in Azure:**
   ```bash
   az acr create --resource-group "$RESOURCE_GROUP" --name "$ACR_NAME" --sku Basic --admin-enabled true
   az acr build --registry "$ACR_NAME" --image "${APP_NAME}:v1" .
   ```
3. **Deploy to Azure Container Apps (offline / deterministic-fuzzy mode):**
   ```bash
   az containerapp up \
     --name "$APP_NAME" \
     --resource-group "$RESOURCE_GROUP" \
     --location "$LOCATION" \
     --registry-server "${ACR_NAME}.azurecr.io" \
     --image "${ACR_NAME}.azurecr.io/${APP_NAME}:v1" \
     --target-port 8080 \
     --ingress external \
     --cpu 1.0 \
     --memory 2.0Gi \
     --env-vars HOST=0.0.0.0 PORT=8080
   ```
4. **Optional — attach live Azure OpenAI / Foundry credentials:**
   ```bash
   az containerapp secret set \
     --name "$APP_NAME" \
     --resource-group "$RESOURCE_GROUP" \
     --secrets azure-api-key="<YOUR_API_KEY>"

   az containerapp update \
     --name "$APP_NAME" \
     --resource-group "$RESOURCE_GROUP" \
     --set-env-vars \
       MODEL_PROVIDER=azure \
       MODEL_ID="<YOUR_DEPLOYMENT_NAME>" \
       AZURE_OPENAI_ENDPOINT="https://<YOUR_RESOURCE>.services.ai.azure.com/openai/v1/responses" \
       AZURE_OPENAI_API_KEY=secretref:azure-api-key
   ```
5. **Retrieve public URL:**
   ```bash
   az containerapp show --name "$APP_NAME" --resource-group "$RESOURCE_GROUP" --query properties.configuration.ingress.fqdn -o tsv
   ```

---

### C. Amazon Web Services (ECR + App Runner or ECS Fargate + Bedrock)

1. **Create repository and push image to Amazon ECR:**
   ```bash
   AWS_REGION="us-east-1"
   ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
   REPO_URI="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/gradient-ps5-agent"

   aws ecr create-repository --repository-name gradient-ps5-agent --region "$AWS_REGION" || true
   aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
   docker build -t "${REPO_URI}:latest" .
   docker push "${REPO_URI}:latest"
   ```
2. **Deploy on AWS App Runner (or ECS Fargate):**
   - Port: `8080`
   - Instance sizing: `1 vCPU`, `2 GB RAM`
   - Health check path: `GET /api/health` (HTTP)
   - Environment variables:
     - `HOST=0.0.0.0`
     - `PORT=8080`
     - Optional live Bedrock LLM: `MODEL_PROVIDER=bedrock`, `AWS_REGION=us-east-1`, `MODEL_ID=global.anthropic.claude-sonnet-5-5` (attach an Instance/Task IAM Role with `bedrock:InvokeModel`).

---

### D. Google Cloud Platform (Google Cloud Run)

1. **Build and deploy from source:**
   ```bash
   PROJECT_ID="<YOUR_GCP_PROJECT_ID>"
   REGION="us-central1"

   gcloud builds submit --project "$PROJECT_ID" --tag "gcr.io/${PROJECT_ID}/gradient-ps5-agent:latest" .
   gcloud run deploy gradient-ps5-agent \
     --project "$PROJECT_ID" \
     --region "$REGION" \
     --image "gcr.io/${PROJECT_ID}/gradient-ps5-agent:latest" \
     --port 8080 \
     --cpu 1 \
     --memory 2Gi \
     --allow-unauthenticated \
     --set-env-vars "HOST=0.0.0.0"
   ```
2. **Optional — enable a live LLM:** Add `--set-env-vars "MODEL_PROVIDER=...,MODEL_ID=..."` and Secret Manager secrets for the corresponding API key.

---

### E. Any Linux Cloud VM (Ubuntu 22.04 / 24.04)

```bash
# 1. Install Python 3.12, uv, and Node.js 22
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

# 2. Clone repository & install Python dependencies
git clone <YOUR_TEAM_REPO_URL> gradient_logistics-2026
cd gradient_logistics-2026
make setup
make data SEED=42 OUT=data/out

# 3. Build ROIzor Studio UI
cd frontend/roizor-studio && npm ci && npm run build && cd ../..

# 4. Configure optional .env & launch (use tmux, screen, or systemd for persistence)
cp .env.example .env
HOST=0.0.0.0 PORT=8080 uv run --env-file .env python -m demo.server
```

*(Optional `systemd` service `/etc/systemd/system/gradient-ps5.service` can invoke `/home/<user>/.local/bin/uv run --env-file /path/to/.env python -m demo.server` with `Environment=HOST=0.0.0.0` and `Environment=PORT=8080`.)*

---

## 6. Post-Deployment Verification Smoke Tests

Run against your deployed URL (`BASE_URL="https://<your-app-url>"` or `http://localhost:8080`):

1. **API Health & Datasets:**
   ```bash
   curl -fsS "${BASE_URL}/api/health"
   # Expect: {"status": "ok", "statement": 5, "datasets": ["data/out", ...], "model_configured": ...}
   ```
2. **7-Block Pipeline Metadata:**
   ```bash
   curl -fsS "${BASE_URL}/api/usecase" | head -c 400
   ```
3. **Live Simulator End-to-End Check (`seed 303`):**
   ```bash
   curl -fsS -X POST "${BASE_URL}/api/simulate" \
     -H "Content-Type: application/json" \
     -d '{"seed": 303, "run_after": true, "dry_run": true}'
   # Expect JSON with run.status == "ok" and run.score.passed == true (total_recovery_rate >= 0.85, double_billed_events == 0)
   ```
4. **Browser Walkthrough (`${BASE_URL}`):**
   - Sign in with any email → select **Process Automation** & business area **3PL Contract Billing** → **Continue to the Studio**.
   - Click **Templates → 3PL unbilled extra-work billing (Statement 5)** → **Validate** → **Test run**.
   - In the **Payload** tab, test **Simulate seed** (e.g. `303`) → open **Report** to verify live KPIs, client/clause breakdown, **Waiting for approval** queue, and **Statement 5 Pass Test** (`PASS`).

---

## 7. Troubleshooting

- **`404` or Connection Refused in Browser:** Ensure `HOST=0.0.0.0` is set in containers/VMs (default `127.0.0.1` binds loopback only) and `$PORT` matches the exposed container/ingress port (`8080`).
- **API calls fall back to `"Offline rules"`:** Verify both `MODEL_PROVIDER` and its matching credentials (`MODEL_ID`, endpoint, API key) are injected into the runtime environment. On timeout, budget exhaustion, or provider errors, the pipeline intentionally falls back to deterministic rules so runs never crash.
- **Port `8787` already in use locally:** Override with `PORT=8080` (`uv run python -m demo.server --port 8080`).
