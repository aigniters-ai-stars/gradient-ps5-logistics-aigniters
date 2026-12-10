/*
 * What a use case produces, worked out from its spec and its flow: the report every run sends (KPIs with their
 * change, a trend, breakdowns, the checked narrative), what a decision or a change needs approved, and the runs
 * a live use case has made. There's no data behind this prototype, so the figures are sample figures – stable for
 * the same KPI and period, so the screen doesn't jump about – and the screen says so.
 */
import { allSubjectAreas, areaOf, kindOf } from "@/data/taxonomy";
import type { BackendRunSummary, LiveRunResponse } from "@/lib/backendApi";
import { defOf, runOrder, type FlowNode, type Graph } from "@/lib/flow";
import { kpisOf, type FlowKpi } from "@/lib/intake";
import type { Spec } from "@/lib/spec";

export type Period = "week" | "month" | "quarter";
export const periodLabel: Record<Period, string> = { week: "This week", month: "This month", quarter: "This quarter" };
const periodPoints: Record<Period, number> = { week: 12, month: 12, quarter: 8 };
const pointLabel = (p: Period, i: number, n: number) =>
  p === "week" ? `W${49 - (n - 1 - i)}` : p === "month" ? ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][i % 12] : `Q${(i % 4) + 1} ’${24 + Math.floor(i / 4)}`;

const hash = (s: string) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 11);
/** A stable number in [0, 1), well mixed so near-identical keys still land far apart */
const rand = (s: string) => {
  let h = hash(s);
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
};

/** How a KPI is shown, from its name */
export type Unit = "pct" | "money" | "ratio" | "days" | "weeks" | "count";
export function unitOf(name: string): Unit {
  const n = name.toLowerCase();
  if (/%|rate|ctr|share|sell-through|margin vs|vs plan|vs forecast|vs budget|uplift|depth|engagement|accuracy|coverage|recovery/.test(n)) return "pct";
  if (/roas|multiplier/.test(n)) return "ratio";
  if (/sales|cac|clv|cost|spend|revenue|inr/.test(n)) return "money";
  if (/days/.test(n)) return "days";
  if (/weeks/.test(n)) return "weeks";
  return "count";
}
/** KPIs where going down is the good news: a cost, a spend (spend vs budget going up is going over), a loss */
export const lowerIsBetter = (name: string) => /cac|bounce|unsubscribe|refund|churn|cost|spend|days in transit|weeks of cover|discount depth|fatigue|non-billable|double-billed/i.test(name);

function baseOf(name: string, unit: Unit) {
  const r = rand(name);
  switch (unit) {
    case "pct":
      return /vs |uplift/i.test(name) ? (r - 0.5) * 6 : 8 + r * 50;
    case "ratio":
      return 1.4 + r * 3;
    case "money":
      return /cac/i.test(name) ? 18 + r * 40 : /clv/i.test(name) ? 120 + r * 200 : /cost/i.test(name) ? 2e3 + r * 6e3 : 0.8e6 + r * 4e6;
    case "days":
      return 2 + r * 5;
    case "weeks":
      return 4 + r * 8;
    default:
      return 200 + r * 9000;
  }
}

export function fmtValue(v: number, unit: Unit, name = "", moneySym = "£") {
  switch (unit) {
    case "pct":
      return /vs |uplift/i.test(name) ? `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)} pts` : `${v.toFixed(1)}%`;
    case "ratio":
      return `${v.toFixed(2)}×`;
    case "money":
      return v >= 1e6 ? `${moneySym}${(v / 1e6).toFixed(2)}M` : v >= 1e4 ? `${moneySym}${(v / 1e3).toFixed(1)}K` : `${moneySym}${new Intl.NumberFormat("en").format(Math.round(v))}`;
    case "days":
      return `${v.toFixed(1)} days`;
    case "weeks":
      return `${v.toFixed(1)} wks`;
    default:
      return new Intl.NumberFormat("en").format(Math.round(v));
  }
}

