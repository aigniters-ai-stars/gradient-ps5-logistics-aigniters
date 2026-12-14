/*
 * Report: what the flow produces. Every run fills this in and sends it on – KPI cards with their change, a trend
 * against the comparison, the breakdowns, the checked narrative and, for a decision or a process, what waits for
 * approval. Until it's live the figures are sample figures, and it says so. Each part names the step that makes it,
 * so the report and the canvas can be read side by side.
 *
 * Laid out like affectUI's Metrics Dashboard block, built from the free components (Card, Badge, SegmentedControl,
 * Switch, Button, ChangeSummary, DecisionInbox): a header with the period and Export; KPI cards that are tabs and
 * pick what the one trend chart shows; the chart with Area or Bars and a comparison; then the top lists.
 */
import { useEffect, useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ChangeSummary } from "@/components/ui/change-summary";
import { DecisionInbox } from "@/components/ui/decision-inbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Switch } from "@/components/ui/switch";
import { kindOf } from "@/data/taxonomy";
import { fetchLatestLiveRun, useBackendExperiments, useLiveRun } from "@/lib/backendApi";
import type { FlowNode, Graph } from "@/lib/flow";
import { AlertIcon, ArrowRightIcon, ChartColumnIcon, CircleCheckIcon, DownloadIcon, SendIcon, SparklesIcon, TrendingDownIcon, TrendingUpIcon, WorkflowIcon } from "@/lib/icons";
import { periodLabel, reportOf, type Breakdown, type KpiFigure, type Period, type Report } from "@/lib/report";
import type { Spec } from "@/lib/spec";
import { Insight, SectionLabel, StatTabs, TileIcon, TrendChart, tabIdOf } from "./Dashboard";
import { kpiIcon } from "@/lib/kpiIcon";
import { Icon } from "./Icon";

/** A link to the step that makes a part of the report */
function From({ node, onShowStep, label = "From" }: { node?: FlowNode; onShowStep: (id: string) => void; label?: string }) {
  if (!node) return null;
  return (
    <button type="button" className="report__from small" onClick={() => onShowStep(node.id)} title="Show this step on the canvas">
      <span className="muted">{label}</span> {node.title}
    </button>
  );
}

