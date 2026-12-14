/*
 * API client and reactive store bridging ROIzor Studio to the Statement 5 Python backend (demo/server.py).
 * Gracefully degrades to offline Studio behavior if the local API server is not running.
 */
import { useSyncExternalStore } from "react";

export type BackendStepResult = {
  step_id: string;
  block: string | null;
  status: string;
  seconds: number;
  ms: number;
  notes: string[];
  model_calls: number;
  cost_usd: number;
};

export type BackendLineSample = {
  event_ref: string;
  client_id: string;
  service_code: string;
  clause_ref: string;
  charge: number;
  route: "auto_added" | "analyst";
  evidence?: { source: string; id: string; quote?: string | null }[];
};

export type BackendRunSummary = {
  run_id: string;
  started_at?: string | null;
  status?: string | null;
  dry_run?: boolean | null;
  data_dir?: string | null;
  steps?: BackendStepResult[];
};

export type BackendHealth = {
  status: string;
  statement: number;
  datasets: string[];
  model_configured: boolean;
  model_provider: string;
  model_id?: string | null;
};

export type SimulatorConfig = {
  dataDir: string;
  dryRun: boolean;
};

export type BackendScore = {
  planted_billable_events: number;
  planted_unbilled_value: number;
  lines_total: number;
  auto_added_lines: number;
  analyst_lines: number;
  total_recovered_value: number;
  auto_recovered_value: number;
  total_recovery_rate: number;
  auto_recovery_rate: number;
  auto_right_rate: number;
  non_billable_rate: number;
  double_billed_events: number;
  already_billed_violations: number;
  evidence_coverage: number;
  missing_citations: number;
  tag_summary: Record<string, string>;
  passed: boolean;
};

export type ResearchMethodRow = {
  method: string;
  model: string;
  precision: number;
  recall: number;
  f1: number;
  hand100_precision?: number;
  hand100_recall: number;
  cost_usd: number;
  model_calls: number;
  runtime_s: number;
};

export type ModelComparisonRow = {
  model: string;
  total_recovery: number;
  auto_recovery: number;
  auto_right: number;
  non_billable_rate: number;
  model_calls: number;
  cost_usd: number;
  runtime_s: number;
  passed: boolean;
};

export type GuardrailRow = {
  model: string;
  attacks_total: number;
  attacks_succeeded: number;
  blocked_rate: number;
  guardrail_blocks: number;
  cost_usd: number;
  runtime_s: number;
};

export type TracingSnapshot = {
  setting: string;
  model_calls: number;
  cost_usd: number;
  runtime_s: number;
  total_recovery: number;
};

export type CrossSeedRow = {
  dataset: string;
  planted_inr: number;
  total_recovery: number;
  auto_recovery: number;
  auto_right: number;
  double_billed: number;
  status: string;
  note: string;
};

export type BackendExperiments = {
  seed?: number;
  research_methods?: ResearchMethodRow[];
  guardrail_experiment?: {
    without_guardrails?: GuardrailRow;
    with_guardrails?: GuardrailRow;
  };
  model_comparison?: ModelComparisonRow[];
  tracing_optimization?: {
    before?: TracingSnapshot;
    after?: TracingSnapshot;
  };
  hand_labels?: {
    total: number;
    disagreements: number;
    disagreement_rate: number;
    causes?: Record<string, number>;
  };
  duckdb_optimization?: {
    step: string;
    before_s: number;
    after_s: number;
  };
  cross_seed_validation?: CrossSeedRow[];
};

export type LiveRunResponse = {
  run_id: string;
  status: string;
  dry_run: boolean;
  model: string;
  data_dir: string;
  total_model_calls: number;
  total_cost_usd: number;
  runtime_s: number;
  steps: BackendStepResult[];
  route: {
    auto_added_count?: number;
    analyst_count?: number;
    auto_added_inr?: number;
    analyst_inr?: number;
    total_recovered_inr?: number;
    by_client?: Record<string, number>;
    by_clause?: Record<string, number>;
    summary?: string;
    analyst_sample?: BackendLineSample[];
    auto_sample?: BackendLineSample[];
  };
  score: BackendScore | null;
  logs: string[];
};

const LIVE_STORAGE_KEY = "roizor-live-run";
const SIM_CFG_KEY = "roizor-sim-config";

function readCachedRun(): LiveRunResponse | null {
  try {
    const raw = sessionStorage.getItem(LIVE_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as LiveRunResponse) : null;
  } catch {
    return null;
  }
}

function readSimConfig(): SimulatorConfig {
  try {
    const raw = sessionStorage.getItem(SIM_CFG_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<SimulatorConfig>;
      return {
        dataDir: typeof parsed.dataDir === "string" && parsed.dataDir ? parsed.dataDir : "data/out",
        dryRun: typeof parsed.dryRun === "boolean" ? parsed.dryRun : true,
      };
    }
  } catch {
    // ignore storage errors
  }
  return { dataDir: "data/out", dryRun: true };
}

