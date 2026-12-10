/*
 * The flow's logic: canvas geometry, readiness, run order, a step's output, and how each kind of step is labelled.
 * The data itself is in src/data/studio-mock.ts.
 */
import {
  blockTypes,
  connections,
  outputExamples,
  stages,
  steps,
  type BlockType,
  type ConfigValue,
  type FlowEdge,
  type FlowNode,
  type Graph,
  type StepKind,
} from "@/data/studio-mock";

export type { BlockType, ConfigValue, FieldDef, FlowEdge, FlowNode, Graph, PaletteGroup, StepKind } from "@/data/studio-mock";

/* ---------- Canvas geometry ---------- */

/** A card's width; the columns stay 376px apart (saved flows keep their stages), so 56px of gutter is left between cards */
export const NODE_W = 320;
export const COL_W = 376;
export const GRID = 20;
/** Where the card starts in its node: at the top, now that its kind and status sit inside it */
export const CARD_TOP = 0;
/** Where a connector meets a card's side: on the centre line of its icon, title and kind (the card's 4px tray, 16px of
 *  padding, 8px of room under the status in the corner, then half the 40px header: the title's line over the kind's) */
export const ANCHOR_Y = CARD_TOP + 48;

/** The stage names, for headers and labels */
export const stageNames = stages;

/** Column 0 holds the trigger; stages start at column 1 */
export function stageIndexOf(node: FlowNode): number | null {
  const col = Math.round(node.x / COL_W);
  if (col < 1) return null;
  return Math.min(col, stageNames.length) - 1;
}

export const snap = (v: number) => Math.round(v / GRID) * GRID;

/* ---------- Nodes ---------- */

