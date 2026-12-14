/*
 * Test runs: walk the flow's steps in run order.
 * For Statement 5 (3PL Logistics Billing) flows, attempts to execute the real 7-block Python pipeline
 * via /api/run (demo/server.py); if the API server is unavailable, falls back cleanly to browser simulation.
 */
import { useEffect, useRef, useState } from "react";
import {
  fetchBackendHealth,
  fetchLatestLiveRun,
  getBackendRuns,
  getSimulatorConfig,
  runStatement5Pipeline,
  simulateStatement5Seed,
  type BackendStepResult,
  type Statement5RunParams,
} from "@/lib/backendApi";
import { defOf, needsOf, runOrder, type FlowNode, type Graph, type StepKind } from "@/lib/flow";

export type StepRunStatus = "queued" | "running" | "done" | "skipped";

export type StepRun = {
  id: string;
  title: string;
  kind: StepKind;
  status: StepRunStatus;
  /** When it started, in ms from the start of the run */
  at?: number;
  /** How long it took, in ms */
  ms?: number;
  /** Why it was skipped */
  reason?: string;
};

export type TestRun = {
  n: number;
  startedAt: number;
  status: "running" | "passed" | "skipped";
  steps: StepRun[];
  /** Total time, once done */
  ms?: number;
  live?: boolean;
};

export const STATEMENT5_BLOCKS = new Set([
  "load_logistics_kpi",
  "build_knowledge_graph",
  "parse_contract_rules",
  "find_structured_events",
  "classify_supervisor_notes",
  "decide_and_price",
  "route_and_report",
]);

export function isStatement5Graph(graph: Graph): boolean {
  return graph.nodes.some((n) => STATEMENT5_BLOCKS.has(n.type));
}

export function buildStatement5Payload(graph: Graph): Statement5RunParams {
  const byType = new Map(graph.nodes.map((n) => [n.type, n]));
  const load = byType.get("load_logistics_kpi");
  const structured = byType.get("find_structured_events");
  const notes = byType.get("classify_supervisor_notes");
  const priced = byType.get("decide_and_price");
  const route = byType.get("route_and_report");

  const simCfg = getSimulatorConfig();
  const payload: Statement5RunParams = {
    data_dir: simCfg.dataDir || "data/out",
    dry_run: simCfg.dryRun,
    note_method: typeof notes?.config.note_method === "string" ? notes.config.note_method : "model",
    currency: typeof route?.config.currency === "string" ? route.config.currency : "INR",
  };
  if (typeof structured?.config.default_free_dock_hours === "number") {
    payload.default_free_dock_hours = structured.config.default_free_dock_hours;
  }
  if (typeof structured?.config.default_free_storage_days === "number") {
    payload.default_free_storage_days = structured.config.default_free_storage_days;
  }
  if (typeof priced?.config.max_agent_cases === "number") {
    payload.max_agent_cases = priced.config.max_agent_cases;
  }
  if (typeof priced?.config.max_steps_per_case === "number") {
    payload.max_steps_per_case = priced.config.max_steps_per_case;
  }
  if (typeof load?.config.default_auto_add_limit_inr === "number" && load.config.default_auto_add_limit_inr > 0) {
    payload.limit_override_inr = load.config.default_auto_add_limit_inr;
  }
  return payload;
}

/** A stable number from a step's id, so a step takes about the same time on every run */
const hash = (s: string) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);

function durationOf(n: FlowNode): number {
  const k = defOf(n).kind;
  const wobble = (hash(n.id) % 100) / 100;
  if (k === "trigger") return 11;
  if (k === "ai") return Math.round(1300 + wobble * 300);
  if (k === "check") return Math.round(180 + wobble * 160);
  if (k === "approval") return Math.round(520 + wobble * 200);
  return Math.round(90 + wobble * 330);
}

function skipReason(n: FlowNode, g: Graph): string | null {
  if (n.off) return "Switched off";
  if (defOf(n).kind === "exception") return "Only runs on failure";
  // A test run starts from the sample payload, so the trigger fires even before its schedule is set
  if (defOf(n).kind === "trigger") return null;
  const needs = needsOf(n, g);
  return needs.length ? needs[0].replace(/^Set: /, "Needs ").replace(/^Connect it to the flow$/, "Not connected") : null;
}

function mapBackendSteps(order: FlowNode[], g: Graph, backendSteps: BackendStepResult[]): { mapped: StepRun[]; clock: number; skipped: number } {
  const byBlock = new Map(backendSteps.filter((bs) => bs.block).map((bs) => [bs.block!, bs]));
  let clock = 0;
  let skipped = 0;
  const mapped: StepRun[] = order.map((s) => {
    const reason = skipReason(s, g);
    if (reason) {
      if (defOf(s).kind !== "exception") skipped++;
      return { id: s.id, title: s.title, kind: defOf(s).kind, status: "skipped", at: clock, ms: 0, reason };
    }
    const real = byBlock.get(s.type);
    const rawMs = real ? (typeof real.ms === "number" ? real.ms : Math.round((real.seconds ?? 0) * 1000)) : durationOf(s);
    const ms = Math.max(1, rawMs);
    const at = clock;
    clock += ms;
    return { id: s.id, title: s.title, kind: defOf(s).kind, status: "done", at, ms };
  });
  return { mapped, clock, skipped };
}

