// AI & Fusion (Figma V3.1): the chain of one decision, the agents that take part, what they cost. Everything is counted from the signals and usage the
// API lists. HOLD is a vote, no answer is an abstention, a stated confidence is not a probability, and a risk approval is not an entry.
import { useServerText } from "../lib/serverText";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { useAgents, useControlState, useRuns, useScheduler, useSignals } from "../api/hooks";
import type { AgentView, SignalView } from "../api/types";
import { closedAt, dayName } from "../pages/Overview";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { ColumnChart } from "./Columns";
import { LINK } from "./enginePanels";
import { fusionText, outcomeText, RiskWord } from "./IntradayWorkspace";
import { KpiTile, Meter } from "./kit";
import { Code, Pairs } from "./kitV31";
import { Lines } from "./Lines";
import { MODE_LABEL } from "./ControlState";
import { ToolTable } from "./ToolTable";
import { Card, cx, DataTable, EmptyState, NoRows, QueryView, StatusDot } from "./ui";

const SHADES = ["var(--ink)", "var(--ink-3)", "var(--engine-intraday)", "var(--engine-scalping)", "var(--field)"]; // of the design, never a direction
const CYCLES = 24, DAY = 86_400_000;
/** The latest real decisions the API lists (100); simulated ones never count. */
export const useRealSignals = () => {
  const query = useSignals({ limit: 100 });
  return { query, rows: (query.data?.items ?? []).filter((s) => !s.simulated) };
};
const median = (v: number[]) => { const s = [...v].sort((a, b) => a - b), m = s.length >> 1; return s.length ? (s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2) : null; };
const answersOf = (rows: SignalView[], id: string) => rows.flatMap((s) => s.agents.filter((a) => a.agent_id === id));

export function DecisionChain() {
  const t = useT();
  const { query, rows } = useRealSignals();
  const s = rows[0];
  if (!s) return <Card title="Decision chain" subtitle="four kinds of decision, always in this order"><NoRows reads={[query]} title="No real AI decisions yet" /></Card>;
  const n = (a: string) => s.agents.filter((x) => x.action === a).length;
  const top = (["BUY", "SELL", "HOLD"] as const).map((a) => [a, n(a)] as const).sort((a, b) => b[1] - a[1])[0]!;
  const silent = s.agents.filter((a) => a.action === null).length;
  const paper = s.paper_execution;
  return (
    <Card title="Decision chain" subtitle={t("{i} · {t} UTC · four kinds of decision, always in this order", { i: s.instrument, t: closedAt(s.created_at) })} actions={<Link to={`/signals/${s.id}`} className={LINK}><T>Why</T></Link>}>
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <KpiTile label={`1 · ${t("AI recommendations")}`} value={top[1] ? `${top[0]} ×${top[1]}` : DASH} hint={t("{a} voted · {b} abstained", { a: s.agents.length - silent, b: silent })} />
        <KpiTile label={`2 · ${t("Fusion decision")}`} value={fusionText(s, t)} hint={s.fusion?.regime_ok === false ? t("the agents disagree on the market regime") : t("at least 2 agreeing agents for BUY or SELL")} />
        <KpiTile label={`3 · ${t("Risk decision")}`} value={<RiskWord s={s} />} hint={s.risk_outcome === "approved" ? t("checked again at the live price") : s.risk_outcome === "rejected" ? s.warnings?.items?.[0] : t("only for BUY or SELL")} />
        <KpiTile label={`4 · ${t("PAPER outcome")}`} value={outcomeText(s, t)} hint={paper ? t("Intraday PAPER") : t("nothing was opened")} />
      </div>
    </Card>
  );
}

const percent = (rate: number | null | undefined) => (rate === null || rate === undefined ? null : rate * 100);

function AgentState({ a }: { a: AgentView }) {
  const t = useT();
  const st = useServerText();
  if (a.enabled && a.paused_until) return (
    <span className="block max-w-72 whitespace-normal">
      <span className="inline-flex items-center gap-2 text-amber-400"><StatusDot tone="warn" />{t("Paused")}</span>
      {a.analysis_reason && <span className="block text-xs text-ink-3">{st(a.analysis_reason)}</span>}
    </span>
  );
  const [tone, label, cls] = !a.enabled ? ["neutral", "Disabled", "text-ink-3"] as const : a.availability === "unavailable" || a.activity === "error" ? ["bad", a.activity === "error" ? "Last run failed" : "Unavailable", "text-rose-400"] as const
    : a.activity === "running" ? ["ok", "Running", ""] as const : ["ok", "Available", ""] as const;
  return <span className={cx("inline-flex items-center gap-2", cls)}><StatusDot tone={tone} />{t(label)}</span>;
}

