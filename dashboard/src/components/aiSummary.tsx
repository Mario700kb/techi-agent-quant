// AI & Fusion, the main view (V3.1): who the configured agents are, how they voted in the latest cycles and how sure they said they were.
// Counted from the signals the API already lists. HOLD is a vote; an agent without an answer abstained. A stated confidence is not a probability.
import { Link } from "react-router";
import { useAgents, useSignals } from "../api/hooks";
import { DASH, formatLatency, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { statusStyle } from "../lib/status";
import { ColumnChart } from "./Columns";
import { LINK } from "./enginePanels";
import { agentColor } from "./market";
import { ToolTable } from "./ToolTable";
import { ActionBadge, Card, EmptyState, QueryView, StatusDot, Timestamp } from "./ui";

const CYCLES = 24;
const useRealSignals = () => {
  const query = useSignals({ limit: 100 });
  return { query, rows: (query.data?.items ?? []).filter((s) => !s.simulated) };
};

export function ConfiguredAgents() {
  const t = useT();
  const agents = useAgents();
  const { rows } = useRealSignals();
  const latest = rows[0];
  return (
    <Card title="Configured agents" subtitle={latest ? <><T>latest real decision</T> · {latest.instrument} · <Timestamp iso={latest.created_at} /></> : undefined} padded={false}
      actions={<Link to="/agents" className={LINK}><T>Details</T></Link>}>
      <QueryView query={agents}>{(list) => (
        <ToolTable id="ai-agents" rows={list.filter((a) => a.role === "research")} rowKey={(a) => a.id} columns={[
          { key: "agent", header: "Agent", cell: (a) => <span className="inline-flex items-center gap-2 font-medium text-ink"><i className="size-2 rounded-full" style={{ background: agentColor(a.id) }} aria-hidden />{a.display_name}</span> },
          { key: "provider", header: "Provider", hideBelow: "md", cell: (a) => a.provider },
          { key: "model", header: "Model", hideBelow: "lg", cell: (a) => <span className="font-mono text-xs">{a.model}</span> },
          { key: "state", header: "State", cell: (a) => { const s = a.enabled ? statusStyle(a.state) : statusStyle("disabled"); return <span className="inline-flex items-center gap-2 text-ink"><StatusDot tone={s.tone} />{t(s.label)}</span>; } },
          { key: "vote", header: "Latest recommendation", cell: (a) => { const out = latest?.agents.find((x) => x.agent_id === a.id); return out?.action ? <ActionBadge action={out.action} /> : <span className="text-ink-3">{out ? t(statusStyle(out.status).label) : t("not selected")}</span>; } },
          { key: "confidence", header: "Stated confidence", align: "right", cell: (a) => <span className="num">{formatNumber(latest?.agents.find((x) => x.agent_id === a.id)?.confidence ?? null, 2)}</span> },
          { key: "latency", header: "Average latency", align: "right", hideBelow: "md", cell: (a) => <span className="num">{formatLatency(a.stats.avg_latency_ms)}</span> },
          { key: "success", header: "Answers received", align: "right", hideBelow: "md", cell: (a) => <span className="num">{a.stats.success_rate === null ? DASH : formatPercent(a.stats.success_rate, 1)}</span> },
          { key: "cost", header: "Estimated cost, USD", align: "right", hideBelow: "lg", cell: (a) => <span className="num">{formatNumber(a.stats.cost_usd, 2)}</span> },
        ]} />
      )}</QueryView>
    </Card>
  );
}

export function ConsensusCharts() {
  const t = useT();
  const { query, rows } = useRealSignals();
  const cycles = rows.slice(0, CYCLES).reverse();
  const count = (s: (typeof rows)[number], action: string | null) => s.agents.filter((a) => a.action === action).length;
  const stated = rows.flatMap((s) => s.agents).filter((a) => (a.action === "BUY" || a.action === "SELL") && a.confidence !== null).map((a) => Math.min(9, Math.floor(a.confidence! * 10)));
  const from = stated.length ? Math.min(...stated) : 0, to = stated.length ? Math.max(...stated) : 0;
  const empty = <EmptyState compact title={query.isPending ? "Loading…" : "No real AI decisions yet"} />;
  return (
    <div className="grid gap-4 xl:grid-cols-12">
      <Card className="xl:col-span-8" title="Consensus per cycle" subtitle={t("Votes in the latest {n} real decisions, all instruments. HOLD is a vote; no answer is an abstention.", { n: cycles.length })}>
        {cycles.length ? (
          <>
            <ColumnChart whole label={t("Votes per cycle")} bars={cycles.map((s) => ({
              label: s.created_at.slice(11, 16),
              title: `${s.instrument} ${s.created_at.slice(0, 16).replace("T", " ")} UTC: ${count(s, "BUY")} BUY, ${count(s, "SELL")} SELL, ${count(s, "HOLD")} HOLD, ${count(s, null)} ${t("abstained")}`,
              parts: [{ value: count(s, "BUY"), fill: "ok", label: "BUY" }, { value: count(s, "SELL"), fill: "bad", label: "SELL" }, { value: count(s, "HOLD"), fill: "neutral", label: "HOLD" }, { value: count(s, null), fill: "hatch", label: t("abstained") }],
            }))} />
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-3">
              {([["BUY", "bg-emerald-400"], ["SELL", "bg-rose-400"], ["HOLD", "bg-ink-3"], ["abstained", "bg-[repeating-linear-gradient(135deg,var(--surface-2)_0_2px,var(--field)_2px_4px)]"]] as const).map(([name, tone]) => (
                <span key={name} className="inline-flex items-center gap-2"><i className={`h-1.5 w-3.5 rounded-full ${tone}`} aria-hidden />{t(name)}</span>
              ))}
            </div>
          </>
        ) : empty}
      </Card>
      <Card className="xl:col-span-4" title="Stated confidence" subtitle={t("{n} BUY and SELL answers of the latest {s} decisions; not a probability", { n: stated.length, s: rows.length })}>
        {stated.length ? <ColumnChart whole label={t("Stated confidence")} bars={Array.from({ length: to - from + 1 }, (_, i) => ({ label: `${((from + i) / 10).toFixed(1)}`, parts: [{ value: stated.filter((x) => x === from + i).length }] }))} /> : empty}
      </Card>
    </div>
  );
}

export function NotAiNote() {
  return (
    <Card title="Not part of this chain: decisions by fixed rules">
      <p className="text-[13px] text-ink-3"><T>Scalping Experimental PAPER and the Crypto trend book decide by fixed rules. Their entries and refusals are in the Trading Terminal, never in the AI statistics.</T></p>
    </Card>
  );
}