export const fmtMs = (ms: number) => (ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(2)}s`);

export function useTestRuns(graph: Graph) {
  const [runs, setRuns] = useState<TestRun[]>([]);
  const timer = useRef<number | undefined>(undefined);
  const activeRun = useRef<number>(0);
  const hydrated = useRef(false);
  /** The flow the last run ran on: once it changes, the canvas stops showing that run's results */
  const [ranOn, setRanOn] = useState<Graph | null>(null);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  useEffect(() => {
    if (hydrated.current || !isStatement5Graph(graph)) return;
    hydrated.current = true;
    void fetchBackendHealth();
    void fetchLatestLiveRun().then(() => {
      const persisted = getBackendRuns();
      if (!persisted.length) return;
      setRuns((existing) => {
        if (existing.length > 0) return existing;
        const order = runOrder(graph);
        return persisted.map((br, idx) => {
          const { mapped, clock, skipped } = mapBackendSteps(order, graph, br.steps ?? []);
          const parsedTime = br.started_at ? Date.parse(br.started_at) : NaN;
          return {
            n: persisted.length - idx,
            startedAt: Number.isFinite(parsedTime) ? parsedTime : Date.now() - idx * 60_000,
            status: skipped ? "skipped" : "passed",
            steps: mapped,
            ms: clock,
            live: true,
          };
        });
      });
    });
  }, [graph]);

  const running = runs[0]?.status === "running";

  const update = (n: number, f: (r: TestRun) => TestRun) => setRuns((rs) => rs.map((r) => (r.n === n ? f(r) : r)));

  const start = () => {
    if (running) return;
    const g = graph;
    const order = runOrder(g);
    const n = (runs[0]?.n ?? 0) + 1;
    activeRun.current = n;
    const startedAt = Date.now();
    setRanOn(g);
    setRuns((rs) => [
      { n, startedAt, status: "running", steps: order.map((s) => ({ id: s.id, title: s.title, kind: defOf(s).kind, status: "queued" })) },
      ...rs,
    ]);

    if (isStatement5Graph(g)) {
      const payload = buildStatement5Payload(g);
      update(n, (r) => ({ ...r, steps: r.steps.map((x) => ({ ...x, status: "running", at: 0 })) }));
      void runStatement5Pipeline(payload).then((liveRes) => {
        if (activeRun.current !== n) return;
        if (liveRes && liveRes.status === "ok") {
          const { mapped, clock, skipped } = mapBackendSteps(order, g, liveRes.steps);
          update(n, (r) => ({ ...r, status: skipped ? "skipped" : "passed", steps: mapped, ms: clock, live: true }));
          return;
        }
        // Fallback to local simulated step walk if demo API server isn't running
        simulateSteps(n, order, g);
      });
      return;
    }

    simulateSteps(n, order, g);
  };

  const simulateSeed = (seed: number) => {
    if (running || !isStatement5Graph(graph)) return;
    const g = graph;
    const order = runOrder(g);
    const n = (runs[0]?.n ?? 0) + 1;
    activeRun.current = n;
    const startedAt = Date.now();
    setRanOn(g);
    setRuns((rs) => [
      {
        n,
        startedAt,
        status: "running",
        steps: order.map((s) => ({ id: s.id, title: s.title, kind: defOf(s).kind, status: "running", at: 0 })),
      },
      ...rs,
    ]);
    const payload = buildStatement5Payload(g);
    void simulateStatement5Seed(seed, payload).then((simRes) => {
      if (activeRun.current !== n) return;
      if (simRes?.run && simRes.run.status === "ok") {
        const { mapped, clock, skipped } = mapBackendSteps(order, g, simRes.run.steps);
        update(n, (r) => ({ ...r, status: skipped ? "skipped" : "passed", steps: mapped, ms: clock, live: true }));
        return;
      }
      simulateSteps(n, order, g);
    });
  };

  const simulateSteps = (n: number, order: FlowNode[], g: Graph) => {
    let clock = 0;
    let skipped = 0;
    const step = (i: number) => {
      if (activeRun.current !== n) return;
      if (i >= order.length) {
        update(n, (r) => ({ ...r, status: skipped ? "skipped" : "passed", ms: clock }));
        return;
      }
      const s = order[i];
      const reason = skipReason(s, g);
      if (reason) {
        if (defOf(s).kind !== "exception") skipped++;
        update(n, (r) => ({ ...r, steps: r.steps.map((x, j) => (j === i ? { ...x, status: "skipped", at: clock, ms: 0, reason } : x)) }));
        timer.current = window.setTimeout(() => step(i + 1), 120);
        return;
      }
      const ms = durationOf(s);
      const at = clock;
      update(n, (r) => ({ ...r, steps: r.steps.map((x, j) => (j === i ? { ...x, status: "running", at } : x)) }));
      timer.current = window.setTimeout(() => {
        clock += ms;
        update(n, (r) => ({ ...r, steps: r.steps.map((x, j) => (j === i ? { ...x, status: "done", ms } : x)) }));
        step(i + 1);
      }, Math.min(1200, Math.max(140, ms)));
    };
    step(0);
  };

  const latest = runs[0];
  const current = latest && (latest.status === "running" || ranOn === graph) ? latest : null;
  /** Each step's state in the run the canvas shows */
  const stepState: Record<string, { status: StepRunStatus; ms?: number }> = {};
  for (const s of current?.steps ?? []) if (s.status !== "queued") stepState[s.id] = { status: s.status, ms: s.ms };

  return { runs, running, start, simulateSeed, current, stepState, tested: !!current && current.status !== "running" };
}
