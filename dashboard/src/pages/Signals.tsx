import { T, translate, useT, type Vars } from "../lib/i18n";
import { Drawer, KpiRow, KpiTile, PathStep, SectionTitle, TechDetails } from "../components/kit";
import { agentColor, InstrumentChart } from "../components/market";
import { ConfiguredAgents, ConsensusCharts, DecisionChain, NotAiNote, SpendAndCost } from "../components/aiViews";
import { AiCostsCard } from "../components/aiCosts";
import { AiUsagePanel } from "../components/AiUsagePanel";
import { fusionText, RiskWord, votes } from "../components/IntradayWorkspace";
import { chipClass } from "../components/ToolTable";
import { CryptoChart } from "../components/crypto";
import { FusionOverviewSection, PerformanceAndCost } from "../components/fusion2";
import { PaperPath, paperReason, PaperStatus, RISK_STEP } from "../components/paperExecution";
import { CheckCircle2, Circle, X, XCircle } from "lucide-react";
import { closedAt } from "./Overview";
import { useMemo } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useAgents, useAnalysedInstruments, useAnalysedTimeframes, useFusion, useSignal, useSignals } from "../api/hooks";
import type { SignalFilters, SignalView } from "../api/types";
import {
  ActionBadge,
  Badge,
  Card,
  ConfidenceBar,
  cx,
  DataTable,
  EmptyState,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatNumber, formatPercent, titleCase } from "../lib/format";

const PAGE = 25;
const FILTER_KEYS = ["instrument", "timeframe", "agent", "outcome", "risk", "date_from", "date_to"] as const;

export function filtersFromSearch(search: URLSearchParams): SignalFilters {
  const filters: SignalFilters = { limit: PAGE, offset: Number(search.get("offset") ?? 0) || 0 };
  for (const key of FILTER_KEYS) {
    const value = search.get(key);
    if (value) (filters as Record<string, string>)[key] = value;
  }
  return filters;
}

export function SignalsPage() {
  const t = useT();
  const { signalId } = useParams();
  const [search, setSearch] = useSearchParams();
  // a signal's own address, and a link with a filter, open the history
  const view = search.get("view") ?? (signalId || FILTER_KEYS.some((k) => search.get(k)) ? "history" : "chain");
  const filters = useMemo(() => filtersFromSearch(search), [search]);
  const signals = useSignals(filters, view === "history");
  const instruments = useAnalysedInstruments().data ?? [];
  const navigate = useNavigate();

  const update = (key: string, value: string) => {
    const next = new URLSearchParams(search);
    if (value) next.set(key, value);
    else next.delete(key);
    next.delete("offset");
    setSearch(next, { replace: true });
  };

  return (
    <>
      <PageHeader title={view === "history" ? "Signal history" : view === "usage" ? "Usage and cost" : "Decision chain"} description="What the AI is doing now, why a PAPER trade was or was not opened, and every past decision. Nothing is ever sent to a broker." />
      {view === "usage" ? (
        <div className="space-y-4"><SpendAndCost /><TechDetails lazy summary="Prices, budgets, tokens and cost per result"><div className="space-y-4"><AiCostsCard /><AiUsagePanel /><PerformanceAndCost /></div></TechDetails></div>
      ) : view === "history" ? (
        <div className="space-y-4">
          <Card title="Signal history" subtitle={signals.data ? t("{n} signal(s) · select a row for the decision path", { n: signals.data.total }) : undefined} padded={false}>
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3" role="group" aria-label={t("Instrument")}>
              {["", ...instruments].map((i) => <button key={i} type="button" aria-pressed={(filters.instrument ?? "") === i} className={chipClass((filters.instrument ?? "") === i)} onClick={() => update("instrument", i)}>{i || t("All")}</button>)}
            </div>
            <QueryView query={signals}>
              {(page) => (
                <>
                  <DataTable
                    rows={page.items}
                    rowKey={(s) => s.id}
                    onRowClick={(s) => navigate(`/signals/${s.id}?${search.toString()}`)}
                    empty={<EmptyState title="No signals match"><T>Signals appear once analysis cycles have been recorded.</T></EmptyState>}
                    columns={[
                      { key: "when", header: "UTC", cell: (s) => <span className="num">{closedAt(s.created_at)}</span> },
                      { key: "instrument", header: "Symbol", cell: (s) => <span>{s.instrument}{s.simulated && <span className="ml-1.5 align-middle"><Badge tone="warn"><T>SIM</T></Badge></span>}</span> },
                      { key: "agents", header: "AI agents", cell: (s) => votes(s, t) },
                      { key: "fusion", header: "Fusion", cell: (s) => fusionText(s, t) },
                      { key: "risk", header: "Risk", cell: (s) => <RiskWord s={s} /> },
                      { key: "paper", header: "PAPER outcome", cell: (s) => <PaperStatus paper={s.paper_execution} /> },
                      { key: "confidence", header: "Confidence", align: "right", cell: (s) => <span className="num">{formatNumber(s.confidence, 2)}</span> },
                      { key: "origin", header: "Origin", cell: (s) => <OriginBadge origin={s.data_origin} />, hideBelow: "xl" },
                    ]}
                  />
                  <Pager total={page.total} offset={filters.offset ?? 0} onPage={(offset) => { const next = new URLSearchParams(search); next.set("offset", String(offset)); setSearch(next); }} />
                </>
              )}
            </QueryView>
          </Card>
          <TechDetails summary="Filters, totals and Fusion decisions" defaultOpen={FILTER_KEYS.some((k) => k !== "instrument" && search.get(k))}>
            <div className="space-y-4">
              <SignalKpis />
              <Filters filters={filters} onChange={update} onReset={() => setSearch(new URLSearchParams({ view: "history" }), { replace: true })} />
              <FusionHistory instrument={filters.instrument} />
            </div>
          </TechDetails>
        </div>
      ) : (
        <div className="space-y-4">
          <DecisionChain />
          <ConfiguredAgents />
          <ConsensusCharts />
          <NotAiNote />
          <TechDetails lazy summary="Why trades opened or not: Fusion 2.1 state and decision funnel"><div className="space-y-4"><FusionOverviewSection /></div></TechDetails>
        </div>
      )}
      {signalId && <SignalDetail signalId={signalId} onClose={() => navigate(`/signals${search.toString() ? `?${search.toString()}` : ""}`)} />}
    </>
  );
}