export type KpiFigure = FlowKpi & {
  unit: Unit;
  value: string;
  /** The change against the comparison, in words: "+1.2 pts" or "−3.4%" */
  delta: string;
  /** Going down is the good news (CAC, spend vs budget): what decides the colour of a change */
  lowerIsBetter: boolean;
  good: boolean;
  direction: "up" | "down";
  series: number[];
  compare: number[];
  labels: string[];
};

function figureOf(k: FlowKpi, period: Period, moneySym = "£"): KpiFigure {
  const unit = unitOf(k.name);
  const n = periodPoints[period];
  const base = baseOf(k.name, unit);
  const swing = unit === "pct" && /vs |uplift/i.test(k.name) ? 1.2 : Math.abs(base) * 0.08 + 0.4;
  const series = Array.from({ length: n }, (_, i) => base + Math.sin(i / 1.7 + rand(k.name + period) * 6) * swing * 0.6 + (rand(`${k.name}${period}${i}`) - 0.5) * swing);
  const compare = series.map((v, i) => v - swing * 0.4 + (rand(`${k.name}c${i}`) - 0.5) * swing * 0.8);
  const now = series[n - 1];
  // Never a flat 0.0 change: a sample should show which way it went
  const before = Math.abs(series[n - 1] - compare[n - 1]) < swing * 0.08 ? compare[n - 1] - swing * 0.25 : compare[n - 1];
  const up = now >= before;
  const pctUnit = unit === "pct";
  const diff = pctUnit ? now - before : ((now - before) / Math.max(0.0001, Math.abs(before))) * 100;
  const delta = `${up ? "+" : "−"}${Math.abs(diff).toFixed(1)}${pctUnit ? " pts" : "%"}`;
  return {
    ...k,
    unit,
    value: fmtValue(now, unit, k.name, moneySym),
    delta,
    direction: up ? "up" : "down",
    lowerIsBetter: lowerIsBetter(k.name),
    good: lowerIsBetter(k.name) ? !up : up,
    series,
    compare,
    labels: series.map((_, i) => pointLabel(period, i, n)),
  };
}

/** The values a breakdown splits by, for a believable bar list */
const members: Record<string, string[]> = {
  category: ["Outerwear", "Footwear", "Knitwear", "Denim", "Accessories"],
  channel: ["Online", "Stores", "Marketplace", "Wholesale"],
  store: ["Leeds", "Manchester", "Bristol", "Glasgow", "Cardiff"],
  region: ["North", "Midlands", "South", "Scotland", "Wales"],
  product: ["Wool coat", "Leather boot", "Merino jumper", "Slim jean", "Canvas tote"],
  week: ["W45", "W46", "W47", "W48", "W49"],
  campaign: ["Winter launch", "Black Friday", "Loyalty boost", "Brand search", "Retargeting"],
  site: ["UK site", "IE site", "EU site"],
  device: ["Mobile", "Desktop", "Tablet"],
  client: ["CL01", "CL02", "CL03", "CL04", "CL05", "CL06"],
  clause: ["§3.1", "§6.2", "§8.2", "§2.1", "§4.2"],
  warehouse: ["WH01", "WH02"],
};

export type Breakdown = { by: string; kpi: string; rows: { label: string; value: string; share: number; delta: string; direction: "up" | "down"; good: boolean }[] };

function breakdownOf(by: string, k: KpiFigure, period: Period, moneySym = "£"): Breakdown {
  const labels = members[by.toLowerCase()] ?? ["A", "B", "C", "D"].map((x) => `${by} ${x}`);
  const raw = labels.map((l) => 0.3 + rand(`${by}${l}${period}`));
  const max = Math.max(...raw);
  const rows = labels
    .map((label, i) => {
      const d = (rand(`${label}${k.name}${period}`) - 0.45) * 6;
      const good = lowerIsBetter(k.name) ? d < 0 : d >= 0;
      return { label, value: fmtValue(k.unit === "money" ? raw[i] * 0.6e6 : k.unit === "pct" && !/vs /i.test(k.name) ? 10 + raw[i] * 40 : raw[i] * 5, k.unit, k.name, moneySym), share: raw[i] / max, delta: `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}${k.unit === "pct" ? " pts" : "%"}`, direction: d >= 0 ? ("up" as const) : ("down" as const), good };
    })
    .sort((a, b) => b.share - a.share);
  return { by, kpi: k.name, rows };
}

