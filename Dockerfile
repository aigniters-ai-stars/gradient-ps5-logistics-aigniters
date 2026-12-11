# Multi-stage container build for Statement 5 (ROIzor Studio + 7-Block Pipeline + Simulator)
FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend/roizor-studio
COPY frontend/roizor-studio/package*.json ./
RUN npm ci
COPY frontend/roizor-studio/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --all-extras

COPY contract/ ./contract/
COPY blocks/ ./blocks/
COPY data/ ./data/
COPY demo/ ./demo/
COPY research/eval.py ./research/eval.py
COPY research/scorecard.md ./research/scorecard.md
COPY research/experiments.json ./research/experiments.json
COPY usecase/ ./usecase/
COPY --from=frontend-builder /app/frontend/roizor-studio/dist ./frontend/roizor-studio/dist

# Pre-seed default dataset so the deployed demo API has data/out ready on startup
RUN uv run --no-sync python data/generate.py --seed 42 --out data/out

ENV HOST=0.0.0.0
ENV PORT=8080
EXPOSE 8080

CMD ["uv", "run", "--no-sync", "python", "-m", "demo.server"]