let seq = 0;
export const newId = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${(seq++).toString(36)}`;

export function defOf(node: FlowNode): BlockType {
  return blockTypes[node.type] ?? blockTypes.provenance;
}

export function createNode(type: string, x: number, y: number, config: FlowNode["config"] = {}): FlowNode {
  const def = blockTypes[type];
  return { id: newId(type), type, title: def.title, description: def.description, x: snap(x), y: snap(y), config };
}

const isEmpty = (v: ConfigValue | undefined) => v == null || v === "" || (Array.isArray(v) && v.length === 0);

/** What still has to be done before this step can run */
export function needsOf(node: FlowNode, graph: Graph): string[] {
  const def = defOf(node);
  const needs = def.fields.filter((f) => "required" in f && f.required && isEmpty(node.config[f.key])).map((f) => `Set: ${f.label}`);
  if (def.kind !== "trigger" && !graph.edges.some((e) => e.to === node.id)) needs.push("Connect it to the flow");
  return needs;
}

/** Steps in dependency + visual topological order so multi-branch DAGs run parents before joins. */
export function runOrder(graph: Graph): FlowNode[] {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const inDegree = new Map<string, number>();
  const outgoing = new Map<string, FlowEdge[]>();
  for (const n of graph.nodes) {
    inDegree.set(n.id, 0);
    outgoing.set(n.id, []);
  }
  for (const e of graph.edges) {
    if (!byId.has(e.from) || !byId.has(e.to)) continue;
    inDegree.set(e.to, (inDegree.get(e.to) ?? 0) + 1);
    outgoing.get(e.from)!.push(e);
  }
  const cmp = (a: FlowNode, b: FlowNode) =>
    (defOf(a).kind === "trigger" ? -1 : defOf(b).kind === "trigger" ? 1 : 0) || a.x - b.x || a.y - b.y;
  const ready = graph.nodes.filter((n) => (inDegree.get(n.id) ?? 0) === 0).sort(cmp);
  const out: FlowNode[] = [];
  const seen = new Set<string>();
  while (ready.length > 0) {
    const cur = ready.shift()!;
    if (seen.has(cur.id)) continue;
    seen.add(cur.id);
    out.push(cur);
    const edges = [...(outgoing.get(cur.id) ?? [])].sort((a, b) =>
      a.port === b.port ? 0 : a.port === "out" ? -1 : 1,
    );
    for (const e of edges) {
      const nextDeg = (inDegree.get(e.to) ?? 1) - 1;
      inDegree.set(e.to, nextDeg);
      if (nextDeg === 0 && !seen.has(e.to)) {
        const tgt = byId.get(e.to);
        if (tgt) {
          ready.push(tgt);
          ready.sort(cmp);
        }
      }
    }
  }
  for (const n of [...graph.nodes].sort(cmp)) {
    if (!seen.has(n.id)) out.push(n);
  }
  return out;
}

/** One mono line for a card's footer: its settings as they are set, e.g. "Plan · sales_daily" */
export function summaryOf(node: FlowNode): string {
  const parts = defOf(node)
    .fields.map((f) => node.config[f.key])
    .filter((v) => !isEmpty(v))
    .map((v) => (Array.isArray(v) ? v.join(", ") : String(v)));
  return parts.join(" · ");
}

/** Which required settings are still empty (as opposed to a missing connection) */
export const unsetOf = (node: FlowNode) =>
  defOf(node).fields.filter((f) => "required" in f && f.required && isEmpty(node.config[f.key]));

/** What a step hands to the next one: its schema (types) and an example run */
export function outputOf(node: FlowNode): { schema: string; example: string } {
  const key = node.type.replace(/-/g, "_");
  const fields = outputExamples[node.type] ?? {};
  const schema = { [key]: { type: "string", executed_at: "datetime", node_id: "string", ...Object.fromEntries(Object.entries(fields).map(([k, [t]]) => [k, t])) } };
  const example = {
    [key]: { type: node.type, executed_at: "2026-12-07T07:00:12.084Z", node_id: node.id, ...Object.fromEntries(Object.entries(fields).map(([k, [, v]]) => [k, v])) },
  };
  return { schema: JSON.stringify(schema, null, 2), example: JSON.stringify(example, null, 2) };
}

/** Steps are what runs – the trigger and the exception path are not counted */
/**
 * How the app counts steps, everywhere (the canvas chip, the stage counts, the properties panel, templates): a step
 * is a card in one of the stages. The trigger starts the flow and the failure path only runs when something fails,
 * so they're named, not counted.
 */
export const isStep = (n: FlowNode) => !["trigger", "exception"].includes(defOf(n).kind);

/** "2 steps need input", "The trigger and 2 steps need input": the cards that are waiting, by the rule above */
export function needInputText(waiting: FlowNode[]): string {
  const n = waiting.filter(isStep).length;
  const parts = [
    waiting.some((x) => defOf(x).kind === "trigger") ? "the trigger" : null,
    n ? `${n} ${n === 1 ? "step" : "steps"}` : null,
    waiting.some((x) => defOf(x).kind === "exception") ? "the failure path" : null,
  ].filter((x): x is string => !!x);
  if (!parts.length) return "All steps ready";
  const text = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return `${text[0].toUpperCase()}${text.slice(1)} ${parts.length > 1 || n > 1 ? "need" : "needs"} input`;
}

/** The use case as it opens: the mock steps placed in their columns, and their connections */
export const initialGraph: Graph = {
  nodes: steps.map((s) => ({
    id: s.id,
    type: s.type,
    title: blockTypes[s.type].title,
    description: s.description ?? blockTypes[s.type].description,
    x: s.column * COL_W,
    y: s.y,
    config: s.config ?? {},
  })),
  edges: connections,
};

/* ---------- How each kind of step is labelled ---------- */

export const kindLabel: Record<StepKind, string> = {
  trigger: "Trigger",
  automated: "Automated",
  ai: "AI step",
  check: "Check",
  approval: "Approval",
  exception: "Exception",
};

/** Each kind has its own affectUI Badge tone: soft pastel tiles and labels, so a step's kind reads at a glance */
export const kindTone: Record<StepKind, "neutral" | "info" | "success" | "warning" | "danger" | "purple"> = {
  trigger: "warning",
  automated: "info",
  ai: "purple",
  check: "success",
  approval: "neutral",
  exception: "danger",
};

export const DRAG_MIME = "application/x-roizor-block";