/** The flow's steps that make each part of the report, so the report can point back to them */
export type Sources = { read?: FlowNode; shape?: FlowNode; compare?: FlowNode; explain?: FlowNode; check?: FlowNode; output?: FlowNode; approval?: FlowNode; write?: FlowNode };

export function sourcesOf(graph: Graph): Sources {
  const on = runOrder(graph).filter((n) => !n.off);
  const find = (f: (n: FlowNode) => boolean) => on.find(f);
  const t = (n: FlowNode) => n.type;
  /** A subject-area block's own type: read, aggregate, compare… */
  const sub = (n: FlowNode) => allSubjectAreas.flatMap((a) => a.blocks).find((b) => b.id === n.type)?.type;
  return {
    read: find((n) => ["browse", "read-kpis", "upload", "connect"].includes(t(n)) || sub(n) === "read"),
    shape: find((n) => ["breakdown", "aggregate"].includes(t(n)) || sub(n) === "aggregate"),
    compare: find((n) => t(n) === "compare" || sub(n) === "compare"),
    explain: find((n) => defOf(n).kind === "ai"),
    // The check that holds the AI step to the data: prefer one after the AI step, else any active check on the flow
    check:
      on.slice(Math.max(0, on.findIndex((n) => defOf(n).kind === "ai"))).find((n) => defOf(n).kind === "check") ??
      find((n) => defOf(n).kind === "check"),
    // What sends the results: a delivery first, the report render only when nothing sends it
    output: find((n) => ["deliver", "flag", "dashboard", "route_and_report"].includes(t(n))) ?? find((n) => t(n) === "render"),
    approval: find((n) => defOf(n).kind === "approval"),
    write: find((n) => ["outbox", "route_and_report"].includes(t(n))),
  };
}

export type Recommendation = { id: string; title: string; detail: string; impact: string };

/** What a decision or a process use case puts in front of its approver each run */
function recommendationsOf(spec: Spec): Recommendation[] {
  const kind = kindOf(spec.kind);
  if (!kind.changesSystem) return [];
  const area = spec.area;
  const items: [string, string, string][] =
    area === "merchandising"
      ? [
          ["Transfer 140 units of Wool coat from Leeds to Glasgow", "11.2 weeks of cover in Leeds, 2.1 in Glasgow · ship + pick £380", "+£2.9K margin"],
          ["Discount Merino jumper 20% in 6 stores", "Sell-through 9% over 4 weeks; no store can take a transfer", "+£1.4K margin vs a later markdown"],
          ["Wait on Leather boot for 2 weeks", "Cold snap forecast; sell-through expected to double", "Avoids £900 of markdown"],
        ]
      : area === "logistics-billing"
        ? [
            ["Review 21 over-limit analyst lines (>= ₹25,000)", "CL03/CL05/CL06 large rework & detention items queued", "₹574.8K pending review"],
            ["Approve 379 auto-validated invoice lines", "Matched 100% single active contract clauses & revisions", "₹2,286.3K ready for outbox"],
          ]
      : area === "marketing"
        ? [
            ["Move the newsletter send to Tuesday 08:00", "Open rate 4.1 pts higher on Tuesdays over 8 weeks", "+1.9K opens a send"],
            ["Pause the Retargeting ad set", "CAC £61 against a £40 target for 9 days", "Saves £1.2K a week"],
            ["Shift £3K from Brand search to Winter launch", "ROAS 5.2× against 2.1×", "+£9.6K revenue"],
          ]
        : [
            ["Hold the Outerwear promotion for a week", "Margin 2.3 pts under plan; discount depth 31%", "+£4.1K margin"],
            ["Re-forecast Footwear for December", "Sales 12% over forecast for 3 weeks", "Plan accuracy back within 2%"],
          ];
  return items.map(([title, detail, impact], i) => ({ id: `rec-${i}`, title, detail, impact }));
}