/** The agents of the active profile with their part in the latest decision and their last 24 hours. */
export function ConfiguredAgents({ full = false, actions }: { full?: boolean; actions?: ReactNode }) {
  const t = useT();
  const agents = useAgents();
  const { query, rows } = useRealSignals();
  const latest = rows[0];
  const recent = rows.filter((s) => Date.parse(s.created_at) > Date.now() - DAY);
  const today = new Date().toISOString().slice(0, 10);
  /** The part of today that is known: "≥" when an answer has no cost or the listed decisions do not reach back to midnight. */
  const costToday = (id: string) => {
    const priced = answersOf(rows.filter((s) => s.created_at.startsWith(today)), id), costs = priced.flatMap((a) => (a.cost_usd === null ? [] : [a.cost_usd]));
    if (!costs.length) return <span className="num font-medium">{DASH}</span>;
    const part = costs.length < priced.length || ((query.data?.items.length ?? 0) >= 100 && query.data!.items.at(-1)!.created_at.startsWith(today));
    return <span className="num font-medium">{part && "≥ "}{formatNumber(costs.reduce((x, c) => x + c, 0), 2)}</span>;
  };
  const num = (v: number | null, digits: number) => <span className="num font-medium">{formatNumber(v, digits)}</span>;
  return (
    <QueryView query={agents}>{(list) => {
      const shown = list.filter((a) => a.role === "research" && (a.enabled || full));
      return (
        <Card title="Configured agents" subtitle={full ? "the list follows the enabled AI accounts and the active profile" : latest ? t("{n} enabled · latest decision {t} UTC", { n: shown.length, t: closedAt(latest.created_at) }) : t("{n} enabled", { n: shown.length })} padded={false} actions={full ? actions : <Link to="/agents" className={LINK}><T>Details</T></Link>}>
          <DataTable rows={shown} rowKey={(a) => a.id} empty={<EmptyState compact title="No AI agent is enabled" />} columns={[
            { key: "a", header: "Agent", cell: (a) => (full ? <Link to={`/agents/${a.id}`} className="underline decoration-field underline-offset-2 hover:decoration-ink">{a.display_name}</Link> : a.display_name) },
            { key: "p", header: "Provider", cell: (a) => a.provider },
            ...(full ? [{ key: "m", header: "Model" as const, cell: (a: AgentView) => <span className="font-mono text-xs">{a.model}</span> }] : []),
            { key: "st", header: "State", cell: (a) => <AgentState a={a} /> },
            ...(full ? [] : [
              { key: "last", header: "Latest recommendation", cell: (a: AgentView) => { const out = latest?.agents.find((x) => x.agent_id === a.id); return out?.action ?? <span className="text-ink-3">{out ? `${t("abstain")} (${t(out.status)})` : t("not asked")}</span>; } },
              { key: "conf", header: "Confidence", align: "right" as const, cell: (a: AgentView) => num(latest?.agents.find((x) => x.agent_id === a.id)?.confidence ?? null, 2) },
            ]),
            { key: "lat", header: "Latency p50 s", align: "right", cell: (a) => { const m = median(answersOf(recent, a.id).flatMap((x) => (x.latency_ms ? [x.latency_ms] : []))); return num(m === null ? null : m / 1000, 1); } },
            ...(full ? [
              { key: "ab", header: "No answer 24 h %", align: "right" as const, cell: (a: AgentView) => { const out = answersOf(recent, a.id); return num(out.length ? (out.filter((x) => x.action === null).length / out.length) * 100 : null, 1); } },
              { key: "ok", header: "Answers received, all runs %", align: "right" as const, cell: (a: AgentView) => num(percent(a.stats.availability_rate), 1) },
              { key: "valid", header: "Usable, of the answers %", align: "right" as const, cell: (a: AgentView) => num(percent(a.stats.validity_rate), 1) },
              { key: "cost", header: "Cost, all runs USD", align: "right" as const, cell: (a: AgentView) => num(a.stats.cost_usd, 2) },
            ] : [
              { key: "av", header: "Available 24 h %", align: "right" as const, cell: (a: AgentView) => { const out = answersOf(recent, a.id); return num(out.length ? (out.filter((x) => x.action !== null).length / out.length) * 100 : null, 1); } },
            ]),
            { key: "today", header: "Cost today USD", align: "right", cell: (a) => costToday(a.id) },
          ]} />
        </Card>
      );
    }}</QueryView>
  );
}