/** Totals from the API (one row each), real AI runs only. */
function SignalKpis() {
  const t = useT();
  const all = useSignals({ kind: "real", limit: 1 });
  const approved = useSignals({ kind: "real", risk: "approved", limit: 1 });
  const rejected = useSignals({ kind: "real", risk: "rejected", limit: 1 });
  const hold = useSignals({ kind: "real", outcome: "HOLD", limit: 1 });
  const n = (q: typeof all) => q.data?.total;
  const directional = n(all) !== undefined && n(hold) !== undefined ? n(all)! - n(hold)! : undefined;
  const show = (v: number | undefined) => (v === undefined ? DASH : String(v));
  return (
    <KpiRow>
      <KpiTile label="Real AI signals" value={show(n(all))} hint="simulated runs excluded" />
      <KpiTile label="Directional (BUY / SELL)" value={show(directional)} hint={n(all) ? t("{p} of fused decisions", { p: formatPercent((directional ?? 0) / n(all)!) }) : "—"} />
      <KpiTile label="Pre-approved by risk" value={show(n(approved))} hint="not an entry: each one is checked again at the live price" />
      <KpiTile label="Rejected by risk" value={show(n(rejected))} hint={<Link to="/risk" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>reasons in Risk Center →</T></Link>} />
    </KpiRow>
  );
}

const FILTER_LABELS: Record<string, string> = { instrument: "Instrument", timeframe: "Timeframe", agent: "Agent", outcome: "Outcome", risk: "Risk", date_from: "From", date_to: "To" };