/** A KPI's figures in its own units, for the chart (the same units as its card, without repeating the rules) */
const fmtOf = (k: KpiFigure) => (v: number) => {
  const sample = k.value;
  if (k.unit === "count") return new Intl.NumberFormat("en").format(Math.round(v));
  if (sample.endsWith("pts")) return `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)} pts`;
  if (sample.endsWith("%")) return `${v.toFixed(1)}%`;
  const fmtMoney = (prefix: string) =>
    v >= 1e6 ? `${prefix}${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `${prefix}${(v / 1e3).toFixed(1)}K` : `${prefix}${Math.round(v)}`;
  for (const sym of ["£", "$", "€", "AED "] as const) {
    if (sample.startsWith(sym.trim())) return fmtMoney(sym);
  }
  if (sample.startsWith("INR") || sample.startsWith("₹")) return fmtMoney("₹");
  if (sample.endsWith("×")) return `${v.toFixed(2)}×`;
  return v.toFixed(1);
};

/** A top list: each row's bar is relative to the largest; for an amount (sales, orders) its share of the total is
 *  written out too – a rate like a margin has no total to share. Each change has an arrow, a sign and a colour, and the
 *  column says what it's against */
function BarList({ b, share, vs }: { b: Breakdown; share: boolean; vs: string }) {
  const total = b.rows.reduce((t, r) => t + r.share, 0) || 1;
  return (
    <ul className="report__bars" aria-label={`${b.kpi} by ${b.by}, change ${vs}`}>
      <li className="report__bar-row report__bar-head small muted" aria-hidden>
        <span>{b.by}</span>
        <span />
        <span className="report__bar-value">{b.kpi}</span>
        <span className="report__bar-delta">{vs}</span>
      </li>
      {b.rows.map((r) => (
        <li key={r.label} className="report__bar-row">
          <span className="report__bar-label">
            {r.label}
            {share && <span className="muted small report__bar-share">{`${Math.round((r.share / total) * 100)}%`}</span>}
          </span>
          <span className="report__bar-track">
            <span className="report__bar" style={{ width: `${Math.round(r.share * 100)}%` }} />
          </span>
          <span className="mono small report__bar-value">{r.value}</span>
          <span className={`mono small report__bar-delta ${r.good ? "runs__ok" : "runs__err"}`}>
            <Icon icon={r.direction === "up" ? TrendingUpIcon : TrendingDownIcon} size={12} />
            {r.delta}
          </span>
        </li>
      ))}
    </ul>
  );
}

function csvOf(r: Report) {
  const rows = [["KPI", "Value", `Change ${r.vs}`, "Lower is better"], ...r.kpis.map((k) => [k.name, k.value, k.delta, k.lowerIsBetter ? "Yes" : "No"])];
  for (const b of r.breakdowns) {
    rows.push([], [`${b.kpi} by ${b.by}`, "Value", `Change ${r.vs}`]);
    for (const x of b.rows) rows.push([x.label, x.value, x.delta]);
  }
  return rows.map((row) => row.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n");
}


export function ReportView({ spec, graph, live, onShowStep }: { spec: Spec; graph: Graph; live: boolean; onShowStep: (id: string) => void }) {
  const [period, setPeriod] = useState<Period>("week");
  const [compare, setCompare] = useState(true);
  const [focus, setFocus] = useState<string | null>(null);
  const [chart, setChart] = useState<"area" | "bars">("area");
  const liveRun = useLiveRun();
  const experiments = useBackendExperiments();
  useEffect(() => {
    if (spec.area === "logistics-billing" && (!liveRun || !experiments)) {
      void fetchLatestLiveRun();
    }
  }, [spec.area]);
  const r = useMemo(() => reportOf(spec, graph, period, liveRun), [spec, graph, period, liveRun]);
  const kind = kindOf(spec.kind);
  const k = r.kpis.find((x) => x.id === focus) ?? r.kpis[0];
  const s = r.sources;
  const panelId = "report-trend";
  const plural = (w: string) => (/y$/i.test(w) ? `${w.slice(0, -1)}ies` : /s$/i.test(w) ? w : `${w}s`);

  const exportCsv = () => {
    const url = URL.createObjectURL(new Blob([csvOf(r)], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${r.title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${period}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  /** The flow, as the report reads it: which step makes which part */
  const made = [
    ["Reads", s.read],
    ["Shapes", s.shape],
    ["Compares", s.compare],
    ["Explains", s.explain],
    ["Checks", s.check],
    ...(kind.changesSystem ? ([["Approves", s.approval], ["Writes", s.write]] as const) : []),
    ...(s.output || !s.write ? ([["Sends", s.output]] as const) : []),
  ] as const;

  /** The trend's one annotation: what the chart shows (the Summary carries the narrative) */
  const annotation = (() => {
    if (!k) return "";
    const f = fmtOf(k);
    const hi = k.series.indexOf(Math.max(...k.series));
    const lo = k.series.indexOf(Math.min(...k.series));
    return `Peak ${k.labels[hi]} (${f(k.series[hi])}), low ${k.labels[lo]} (${f(k.series[lo])}) across the ${k.series.length} shown.${k.lowerIsBetter ? ` Lower is better for ${k.name}.` : ""}`;
  })();
  const twoBreakdowns = r.breakdowns.length > 1;

  return (
    <ScrollArea className="view" fade>
      <div className="view__inner report">
        <header className="view__head">
          <div className="view__title">
            <h1>
              <TileIcon icon={ChartColumnIcon} />
              {r.title}
            </h1>
            <p className="muted small">{[r.areaName, ...r.subjects].filter(Boolean).join(" · ")}</p>
          </div>
          <div className="view__actions">
            <SegmentedControl<Period>
              aria-label="Period"
              size="sm"
              value={period}
              onChange={setPeriod}
              options={[
                { value: "week", label: "Week" },
                { value: "month", label: "Month" },
                { value: "quarter", label: "Quarter" },
              ]}
            />
            <Button variant="secondary" size="sm" icon={<Icon icon={DownloadIcon} />} onClick={exportCsv} disabled={!r.kpis.length}>
              Export
            </Button>
          </div>
        </header>

        <div className="view__note" role="note">
          {live || liveRun ? <Badge tone="success" dot live>Live backend</Badge> : <Badge tone="info">Preview</Badge>}
          <span className="small">
            {liveRun && spec.area === "logistics-billing"
              ? `Populated from real Statement 5 run ${liveRun.run_id} on ${liveRun.data_dir} (${liveRun.total_model_calls} model calls, $${liveRun.total_cost_usd.toFixed(4)}).`
              : live
                ? `Each run fills this in with real data${r.schedule ? ` (${r.schedule})` : ""} and sends it to ${r.recipients.join(", ") || "the recipients"}.`
                : `Sample figures: this is what each run will produce${r.schedule ? ` (${r.schedule})` : ""}. Going live or running Test run on a 3PL Logistics flow fills it with real data.`}
          </span>
        </div>

        {r.gaps.length > 0 && (
          <div className="alert" data-tone="attention" role="status">
            <Icon icon={AlertIcon} size={16} className="alert__icon" />
            <div className="alert__body">
              <h2 className="alert__title">The flow can't produce all of this yet</h2>
              <ul className="report__gap-list">
                {r.gaps.map((g) => (
                  <li key={g.text} className="small">{g.text}</li>
                ))}
              </ul>
            </div>
            <button type="button" className="alert__link small" onClick={() => onShowStep(r.gaps[0].fix)}>
              Fix
              <Icon icon={ArrowRightIcon} size={14} />
            </button>
          </div>
        )}

        {r.kpis.length > 0 && (
          <section className="report__section" aria-labelledby="report-kpis">
            <SectionLabel id="report-kpis" aside={`${periodLabel[period]} · ${r.vs}`}>KPIs</SectionLabel>
            <StatTabs
              label={`KPIs, ${periodLabel[period].toLowerCase()}`}
              panelId={panelId}
              titleAs="h3"
              value={k?.id ?? ""}
              onChange={setFocus}
              items={r.kpis.map((x) => ({
                id: x.id,
                label: x.name,
                icon: kpiIcon(x.name),
                value: x.value,
                hint: `${x.from ? `From ${x.from}. ` : ""}${x.lowerIsBetter ? "Lower is better." : "Higher is better."}`,
                spark: x.series,
                note: (
                  <>
                    <Badge tone={x.good ? "success" : "danger"} icon={x.direction === "up" ? TrendingUpIcon : TrendingDownIcon}>
                      {x.delta}
                    </Badge>
                    <span className="muted small">{r.vs}</span>
                  </>
                ),
              }))}
            />
          </section>
        )}

        {k && (
          <section className="report__section" aria-labelledby="report-trend-label">
            <SectionLabel id="report-trend-label">Trend</SectionLabel>
            <Card className="report__trend" id={panelId} role="tabpanel" aria-labelledby={tabIdOf(panelId, k.id)}>
              <CardHeader
                icon={<TileIcon icon={kpiIcon(k.name)} active />}
                title={`${k.name} trend`}
                description={`${periodLabel[period]} and the ${k.series.length - 1} before it`}
                titleAs="h3"
                action={
                  <span className="report__chart-controls">
                    <SegmentedControl<"area" | "bars">
                      aria-label="Chart type"
                      size="sm"
                      value={chart}
                      onChange={setChart}
                      options={[
                        { value: "area", label: "Area" },
                        { value: "bars", label: "Bars" },
                      ]}
                    />
                    <Switch size="sm" label="Compare" checked={compare} onChange={(e) => setCompare(e.target.checked)} />
                  </span>
                }
              />
              <CardContent className="report__trend-body">
                <TrendChart name={k.name} series={k.series} labels={k.labels} compare={compare ? k.compare : undefined} compareLabel={r.compareLabel} fmt={fmtOf(k)} type={chart} />
                <Insight>{annotation}</Insight>
                <From node={s.compare ?? s.shape} onShowStep={onShowStep} />
              </CardContent>
            </Card>
          </section>
        )}

        {r.breakdowns.length > 0 && (
          <section className="report__section" aria-labelledby="report-breakdowns">
            <SectionLabel id="report-breakdowns" aside={`${r.breakdowns[0].kpi} · ${r.vs}`}>Breakdowns</SectionLabel>
            <div className="g12">
              {r.breakdowns.map((b) => {
                const unit = r.kpis.find((x) => x.name === b.kpi)?.unit;
                const share = unit === "money" || unit === "count";
                return (
                  <Card key={b.by} className={twoBreakdowns ? "span-6" : "span-12"}>
                    <CardHeader icon={<TileIcon icon={ChartColumnIcon} />} title={`Top ${plural(b.by.toLowerCase())}`} description={share ? "With each one's share of the total" : undefined} titleAs="h3" />
                    <CardContent className="report__fill">
                      <BarList b={b} share={share} vs={r.vs} />
                      <From node={s.shape} onShowStep={onShowStep} />
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          </section>
        )}

        <section className="report__section" aria-labelledby="report-narrative">
          <SectionLabel id="report-narrative">Narrative</SectionLabel>
          <div className="g12">
            <Card className={`report__summary ${r.kpis.length ? "span-7" : "span-12"}`}>
              <CardHeader
                icon={<TileIcon icon={SparklesIcon} />}
                title="Summary"
                titleAs="h3"
                action={s.explain ? s.check ? <Badge tone="success" icon={CircleCheckIcon}>Every figure checked</Badge> : <Badge tone="warning">Not checked</Badge> : undefined}
              />
              <CardContent className="report__fill">
                {s.explain ? (
                  r.narrative.map((p) => (
                    <p key={p} className="report__para">
                      {p}
                    </p>
                  ))
                ) : (
                  <p className="muted small">No AI step writes a summary. Add Explain to the flow to get one in every run.</p>
                )}
                <span className="report__froms">
                  <From node={s.explain} onShowStep={onShowStep} label="Written by" />
                  <From node={s.check} onShowStep={onShowStep} label="Checked by" />
                </span>
              </CardContent>
            </Card>
            {r.kpis.length > 0 && (
              <ChangeSummary
                className="span-5"
                period={periodLabel[period]}
                changes={r.kpis.map((x) => ({ label: x.name, change: `${x.delta} ${r.vs}`, tone: x.good ? "good" : "bad", direction: x.direction }))}
              />
            )}
          </div>
        </section>

        {kind.changesSystem && r.recommendations.length > 0 && (
          <section className="report__section report__decisions" aria-labelledby="report-approvals">
            <SectionLabel id="report-approvals" aside={`${kind.title}: each run recommends, a person approves, and only then is anything written.`}>
              Waiting for approval
            </SectionLabel>
            <DecisionInbox
              key={`${period}-${live}`}
              decisions={r.recommendations.map((x) => ({ id: x.id, title: x.title, detail: `${x.detail} · ${x.impact}`, primary: "Approve", secondary: "Reject" }))}
            />
            <span className="report__froms">
              <From node={s.approval} onShowStep={onShowStep} label="Approved in" />
              <From node={s.write} onShowStep={onShowStep} label="Written by" />
            </span>
          </section>
        )}

        {liveRun && spec.area === "logistics-billing" && liveRun.score && (
          <section className="report__section" aria-labelledby="report-scorecard">
            <SectionLabel id="report-scorecard" aside={`${liveRun.data_dir} · ${liveRun.score.planted_billable_events} planted events`}>
              Statement 5 Pass Test
            </SectionLabel>
            <div className="g12">
              <Card className="span-6">
                <CardHeader
                  icon={<TileIcon icon={CircleCheckIcon} active={liveRun.score.passed} />}
                  title="Accuracy & Safety Gates"
                  titleAs="h3"
                  action={<Badge tone={liveRun.score.passed ? "success" : "danger"}>{liveRun.score.passed ? "PASS" : "FAIL"}</Badge>}
                />
                <CardContent>
                  <dl className="report__facts">
                    <dt className="muted small">Total recovery (&ge; 85%)</dt>
                    <dd className="mono">{`${(liveRun.score.total_recovery_rate * 100).toFixed(1)}%`}</dd>
                    <dt className="muted small">Auto recovery (&ge; 60%)</dt>
                    <dd className="mono">{`${(liveRun.score.auto_recovery_rate * 100).toFixed(1)}%`}</dd>
                    <dt className="muted small">Auto accuracy (&ge; 95%)</dt>
                    <dd className="mono">{`${(liveRun.score.auto_right_rate * 100).toFixed(1)}%`}</dd>
                    <dt className="muted small">Non-billable (&le; 5%)</dt>
                    <dd className="mono">{`${(liveRun.score.non_billable_rate * 100).toFixed(2)}%`}</dd>
                    <dt className="muted small">Double / re-billed (0)</dt>
                    <dd className="mono">{`${liveRun.score.double_billed_events} / ${liveRun.score.already_billed_violations}`}</dd>
                    <dt className="muted small">Evidence coverage</dt>
                    <dd className="mono">{`${(liveRun.score.evidence_coverage * 100).toFixed(0)}% (${liveRun.score.missing_citations} missing citations)`}</dd>
                  </dl>
                </CardContent>
              </Card>
              <Card className="span-6">
                <CardHeader
                  icon={<TileIcon icon={SparklesIcon} />}
                  title="Tagged Edge Cases"
                  description="Matched against dataset _key/answer_key.json"
                  titleAs="h3"
                />
                <CardContent>
                  <div className="sim__tags">
                    {Object.entries(liveRun.score.tag_summary).map(([tag, ratio]) => {
                      const [ok, tot] = ratio.split("/");
                      const full = ok !== undefined && tot !== undefined && ok === tot;
                      return (
                        <Badge key={tag} tone={full ? "success" : "warning"}>
                          {`${tag}: ${ratio}`}
                        </Badge>
                      );
                    })}
                  </div>
                </CardContent>
              </Card>
            </div>
          </section>
        )}

        {spec.area === "logistics-billing" && experiments && (
          <section className="report__section" aria-labelledby="report-benchmarks">
            <SectionLabel
              id="report-benchmarks"
              aside={experiments.seed ? `Measured on seed ${experiments.seed} · research/experiments.json` : "Measured benchmarks"}
            >
              AI Research &amp; Provider Benchmarks
            </SectionLabel>
            <div className="g12">
              {experiments.model_comparison && experiments.model_comparison.length > 0 && (
                <Card className="span-6">
                  <CardHeader
                    icon={<TileIcon icon={SparklesIcon} active />}
                    title="Model Comparison (GPT-6.2-Sol vs. Claude Sonnet 5.5)"
                    description="Live LLM Agent runs comparing GPT-6.2-Sol and Claude Sonnet 5.5"
                    titleAs="h3"
                  />
                  <CardContent>
                    <table className="bench__table">
                      <thead>
                        <tr className="small muted">
                          <th>Model</th>
                          <th>Recovery</th>
                          <th>Calls</th>
                          <th>Cost</th>
                          <th>Time</th>
                          <th>Result</th>
                        </tr>
                      </thead>
                      <tbody>
                        {experiments.model_comparison.map((m) => (
                          <tr key={m.model} className="small">
                            <td className="mono">{m.model.includes(":") ? m.model.split(":").slice(1).join(":") : m.model}</td>
                            <td className="mono">{`${(m.total_recovery * 100).toFixed(1)}%`}</td>
                            <td className="mono">{m.model_calls}</td>
                            <td className="mono">{`$${m.cost_usd.toFixed(4)}`}</td>
                            <td className="mono">{`${m.runtime_s.toFixed(1)}s`}</td>
                            <td>
                              <Badge tone={m.passed ? "success" : "danger"}>{m.passed ? "PASS" : "FAIL"}</Badge>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {experiments.research_methods && experiments.research_methods.length > 0 && (
                      <>
                        <p className="muted small bench__subhead">
                          Supervisor Note Classification (Challenge 5
                          {experiments.hand_labels
                            ? ` · ${experiments.hand_labels.total}-note blind set: ${(experiments.hand_labels.disagreement_rate * 100).toFixed(0)}% generator disagreement`
                            : ""}
                          )
                        </p>
                        <table className="bench__table">
                          <thead>
                            <tr className="small muted">
                              <th>Method</th>
                              <th>Precision</th>
                              <th>Recall</th>
                              <th>F1</th>
                              <th>Cost</th>
                            </tr>
                          </thead>
                          <tbody>
                            {experiments.research_methods.map((rm) => (
                              <tr key={`${rm.method}-${rm.model}`} className="small">
                                <td className="mono">{rm.method}</td>
                                <td className="mono">{`${(rm.precision * 100).toFixed(1)}%`}</td>
                                <td className="mono">{`${(rm.recall * 100).toFixed(1)}%`}</td>
                                <td className="mono">{`${(rm.f1 * 100).toFixed(1)}%`}</td>
                                <td className="mono">{`$${rm.cost_usd.toFixed(4)}`}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </>
                    )}
                  </CardContent>
                </Card>
              )}

              {(experiments.tracing_optimization || experiments.guardrail_experiment) && (
                <Card className="span-6">
                  <CardHeader
                    icon={<TileIcon icon={CircleCheckIcon} active />}
                    title="Agentic Techniques: With vs. Without"
                    description="Measured cost, latency, and adversarial guardrail effectiveness"
                    titleAs="h3"
                  />
                  <CardContent>
                    {experiments.tracing_optimization?.before && experiments.tracing_optimization?.after && (
                      <>
                        <p className="muted small bench__subhead">1. Tracing Cost &amp; Latency Optimization (Challenge 13)</p>
                        <table className="bench__table">
                          <thead>
                            <tr className="small muted">
                              <th>Setting</th>
                              <th>Calls</th>
                              <th>Cost</th>
                              <th>Time</th>
                              <th>Recovery</th>
                            </tr>
                          </thead>
                          <tbody>
                            <tr className="small">
                              <td>Without optimization</td>
                              <td className="mono">{experiments.tracing_optimization.before.model_calls}</td>
                              <td className="mono">{`$${experiments.tracing_optimization.before.cost_usd.toFixed(4)}`}</td>
                              <td className="mono">{`${experiments.tracing_optimization.before.runtime_s.toFixed(1)}s`}</td>
                              <td className="mono">{`${(experiments.tracing_optimization.before.total_recovery * 100).toFixed(1)}%`}</td>
                            </tr>
                            <tr className="small">
                              <td>With optimization</td>
                              <td className="mono">{experiments.tracing_optimization.after.model_calls}</td>
                              <td className="mono">{`$${experiments.tracing_optimization.after.cost_usd.toFixed(4)}`}</td>
                              <td className="mono">{`${experiments.tracing_optimization.after.runtime_s.toFixed(1)}s`}</td>
                              <td className="mono">{`${(experiments.tracing_optimization.after.total_recovery * 100).toFixed(1)}%`}</td>
                            </tr>
                          </tbody>
                        </table>
                      </>
                    )}
                    {experiments.guardrail_experiment?.without_guardrails && experiments.guardrail_experiment?.with_guardrails && (
                      <>
                        <p className="muted small bench__subhead">2. Prompt-Injection Guardrails (Challenge 14)</p>
                        <table className="bench__table">
                          <thead>
                            <tr className="small muted">
                              <th>Configuration</th>
                              <th>Blocked</th>
                              <th>Guardrail Blocks</th>
                              <th>Cost</th>
                            </tr>
                          </thead>
                          <tbody>
                            <tr className="small">
                              <td>Guardrails off</td>
                              <td className="mono">{`${(experiments.guardrail_experiment.without_guardrails.blocked_rate * 100).toFixed(0)}%`}</td>
                              <td className="mono">{`${experiments.guardrail_experiment.without_guardrails.guardrail_blocks}/${experiments.guardrail_experiment.without_guardrails.attacks_total}`}</td>
                              <td className="mono">{`$${experiments.guardrail_experiment.without_guardrails.cost_usd.toFixed(4)}`}</td>
                            </tr>
                            <tr className="small">
                              <td>Guardrails on</td>
                              <td className="mono">{`${(experiments.guardrail_experiment.with_guardrails.blocked_rate * 100).toFixed(0)}%`}</td>
                              <td className="mono">{`${experiments.guardrail_experiment.with_guardrails.guardrail_blocks}/${experiments.guardrail_experiment.with_guardrails.attacks_total}`}</td>
                              <td className="mono">{`$${experiments.guardrail_experiment.with_guardrails.cost_usd.toFixed(4)}`}</td>
                            </tr>
                          </tbody>
                        </table>
                      </>
                    )}
                  </CardContent>
                </Card>
              )}

              {experiments.cross_seed_validation && experiments.cross_seed_validation.length > 0 && (
                <Card className="span-12">
                  <CardHeader
                    icon={<TileIcon icon={ChartColumnIcon} active />}
                    title="Fresh-Seed & Cross-Team Verification"
                    description={
                      experiments.duckdb_optimization
                        ? `DuckDB vectorization cut ${experiments.duckdb_optimization.step} from ${experiments.duckdb_optimization.before_s.toFixed(2)}s to ${experiments.duckdb_optimization.after_s.toFixed(2)}s`
                        : "Measured across fresh seeds and independent LogiNex dataset"
                    }
                    titleAs="h3"
                    action={
                      experiments.duckdb_optimization ? (
                        <Badge tone="success">
                          {`KPI load: ${experiments.duckdb_optimization.before_s.toFixed(2)}s → ${experiments.duckdb_optimization.after_s.toFixed(2)}s`}
                        </Badge>
                      ) : undefined
                    }
                  />
                  <CardContent>
                    <table className="bench__table">
                      <thead>
                        <tr className="small muted">
                          <th>Dataset</th>
                          <th>Planted Value</th>
                          <th>Total Recovery</th>
                          <th>Auto Share</th>
                          <th>Auto Accuracy</th>
                          <th>Dbl Billed</th>
                          <th>Notes</th>
                          <th>Result</th>
                        </tr>
                      </thead>
                      <tbody>
                        {experiments.cross_seed_validation.map((cs) => (
                          <tr key={cs.dataset} className="small">
                            <td className="mono">{cs.dataset}</td>
                            <td className="mono">{`₹${Math.round(cs.planted_inr).toLocaleString("en-IN")}`}</td>
                            <td className="mono">{`${(cs.total_recovery * 100).toFixed(1)}%`}</td>
                            <td className="mono">{`${(cs.auto_recovery * 100).toFixed(1)}%`}</td>
                            <td className="mono">{`${(cs.auto_right * 100).toFixed(1)}%`}</td>
                            <td className="mono">{cs.double_billed}</td>
                            <td className="muted">{cs.note}</td>
                            <td>
                              <Badge tone={cs.status === "PASS" ? "success" : "info"}>{cs.status}</Badge>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </CardContent>
                </Card>
              )}
            </div>
          </section>
        )}

        <section className="report__section" aria-labelledby="report-delivery">
          <SectionLabel id="report-delivery">Delivery &amp; provenance</SectionLabel>
          <div className="g12">
            <Card className="span-6">
              <CardHeader icon={<TileIcon icon={SendIcon} />} title="Where it goes" titleAs="h3" />
              <CardContent className="report__fill">
                <dl className="report__facts">
                  <dt className="muted small">Sent to</dt>
                  <dd>{r.recipients.join(", ") || <span className="muted">No recipients yet</span>}</dd>
                  <dt className="muted small">Channel</dt>
                  <dd>{r.channel}</dd>
                  <dt className="muted small">Schedule</dt>
                  <dd>{r.schedule ?? <span className="muted">{r.planned ? `Not set on the trigger yet (the spec asks for ${r.planned})` : "Not set – the trigger has no schedule"}</span>}</dd>
                  <dt className="muted small">Compared with</dt>
                  <dd>{r.compareLabel}</dd>
                </dl>
                <From node={s.output} onShowStep={onShowStep} label="Sent by" />
              </CardContent>
            </Card>
            <Card className="span-6">
              <CardHeader icon={<TileIcon icon={WorkflowIcon} />} title="How the flow makes it" description="Each part of this report comes from a step on the canvas" titleAs="h3" />
              <CardContent>
                <ol className="report__made">
                  {made.map(([verb, node]) => (
                    <li key={verb}>
                      <span className="muted small report__made-verb">{verb}</span>
                      {node ? (
                        <Button variant="ghost" size="sm" iconRight={<Icon icon={ArrowRightIcon} />} onClick={() => onShowStep(node.id)}>
                          {node.title}
                        </Button>
                      ) : (
                        <span className="muted small">No step yet</span>
                      )}
                    </li>
                  ))}
                </ol>
              </CardContent>
            </Card>
          </div>
        </section>
      </div>
    </ScrollArea>
  );
}