export function LatencyChart() {
  const t = useT();
  const agents = (useAgents().data ?? []).filter((a) => a.role === "research" && a.enabled);
  const cycles = useRealSignals().rows.slice(0, CYCLES).reverse();
  const series = agents.map((a, i) => ({ name: a.display_name, color: SHADES[i % SHADES.length]!, dash: i % 2 === 1, points: cycles.flatMap((s) => { const out = s.agents.find((x) => x.agent_id === a.id); return out?.latency_ms ? [{ t: Date.parse(s.created_at), v: out.latency_ms / 1000 }] : []; }) }));
  return <Card title="Latency per agent" subtitle={t("seconds per answer, last {n} decisions", { n: cycles.length })}><Lines height={200} unit=" s" label={t("Latency per agent")} series={series} /></Card>;
}

export function ConsensusCharts() {
  const t = useT();
  const { query, rows } = useRealSignals();
  const cycles = rows.slice(0, CYCLES).reverse();
  const asked = cycles.length ? Math.max(...cycles.map((s) => s.agents.length)) : 0;
  const count = (s: SignalView, action: string | null) => s.agents.filter((a) => a.action === action).length;
  const stated = rows.flatMap((s) => s.agents).filter((a) => (a.action === "BUY" || a.action === "SELL") && a.confidence !== null).map((a) => Math.min(9, Math.floor(a.confidence! * 10)));
  const from = stated.length ? Math.min(...stated) : 0, to = stated.length ? Math.max(...stated) : 0;
  const empty = <NoRows reads={[query]} title="No real AI decisions yet" />;
  return (
    <div className="grid gap-4 2xl:grid-cols-12">
      <Card className="2xl:col-span-8" title="Consensus per cycle" subtitle={cycles.length ? t("votes of up to {n} agents, last {c} decisions · HOLD is a vote; no answer is an abstention", { n: asked, c: cycles.length }) : undefined}>
        {cycles.length ? (
          <>
            <ColumnChart whole height={198} label={t("Votes per cycle")} bars={cycles.map((s) => ({
              label: s.created_at.slice(11, 16),
              title: `${s.instrument} ${s.created_at.slice(0, 16).replace("T", " ")} UTC: ${count(s, "BUY")} BUY, ${count(s, "SELL")} SELL, ${count(s, "HOLD")} HOLD, ${count(s, null)} ${t("abstained")} (${s.agents.map((a) => `${a.agent_id} ${a.action ?? "—"}`).join(", ")})`,
              parts: [{ value: count(s, "BUY"), fill: "ok", label: "BUY" }, { value: count(s, "SELL"), fill: "bad", label: "SELL" }, { value: count(s, "HOLD"), fill: "neutral", label: "HOLD" }, { value: count(s, null), fill: "hatch", label: t("abstained") }],
            }))} />
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-3">
              {([["BUY", "bg-emerald-400"], ["SELL", "bg-rose-400"], ["HOLD", "bg-ink-3"], ["abstained", "bg-[repeating-linear-gradient(135deg,var(--surface-2)_0_2px,var(--field)_2px_4px)]"]] as const).map(([name, tone]) => (
                <span key={name} className="inline-flex items-center gap-2"><i className={`h-1 w-3 rounded-sm ${tone}`} aria-hidden />{t(name)}</span>
              ))}
            </div>
          </>
        ) : empty}
      </Card>
      <Card className="2xl:col-span-4" title="Confidence distribution" subtitle={rows.length ? t("{n} directional recommendations, last {s} decisions", { n: stated.length, s: rows.length }) : undefined}>
        {stated.length ? <ColumnChart whole height={198} label={t("Confidence distribution")} bars={Array.from({ length: to - from + 1 }, (_, i) => ({ label: `${((from + i) / 10).toFixed(1)}`, parts: [{ value: stated.filter((x) => x === from + i).length }] }))} /> : empty}
      </Card>
    </div>
  );
}