function Filters({ filters, onChange, onReset }: { filters: SignalFilters; onChange: (key: string, value: string) => void; onReset: () => void }) {
  const t = useT();
  const instruments = useAnalysedInstruments();
  const timeframes = useAnalysedTimeframes();
  const agents = useAgents();
  const field = "mt-1 block min-h-9 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-action focus:outline-none";
  const active = FILTER_KEYS.filter((k) => (filters as Record<string, unknown>)[k]);
  return (
    <Card padded={false}>
      <form className="grid grid-cols-2 gap-3 p-3 sm:p-4 md:grid-cols-4 xl:grid-cols-8" onSubmit={(e) => e.preventDefault()} aria-label={t("Signal filters")}>
        <label className="text-xs font-medium text-ink-3">{t("Instrument")}
          <select className={field} value={filters.instrument ?? ""} onChange={(e) => onChange("instrument", e.target.value)}>
            <option value="">{t("All")}</option>
            {(instruments.data ?? []).map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
        </label>
        <label className="text-xs font-medium text-ink-3">{t("Timeframe")}
          <select className={field} value={filters.timeframe ?? ""} onChange={(e) => onChange("timeframe", e.target.value)}>
            <option value="">{t("All")}</option>
            {(timeframes.data ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <label className="text-xs font-medium text-ink-3">{t("Agent")}
          <select className={field} value={filters.agent ?? ""} onChange={(e) => onChange("agent", e.target.value)}>
            <option value="">{t("All")}</option>
            {(agents.data ?? []).filter((a) => a.role === "research").map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}
          </select>
        </label>
        <label className="text-xs font-medium text-ink-3">{t("Outcome")}
          <select className={field} value={filters.outcome ?? ""} onChange={(e) => onChange("outcome", e.target.value)}>
            <option value="">{t("All")}</option><option value="BUY">BUY</option><option value="SELL">SELL</option><option value="HOLD">HOLD</option>
          </select>
        </label>
        <label className="text-xs font-medium text-ink-3">{t("Risk")}
          <select className={field} value={filters.risk ?? ""} onChange={(e) => onChange("risk", e.target.value)}>
            <option value="">{t("All")}</option><option value="approved">{t("Pre-approved")}</option><option value="rejected">{t("Rejected")}</option><option value="not_applicable">{t("N/A (hold)")}</option>
          </select>
        </label>
        <label className="text-xs font-medium text-ink-3">{t("From (UTC)")}
          <input type="date" className={field} value={filters.date_from ?? ""} onChange={(e) => onChange("date_from", e.target.value)} />
        </label>
        <label className="text-xs font-medium text-ink-3">{t("To (UTC)")}
          <input type="date" className={field} value={filters.date_to ?? ""} onChange={(e) => onChange("date_to", e.target.value)} />
        </label>
        <div className="flex items-end">
          <button type="button" onClick={onReset} className="min-h-9 w-full rounded-md border border-line px-2 py-1.5 text-sm text-ink-2 hover:bg-surface-2"><T>Reset filters</T></button>
        </div>
      </form>
      <div className="flex flex-wrap items-center gap-1.5 border-t border-line px-3 py-2 text-xs text-ink-3 sm:px-4">
        <span>{t(active.length ? "Active filters" : "No filters: all signals")}</span>
        {active.map((k) => (
          <span key={k} className="inline-flex items-center gap-1 rounded-md bg-surface-2 py-0.5 pl-2 pr-0.5 text-ink-2">
            {t(FILTER_LABELS[k]!)}: {String((filters as Record<string, unknown>)[k])}
            <button type="button" onClick={() => onChange(k, "")} aria-label={t("Remove the {filter} filter", { filter: t(FILTER_LABELS[k]!) })} className="grid size-6 place-items-center rounded hover:bg-line">
              <X className="size-3" aria-hidden />
            </button>
          </span>
        ))}
      </div>
    </Card>
  );
}

const VOTE_COLORS: Record<string, string> = {
  BUY: "bg-emerald-500",
  SELL: "bg-rose-500",
  HOLD: "bg-slate-400",
  failed: "bg-amber-400",
};

export interface Tally {
  BUY: number;
  SELL: number;
  HOLD: number;
  failed: number;
}

export function tallyVotes(signal: SignalView): Tally {
  const tally: Tally = { BUY: 0, SELL: 0, HOLD: 0, failed: 0 };
  for (const agent of signal.agents) tally[agent.action ?? "failed"] += 1;
  return tally;
}

export function VoteBar({ signal, large }: { signal: SignalView; large?: boolean }) {
  const t = useT();
  const tally = tallyVotes(signal);
  const total = Object.values(tally).reduce((a, b) => a + b, 0);
  if (!total) return <span className="text-ink-3">{DASH}</span>;
  const label = Object.entries(tally).filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(" · ");
  return (
    <div className={large ? "space-y-1.5" : "w-28"} title={label} aria-label={t("Votes: {list}", { list: label })}>
      <div className={cx("flex overflow-hidden rounded-full bg-surface-2", large ? "h-3" : "h-2")}>
        {Object.entries(tally).map(([k, n]) => n ? <div key={k} className={VOTE_COLORS[k]} style={{ width: `${(n / total) * 100}%` }} /> : null)}
      </div>
      {large && <div className="flex flex-wrap gap-3 text-[11px] text-ink-3">{Object.entries(tally).map(([k, n]) => <span key={k} className="inline-flex items-center gap-1"><span className={cx("size-2 rounded-full", VOTE_COLORS[k])} />{k === "failed" ? t("failed") : k} {n}</span>)}</div>}
    </div>
  );
}

/** A plain-language account of how the ensemble reached its decision (from recorded values only). */
export function explainFusion(signal: SignalView, t: (text: string, vars?: Vars) => string = (text, vars) => translate("en", text, vars)): string {
  const tally = tallyVotes(signal);
  const voted = tally.BUY + tally.SELL + tally.HOLD;
  const parts: string[] = [];
  parts.push(t("{voted} of {n} agent(s) answered ({buy} BUY, {sell} SELL, {hold} HOLD{failed}).", {
    voted, n: signal.agents.length, buy: tally.BUY, sell: tally.SELL, hold: tally.HOLD,
    failed: tally.failed ? t(", {n} failed", { n: tally.failed }) : "",
  }));
  const fusion = signal.fusion;
  if (fusion) {
    const agreement = fusion.agreement_ratio !== null ? formatPercent(fusion.agreement_ratio) : null;
    const confidence = fusion.average_confidence !== null ? formatPercent(fusion.average_confidence) : null;
    parts.push(agreement !== null && confidence !== null
      ? t("Fusion decided {action} with {agreement} agreement and {confidence} average confidence.", { action: fusion.action, agreement, confidence })
      : agreement !== null
        ? t("Fusion decided {action} with {agreement} agreement.", { action: fusion.action, agreement })
        : confidence !== null
          ? t("Fusion decided {action} and {confidence} average confidence.", { action: fusion.action, confidence })
          : t("Fusion decided {action}.", { action: fusion.action }));
    if (fusion.regime_ok === false) parts.push(t("The agents did not agree on the market regime, which forces HOLD."));
    const quorum = fusion.details?.quorum as { ok?: boolean; min_agreeing_agents?: number } | undefined;
    if (quorum?.ok === false) parts.push(t("Quorum not met: a BUY or SELL needs at least {n} agents voting for it, so the ensemble says HOLD.", { n: quorum.min_agreeing_agents ?? 2 }));
  }
  if (signal.risk_outcome === "rejected") {
    parts.push(t("The risk layer turned {from} into {to}: {reasons}.", { from: signal.research_action, to: signal.final_action, reasons: (signal.warnings?.items ?? []).filter((w) => !w.startsWith("execution:")).join(", ") || t("see risk notes") }));
  } else if (signal.risk_outcome === "approved") {
    parts.push(t("The preliminary risk check let the signal through."));
  } else {
    parts.push(t("Nothing to check in the risk layer (HOLD)."));
  }
  const paper = signal.paper_execution;
  if (paper && signal.risk_outcome === "approved") {
    // pending and unknown say only that: without a recorded result nothing is claimed about a position
    parts.push(paper.status === "REJECTED" || paper.status === "NOT_EXECUTED" ? t("No PAPER position was opened: {reason}", { reason: paperReason(paper, t) }) : paperReason(paper, t));
  }
  parts.push(t("Nothing was sent to a broker: broker writes are locked."));
  return parts.join(" ");
}

function Pager({ total, offset, onPage }: { total: number; offset: number; onPage: (offset: number) => void }) {
  const t = useT();
  if (total <= PAGE) return null;
  return (
    <div className="flex items-center justify-between border-t border-line px-4 py-2 text-xs text-ink-3">
      <span>{t("{from}–{to} of {total}", { from: offset + 1, to: Math.min(offset + PAGE, total), total })}</span>
      <div className="flex gap-2">
        <button type="button" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - PAGE))} className="rounded border border-line px-2 py-1 disabled:opacity-40"><T>Previous</T></button>
        <button type="button" disabled={offset + PAGE >= total} onClick={() => onPage(offset + PAGE)} className="rounded border border-line px-2 py-1 disabled:opacity-40"><T>Next</T></button>
      </div>
    </div>
  );
}