export type Report = {
  title: string;
  areaName: string;
  subjects: string[];
  kpis: KpiFigure[];
  breakdowns: Breakdown[];
  narrative: string[];
  compareLabel: string;
  /** The one comparison label every change on the page uses: "vs period before" */
  vs: string;
  recipients: string[];
  channel: string;
  /** The trigger's schedule; null until it has one */
  schedule: string | null;
  /** The schedule the spec asks for, for when the trigger isn't set yet */
  planned: string | null;
  sources: Sources;
  recommendations: Recommendation[];
  /** What's missing for the flow to produce this report, each with where it's fixed (see the Studio's showFix) */
  gaps: { text: string; fix: string }[];
};

const list = (v: unknown) => (Array.isArray(v) ? (v as string[]) : []);
const str = (v: unknown) => (typeof v === "string" ? v : "");

const currencySymbolOf = (code: string): string => {
  const up = code.trim().toUpperCase();
  if (up === "USD") return "$";
  if (up === "EUR") return "€";
  if (up === "GBP") return "£";
  if (up === "INR") return "₹";
  return up ? `${up} ` : "₹";
};

export function reportOf(spec: Spec, graph: Graph, period: Period, liveRun: LiveRunResponse | null = null): Report {
  const area = areaOf(spec.area);
  const kind = kindOf(spec.kind);
  const subjects = (area?.subjectAreas ?? []).filter((s) => spec.subjects.includes(s.id));
  const routeNode = graph.nodes.find((n) => n.type === "route_and_report");
  const routeCur = typeof routeNode?.config.currency === "string" ? routeNode.config.currency : "INR";
  const sym = spec.area === "logistics-billing" ? currencySymbolOf(routeCur) : "£";
  const kpis = kpisOf(spec).slice(0, 4).map((k) => figureOf(k, period, sym));
  const by = list(spec.values.breakdowns).length ? list(spec.values.breakdowns) : (area?.breakdowns ?? ["week"]);
  const breakdowns = kpis[0] ? by.filter((b) => b !== "week").slice(0, 2).map((b) => breakdownOf(b, kpis[0], period, sym)) : [];
  const sources = sourcesOf(graph);
  const trigger = graph.nodes.find((n) => defOf(n).kind === "trigger");
  const compareLabel = str(spec.values.compare) && str(spec.values.compare) !== "No comparison" ? str(spec.values.compare) : "Period before";

  const alignSeries = (k: KpiFigure, target: number): { series: number[]; compare: number[] } => {
    if (target === 0) return { series: k.series.map(() => 0), compare: k.compare.map(() => 0) };
    const lastVal = k.series[k.series.length - 1] || 1;
    const factor = target / lastVal;
    return {
      series: k.series.map((v) => Math.max(0, v * factor)),
      compare: k.compare.map((v) => Math.max(0, v * factor)),
    };
  };

  let recs = recommendationsOf(spec);
  if (liveRun && spec.area === "logistics-billing" && liveRun.route) {
    const rData = liveRun.route;
    const score = liveRun.score;
    const recoveredInr = score?.total_recovered_value ?? rData.total_recovered_inr ?? 0;
    const autoCount = score?.auto_added_lines ?? rData.auto_added_count ?? 0;
    const analystCount = score?.analyst_lines ?? rData.analyst_count ?? 0;
    const autoRatePct = score
      ? score.auto_recovery_rate * 100
      : ((rData.auto_added_inr ?? 0) / Math.max(1, recoveredInr)) * 100;
    if (kpis[0]) {
      const scaled = alignSeries(kpis[0], recoveredInr);
      kpis[0] = {
        ...kpis[0],
        unit: "money",
        value: fmtValue(recoveredInr, "money", kpis[0].name, sym),
        delta: score ? `${(score.total_recovery_rate * 100).toFixed(1)}% recovery` : `${autoCount + analystCount} lines`,
        good: score ? score.passed : recoveredInr > 0,
        direction: "up",
        series: scaled.series,
        compare: scaled.compare,
      };
    }
    if (kpis[1]) {
      const scaled = alignSeries(kpis[1], autoRatePct);
      kpis[1] = {
        ...kpis[1],
        unit: "pct",
        value: `${autoRatePct.toFixed(1)}%`,
        delta: `${autoCount} auto lines`,
        good: true,
        direction: "up",
        series: scaled.series,
        compare: scaled.compare,
      };
    }
    if (kpis[2] && score) {
      const scaled = alignSeries(kpis[2], score.double_billed_events);
      kpis[2] = {
        ...kpis[2],
        unit: "count",
        value: String(score.double_billed_events),
        delta: score.double_billed_events === 0 ? "0 violations" : `${score.double_billed_events} violations`,
        good: score.double_billed_events === 0,
        direction: score.double_billed_events === 0 ? "down" : "up",
        series: scaled.series,
        compare: scaled.compare,
      };
    }
    if (rData.by_client && Object.keys(rData.by_client).length > 0 && kpis[0]) {
      const entries = Object.entries(rData.by_client).sort((a, b) => b[1] - a[1]);
      const maxVal = entries[0][1] || 1;
      breakdowns.splice(
        0,
        breakdowns.length,
        {
          by: "client",
          kpi: kpis[0].name,
          rows: entries.map(([cid, amt]) => ({
            label: cid,
            value: `${sym}${Math.round(amt).toLocaleString(routeCur === "INR" ? "en-IN" : "en")}`,
            share: amt / maxVal,
            delta: `${Math.round((amt / Math.max(1, recoveredInr)) * 100)}%`,
            direction: "up",
            good: true,
          })),
        },
      );
    }
    if (rData.analyst_sample?.length) {
      recs = rData.analyst_sample.slice(0, 6).map((ln) => ({
        id: ln.event_ref,
        title: `${ln.client_id} · ${ln.service_code} (${ln.event_ref})`,
        detail: `Clause ${ln.clause_ref} · over auto-add threshold or ambiguous`,
        impact: `${sym}${Math.round(ln.charge).toLocaleString(routeCur === "INR" ? "en-IN" : "en")}`,
      }));
    }
  }

  const narrative: string[] = [];
  if (liveRun && spec.area === "logistics-billing" && liveRun.route) {
    const recoveredVal = liveRun.score?.total_recovered_value ?? liveRun.route.total_recovered_inr ?? 0;
    const autoLines = liveRun.score?.auto_added_lines ?? liveRun.route.auto_added_count ?? 0;
    const analystLines = liveRun.score?.analyst_lines ?? liveRun.route.analyst_count ?? 0;
    const rateNote = liveRun.score ? ` (${(liveRun.score.total_recovery_rate * 100).toFixed(1)}%)` : "";
    narrative.push(
      `Executed Statement 5 7-block pipeline on ${liveRun.data_dir}: recovered ${sym}${Math.round(recoveredVal).toLocaleString(routeCur === "INR" ? "en-IN" : "en")}${rateNote}, auto-added ${autoLines} lines, queued ${analystLines} exceptions for analyst review.`,
    );
  } else {
    const [a, b] = kpis;
    if (a) {
      const top = [...(breakdowns[0]?.rows ?? [])].sort((x, y) => Math.abs(parseFloat(y.delta.replace("−", "-"))) - Math.abs(parseFloat(x.delta.replace("−", "-"))))[0];
      narrative.push(`${a.name} is ${a.value}, ${a.delta} against the ${compareLabel.toLowerCase()}${top ? `; ${top.label} moved it most (${top.delta})` : ""}.`);
    }
    if (b) narrative.push(`${b.name} ${b.good ? "improved" : "slipped"} to ${b.value} (${b.delta}).`);
    if (kind.changesSystem) narrative.push(`${recs.length} recommendations are waiting for approval; nothing is changed until they're approved.`);
  }

  const gaps: Report["gaps"] = [];
  if (!kpis.length) gaps.push({ text: "No KPIs: add them to the spec or pick a subject area", fix: "spec:kpis" });
  if (!sources.read) gaps.push({ text: "Nothing reads data yet: add a source or a subject-area read block", fix: "blocks" });
  if (!sources.output && !sources.write) gaps.push({ text: "Nothing sends the report: add Deliver, Notify or Dashboard", fix: "blocks" });
  if (sources.explain && !sources.check && spec.area !== "logistics-billing") gaps.push({ text: "The AI narrative isn't checked: add a check after it", fix: "blocks" });

  return {
    title: spec.title,
    areaName: area?.name ?? "",
    subjects: subjects.map((s) => s.name),
    kpis,
    breakdowns,
    narrative,
    compareLabel,
    vs: `vs ${compareLabel.toLowerCase()}`,
    recipients: list(spec.values.recipients),
    channel: str(spec.values.channel) || (sources.output?.type === "dashboard" ? "Dashboard only" : "Outbox & Report"),
    schedule: str(trigger?.config.when) || null,
    planned: str(spec.values.frequency) || str(spec.values.cadence) || null,
    sources,
    recommendations: recs,
    gaps,
  };
}