export function NotAiNote() {
  return (
    <Card title="Not part of this chain: rule-based decisions" actions={<Code>NOT AI</Code>}>
      <p className="text-sm text-ink-3"><T>Scalping Experimental PAPER and the Crypto trend rule book decide by fixed rules. Their entries and refusals are in the Trading Terminal, never in AI statistics.</T></p>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ usage and cost
export function SpendAndCost() {
  const t = useT();
  const query = useQuery({ queryKey: ["ai-usage"], queryFn: api.aiUsage, staleTime: 60_000 });
  const money = (v: number) => `${formatNumber(v, 2)} USD`;
  return (
    <QueryView query={query}>{(u) => {
      const days = [...u.by_day].sort((a, b) => a.day.localeCompare(b.day)).slice(-14);
      return (
        <div className="grid gap-4 2xl:grid-cols-12">
          <Card className="2xl:col-span-4" title="Spend" subtitle="measured usage × configured prices">
            <div className="grid gap-4">
              {u.budget.daily_usd ? <Meter label="Analysis today" used={u.today.usd} limit={u.budget.daily_usd} format={money} note="warning only" /> : null}
              {u.budget.monthly_usd ? <Meter label="Analysis this month" used={u.month.usd} limit={u.budget.monthly_usd} format={money} note="warning only" /> : null}
              <Pairs items={[
                ...(u.budget.daily_usd ? [] : [["Analysis today", money(u.today.usd)] as [string, string]]), ["Calls today", String(u.today.calls)],
                ...(u.budget.monthly_usd ? [] : [["Analysis this month", money(u.month.usd)] as [string, string]]), ["Projected month", money(u.month.projected_usd)],
                ["Cost per analysis", u.month.cost_per_analysis === null ? DASH : money(u.month.cost_per_analysis)],
                ["Research", <Link key="r" to="/research" className={LINK}>{t("AI budget by campaign")}</Link>],
              ]} />
            </div>
          </Card>
          <Card className="2xl:col-span-8" title="Cost by provider" subtitle="USD per day, last 14 days · each agent's sum of the month below">
            {days.length ? <ColumnChart height={198} label={t("AI cost per day")} bars={days.map((d) => ({ label: dayName(d.day), title: `${d.day}: ${money(d.usd)} · ${t("{n} calls", { n: d.calls })}`, parts: [{ value: d.usd }] }))} /> : <EmptyState compact title="No real analysis run in this period." />}
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-3">{u.by_provider.map((p) => <span key={`${p.agent_id}-${p.model}`}>{p.agent_id} <span className="font-mono">{p.model}</span> <b className="num text-ink">{formatNumber(p.usd, 2)}</b></span>)}</div>
          </Card>
        </div>
      );
    }}</QueryView>
  );
}

// ------------------------------------------------------------------------------------------ scheduler
export function SchedulerCards() {
  const t = useT();
  const query = useScheduler();
  const control = useControlState().data?.scheduler;
  const runs = useRuns({ kind: "real", limit: 24 });
  return (
    <div className="grid items-start gap-4 2xl:grid-cols-12">
      <Card className="2xl:col-span-4" title="Scheduler" subtitle="configuration in Settings › Analysis and schedule">
        <QueryView query={query}>{(d) => {
          const next = d.next_actions.find((a) => a.at)?.at ?? d.fixed_state.next_run_at;
          return <Pairs items={[
            ["Scheduler mode", t(MODE_LABEL[d.settings.mode])], ["Schedule", t(control ? (control.master_switch ? "on" : "off") : d.schedule.enabled ? "on" : "off")], ["Symbols", d.schedule.instruments.join(", ") || DASH],
            ["Next cycle", next ? `${closedAt(next)} UTC` : DASH], ["Runs today", `${d.quota.runs_today} / ${d.quota.max_runs_per_day}`], ["Dry run", t(d.settings.mode !== "FIXED_INTERVAL" && d.settings.dry_run ? "on" : "off")],
          ]} />;
        }}</QueryView>
      </Card>
      <Card className="2xl:col-span-8" title="Recent runs" padded={false} actions={<Link to="/agents" className={LINK}><T>All runs</T></Link>}>
        <QueryView query={runs}>{(page) => <ToolTable id="ai-runs" plain rows={page.items} rowKey={(r) => r.id} pageSize={6} empty={<EmptyState compact title="No real analysis run yet" />} columns={[
          { key: "t", header: "UTC", cell: (r) => <Link to={`/runs/${r.id}`} className="num hover:underline">{closedAt(r.started_at)}</Link> },
          { key: "sym", header: "Symbol", cell: (r) => r.instrument },
          { key: "d", header: "Duration s", align: "right", cell: (r) => <span className="num">{r.completed_at ? formatNumber((Date.parse(r.completed_at) - Date.parse(r.started_at)) / 1000, 1) : DASH}</span> },
          { key: "a", header: "Answers", align: "right", cell: (r) => <span className="num">{r.agents_ok} / {r.agents_ok + r.agents_failed}</span> },
          { key: "r", header: "Result", cell: (r) => (r.error ? <span className="text-rose-400" title={r.error}>{t("failed")}</span> : r.fusion_action === r.final_action ? r.fusion_action ?? DASH : `${r.fusion_action} · ${t("after risk")} ${r.final_action ?? DASH}`) },
        ]} />}</QueryView>
      </Card>
    </div>
  );
}