function SignalDetail({ signalId, onClose }: { signalId: string; onClose: () => void }) {
  const t = useT();
  const query = useSignal(signalId);
  const signal = query.data;
  return (
    <Drawer
      label="Signal details"
      onClose={onClose}
      title={signal ? <>{t("{instrument} signal", { instrument: signal.instrument })} <ActionBadge action={signal.research_action} />{signal.simulated ? <Badge tone="warn"><T>SIMULATED</T></Badge> : <Badge tone="neutral"><T>REAL AI</T></Badge>}</> : "Signal"}
      subtitle={signal ? <><Timestamp iso={signal.created_at} relative={false} /> · <span className="font-mono">{signal.id}</span></> : undefined}
      actions={signal && <OriginBadge origin={signal.data_origin} />}
    >
      <QueryView query={query}>
        {(signal) => (
          <>
            <section>
              <SectionTitle><T>Decision path</T></SectionTitle>
              {signal.paper_execution ? <PaperPath paper={signal.paper_execution} signal={signal} /> : (
                <div className="grid gap-2 sm:grid-cols-2">
                  <PathStep step={1} title="Fusion" value={<ActionBadge action={signal.research_action} />}
                    detail={t("agreement {agreement} · score {score}", { agreement: formatPercent(signal.fusion?.agreement_ratio), score: formatNumber(signal.fusion?.directional_score) })} />
                  <PathStep step={2} title="Preliminary risk approval" value={<StatusPill state={signal.risk_outcome} label={RISK_STEP[signal.risk_outcome]} />} />
                </div>
              )}
              {signal.risk_outcome === "rejected" && <p className="mt-2 text-xs text-ink-3">{(signal.warnings?.items ?? []).filter((w) => !w.startsWith("execution:")).join(", ")}</p>}
            </section>
            {!signal.simulated && (
              <section>
                <SectionTitle>{t("Chart at signal time")} · {signal.instrument} M15</SectionTitle>
                <div className="rounded-lg border border-line p-2">
                  {signal.data_origin === "market" ? (
                    <CryptoChart symbol={signal.instrument} timeframe="M15" digits={2} height={280} full={false} />
                  ) : (
                    <InstrumentChart instrument={signal.instrument} timeframe="M15" count={400} height={280} initialCount={70} focusT={Date.parse(signal.created_at)} markT={Date.parse(signal.created_at)} showVolume={false} />
                  )}
                </div>
                <p className="mt-1.5 text-[11px] text-ink-3">
                  {signal.data_origin === "market"
                    ? <T>Binance public M15 candles (the latest 200); an older signal has no candle to mark.</T>
                    : <T>The last 400 M15 DEMO bars are loaded; an older signal has no candle to mark.</T>}
                </p>
              </section>
            )}
            <section>
              <SectionTitle><T>Voting and fusion</T></SectionTitle>
              <VoteBar signal={signal} large />
              <p className="mt-3 text-sm leading-relaxed text-ink-2" data-testid="fusion-explanation">{explainFusion(signal, t)}</p>
              <div className="mt-3"><Lifecycle signal={signal} /></div>
            </section>
            <section>
              <SectionTitle><T>Agent votes</T></SectionTitle>
              <div className="overflow-hidden rounded-lg border border-line">
                <DataTable
                  rows={signal.agents}
                  rowKey={(a) => a.id}
                  dense
                  columns={[
                    { key: "a", header: "Agent", cell: (a) => <span className="inline-flex items-center gap-2"><i className="size-2 rounded-sm" style={{ background: agentColor(a.agent_id) }} /><span className="font-mono text-xs text-ink">{a.agent_id}</span></span> },
                    { key: "v", header: "Vote", cell: (a) => (a.action ? <ActionBadge action={a.action} /> : <StatusPill state={a.status} />) },
                    { key: "c", header: "Confidence", cell: (a) => <ConfidenceBar value={a.confidence} basis={a.confidence_basis} /> },
                    { key: "p", header: "SL / TP pips", align: "right", cell: (a) => <span className="num">{a.stop_loss_pips === null ? DASH : `${a.stop_loss_pips} / ${a.take_profit_pips ?? DASH}`}</span> },
                    { key: "l", header: "Latency", align: "right", cell: (a) => <span className="num">{a.latency_ms === null ? DASH : `${(a.latency_ms / 1000).toFixed(1)}s`}</span> },
                  ]}
                />
              </div>
            </section>
            <section>
              <SectionTitle><T>Reasons and warnings</T></SectionTitle>
              {signal.warnings?.items?.length ? (
                <ul className="mb-3 flex flex-wrap gap-1.5 text-sm">
                  {signal.warnings.items.map((w) => <li key={w}><Badge tone="warn">{w}</Badge></li>)}
                </ul>
              ) : (
                <p className="mb-3 text-sm text-ink-3"><T>No risk notes or warnings recorded.</T></p>
              )}
              <div className="space-y-2">
                {signal.agents.map((a) => (
                  <div key={a.id} className="rounded-md bg-surface-2 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2"><span className="font-mono text-ink">{a.agent_id}</span>{a.action ? <ActionBadge action={a.action} /> : <StatusPill state={a.status} />}</div>
                    <p className="mt-1 leading-relaxed text-ink-2">{a.error ?? a.rationale ?? DASH}</p>
                  </div>
                ))}
              </div>
            </section>
            <TechDetails summary="Technical details · provenance">
              <KeyValue items={[
                ["Signal id", <span key="i" className="font-mono text-xs">{signal.id}</span>],
                ["Run", <Link key="r" to={`/runs/${signal.run_id}`} className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Open analysis run →</T></Link>],
                ["Confidence", <ConfidenceBar key="c" value={signal.confidence} />],
                ["Trading dept.", titleCase(signal.trading_decision)],
                ["Broker execution", titleCase(signal.execution_status ?? "not executed")],
                ["Data origin", <OriginBadge key="o" origin={signal.data_origin} />],
              ]} />
            </TechDetails>
            <Notice tone="info" title="Analysis only — not an execution permission"><T>Broker writes are locked in code. A pre-approved signal can at most open a PAPER position, after the final entry check.</T></Notice>
          </>
        )}
      </QueryView>
    </Drawer>
  );
}