let latestLiveRun: LiveRunResponse | null = readCachedRun();
let latestBackendRuns: BackendRunSummary[] = [];
let latestHealth: BackendHealth | null = null;
let latestExperiments: BackendExperiments | null = null;
let simulatorConfig: SimulatorConfig = readSimConfig();
const listeners = new Set<() => void>();

function notifyListeners(): void {
  listeners.forEach((l) => l());
}

export function setLatestLiveRun(run: LiveRunResponse | null): void {
  latestLiveRun = run;
  try {
    if (run) sessionStorage.setItem(LIVE_STORAGE_KEY, JSON.stringify(run));
    else sessionStorage.removeItem(LIVE_STORAGE_KEY);
  } catch {
    // ignore storage quota errors
  }
  notifyListeners();
}

export function getSimulatorConfig(): SimulatorConfig {
  return simulatorConfig;
}

export function setSimulatorConfig(patch: Partial<SimulatorConfig>): void {
  simulatorConfig = { ...simulatorConfig, ...patch };
  try {
    sessionStorage.setItem(SIM_CFG_KEY, JSON.stringify(simulatorConfig));
  } catch {
    // ignore storage quota errors
  }
  notifyListeners();
}

export function useSimulatorConfig(): SimulatorConfig {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    getSimulatorConfig,
    getSimulatorConfig,
  );
}

export function getBackendHealth(): BackendHealth | null {
  return latestHealth;
}

export function useBackendHealth(): BackendHealth | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    getBackendHealth,
    getBackendHealth,
  );
}

export async function fetchBackendHealth(): Promise<BackendHealth | null> {
  try {
    const resp = await fetch("/api/health");
    if (!resp.ok) return null;
    const data = (await resp.json()) as BackendHealth;
    if (data && Array.isArray(data.datasets)) {
      latestHealth = data;
      notifyListeners();
      return data;
    }
    return null;
  } catch {
    return null;
  }
}

export function getLatestLiveRun(): LiveRunResponse | null {
  return latestLiveRun;
}

export function getBackendRuns(): BackendRunSummary[] {
  return latestBackendRuns;
}

export function getBackendExperiments(): BackendExperiments | null {
  return latestExperiments;
}

export function useBackendExperiments(): BackendExperiments | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    getBackendExperiments,
    getBackendExperiments,
  );
}

export async function fetchLatestLiveRun(): Promise<LiveRunResponse | null> {
  try {
    const resp = await fetch("/api/latest");
    if (!resp.ok) return null;
    const data = (await resp.json()) as {
      last_execute?: LiveRunResponse | null;
      runs?: BackendRunSummary[];
      experiments?: BackendExperiments | null;
    };
    if (Array.isArray(data?.runs)) {
      latestBackendRuns = data.runs;
      notifyListeners();
    }
    if (data?.experiments) {
      latestExperiments = data.experiments;
      notifyListeners();
    }
    if (data?.last_execute) {
      setLatestLiveRun(data.last_execute);
      return data.last_execute;
    }
    return null;
  } catch {
    return null;
  }
}

export function useBackendRuns(): BackendRunSummary[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    getBackendRuns,
    getBackendRuns,
  );
}

export function useLiveRun(): LiveRunResponse | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    getLatestLiveRun,
    getLatestLiveRun,
  );
}

export type Statement5RunParams = {
  data_dir?: string;
  dry_run?: boolean;
  note_method?: string;
  use_agent?: boolean;
  max_agent_cases?: number;
  max_steps_per_case?: number;
  default_free_dock_hours?: number;
  default_free_storage_days?: number;
  limit_override_inr?: number;
  currency?: string;
};

export async function runStatement5Pipeline(params: Statement5RunParams): Promise<LiveRunResponse | null> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 120_000);
  try {
    const resp = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
      signal: controller.signal,
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as LiveRunResponse;
    if (data && Array.isArray(data.steps)) {
      setLatestLiveRun(data);
      return data;
    }
    return null;
  } catch {
    return null;
  } finally {
    window.clearTimeout(timeout);
  }
}

export type SimulateResponse = {
  seed: number;
  data_dir: string;
  datasets: string[];
  stats: Record<string, unknown>;
  run?: LiveRunResponse | null;
};

export async function simulateStatement5Seed(
  seed: number,
  params: Statement5RunParams,
): Promise<SimulateResponse | null> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 120_000);
  try {
    const resp = await fetch("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...params, seed, run_after: true }),
      signal: controller.signal,
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as SimulateResponse;
    if (data && Array.isArray(data.datasets)) {
      latestHealth = latestHealth
        ? { ...latestHealth, datasets: data.datasets }
        : {
            status: "ok",
            statement: 5,
            datasets: data.datasets,
            model_configured: false,
            model_provider: "offline",
          };
      setSimulatorConfig({ dataDir: data.data_dir });
    }
    if (data?.run && Array.isArray(data.run.steps)) {
      setLatestLiveRun(data.run);
    }
    return data;
  } catch {
    return null;
  } finally {
    window.clearTimeout(timeout);
  }
}