/* ---------- Sandbox runs ---------- */

export type SandboxRun = { id: string; slot: Date; status: "passed" | "held" | "waiting"; ms: number; note: string };

/** Promoting to sandbox replays the flow on the last six scheduled slots' real data. Nothing is sent and nothing is
 *  written: each run shows what it would have done. Newest first */
export function sandboxRunsOf(
  spec: Spec,
  graph: Graph,
  since: number | undefined,
  backendRuns: BackendRunSummary[] = [],
): SandboxRun[] {
  if (!since) return [];
  if (spec.area === "logistics-billing" && backendRuns.length > 0) {
    return backendRuns.slice(0, 6).map((br) => {
      const ms = Math.round((br.steps ?? []).reduce((t, s) => t + (s.seconds ?? 0) * 1000, 0));
      const parsed = br.started_at ? Date.parse(br.started_at) : NaN;
      return {
        id: br.run_id,
        slot: new Date(Number.isFinite(parsed) ? parsed : since),
        status: br.status === "ok" ? "passed" : "held",
        ms: Math.max(1, ms),
        note: `${br.dry_run ? "Dry run" : "Run"} on ${br.data_dir ?? "data/out"} (${br.run_id})`,
      };
    });
  }
  const kind = kindOf(spec.kind);
  const sources = sourcesOf(graph);
  const r0 = reportOf(spec, graph, "week");
  const schedule = r0.schedule ?? r0.planned ?? "";
  const step = (/monday|week/i.test(schedule) ? 7 : /month/i.test(schedule) ? 30 : 1) * 86400000;
  const recipients = list(spec.values.recipients).join(", ") || "the recipients";
  return Array.from({ length: 6 }, (_, i) => {
    const slot = new Date(since - (i + 1) * step);
    slot.setHours(7, 0, 0, 0);
    const r = rand(`${spec.title}${i}`);
    const status: SandboxRun["status"] = sources.check && r < 0.17 ? "held" : kind.changesSystem ? "waiting" : "passed";
    const note =
      status === "held"
        ? "A figure in the narrative didn't match the data, so the report would have been held back"
        : status === "waiting"
          ? `${recommendationsOf(spec).length} recommendations would have gone for approval`
          : `Would have been sent to ${recipients}`;
    return { id: `sbx-${i}`, slot, status, ms: Math.round(28000 + r * 30000), note };
  });
}