/** The stages the analysis itself records. The PAPER result is not one of them: it has its own step. */
const LIFECYCLE: Record<string, string> = { risk: "Risk (preliminary)", execution: "Broker execution" };

export function Lifecycle({ signal }: { signal: SignalView }) {
  const t = useT();
  const stages = signal.lifecycle?.stages ?? [];
  if (!stages.length) return <p className="text-sm text-ink-3"><T>No lifecycle recorded.</T></p>;
  return (
    <ol className="space-y-2" aria-label={t("Signal lifecycle")}>
      {stages.map((stage) => {
        const bad = ["rejected", "reject", "refused", "invalid", "error", "blocked"].includes(stage.status);
        const done = !bad && !["not_executed", "not_recorded", "skip", "not_applicable"].includes(stage.status);
        const Icon = bad ? XCircle : done ? CheckCircle2 : Circle;
        return (
          <li key={stage.stage} className="flex gap-2 text-sm">
            <Icon className={cx("mt-0.5 size-4 shrink-0", bad ? "text-rose-500" : done ? "text-emerald-500" : "text-ink-3")} aria-hidden />
            <div>
              <div className="text-ink"><span className="font-medium">{t(LIFECYCLE[stage.stage] ?? titleCase(stage.stage))}</span> · <span className="text-ink-2">{t((stage.stage === "risk" && RISK_STEP[stage.status]) || titleCase(stage.status))}</span></div>
              {stage.detail && <div className="text-xs text-ink-3">{stage.detail}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function FusionHistory({ instrument }: { instrument?: string }) {
  const fusion = useFusion(instrument);
  return (
    <Card title="Fusion decisions" subtitle="Ensemble voting results (before the risk layer)" padded={false}>
      <QueryView query={fusion}>
        {(rows) => (
          <DataTable
            rows={rows}
            rowKey={(f) => f.id}
            dense
            empty={<EmptyState title="No fusion decisions recorded" />}
            columns={[
              { key: "when", header: "Time", cell: (f) => <Timestamp iso={f.created_at} /> },
              { key: "instrument", header: "Instrument", cell: (f) => f.instrument },
              { key: "action", header: "Action", cell: (f) => <ActionBadge action={f.action} /> },
              { key: "agreement", header: "Agreement", align: "right", cell: (f) => <span className="num">{formatPercent(f.agreement_ratio)}</span> },
              { key: "score", header: "Score", align: "right", cell: (f) => <span className="num">{formatNumber(f.directional_score)}</span> },
              { key: "confidence", header: "Avg confidence", cell: (f) => <ConfidenceBar value={f.average_confidence} /> },
              { key: "regime", header: "Regime", cell: (f) => <>{titleCase(f.regime)} {f.regime_ok === false && <Badge tone="warn"><T>no agreement</T></Badge>}</> },
            ]}
          />
        )}
      </QueryView>
    </Card>
  );
}
