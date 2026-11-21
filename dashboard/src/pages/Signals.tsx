import { InstrumentChart } from "../components/market";
import { CheckCircle2, Circle, XCircle } from "lucide-react";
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
  Grid,
  KeyValue,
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
  const { signalId } = useParams();
  const [search, setSearch] = useSearchParams();
  const filters = useMemo(() => filtersFromSearch(search), [search]);
  const signals = useSignals(filters);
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
      <PageHeader title="Signals & Fusion" description="Every fused signal, what each agent recommended, what the risk layer decided and how far it went. Phase 1: nothing is executed." />
      <div className="space-y-4">
        <Filters filters={filters} onChange={update} onReset={() => setSearch(new URLSearchParams(), { replace: true })} />
        {signalId && <SignalDetail signalId={signalId} />}
        <Card title="Signal history" subtitle={signals.data ? `${signals.data.total} signal(s)` : undefined} padded={false}>
          <QueryView query={signals}>
            {(page) => (
              <>
                <DataTable
                  rows={page.items}
                  rowKey={(s) => s.id}
                  onRowClick={(s) => navigate(`/signals/${s.id}?${search.toString()}`)}
                  empty={<EmptyState title="No signals match">Signals appear once analysis cycles have been recorded.</EmptyState>}
                  columns={[
                    { key: "when", header: "Time", cell: (s) => <Timestamp iso={s.created_at} /> },
                    { key: "instrument", header: "Instrument", cell: (s) => <span className="font-medium text-ink">{s.instrument}</span> },
                    { key: "votes", header: "Votes", cell: (s) => <VoteBar signal={s} /> },
                    { key: "agents", header: "Agent votes", cell: (s) => <Votes signal={s} />, hideBelow: "lg" },
                    { key: "fusion", header: "Fusion", cell: (s) => <ActionBadge action={s.research_action} /> },
                    { key: "confidence", header: "Confidence", cell: (s) => <ConfidenceBar value={s.confidence} /> },
                    { key: "risk", header: "Risk", cell: (s) => <StatusPill state={s.risk_outcome} /> },
                    { key: "final", header: "Outcome", cell: (s) => <ActionBadge action={s.final_action} /> },
                    { key: "warnings", header: "Warnings", hideBelow: "md", cell: (s) => (s.warnings?.items?.length ? <Badge tone="warn">{s.warnings.items.length}</Badge> : <span className="text-ink-3">{DASH}</span>) },
                    { key: "origin", header: "Origin", cell: (s) => <OriginBadge origin={s.data_origin} />, hideBelow: "sm" },
                  ]}
                />
                <Pager total={page.total} offset={filters.offset ?? 0} onPage={(offset) => { const next = new URLSearchParams(search); next.set("offset", String(offset)); setSearch(next); }} />
              </>
            )}
          </QueryView>
        </Card>
        <FusionHistory instrument={filters.instrument} />
      </div>
    </>
  );
}

function Filters({ filters, onChange, onReset }: { filters: SignalFilters; onChange: (key: string, value: string) => void; onReset: () => void }) {
  const instruments = useAnalysedInstruments();
  const timeframes = useAnalysedTimeframes();
  const agents = useAgents();
  const field = "w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-sky-500 focus:outline-none";
  return (
    <Card>
      <form className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8" onSubmit={(e) => e.preventDefault()} aria-label="Signal filters">
        <label className="text-xs text-ink-3">Instrument
          <select className={field} value={filters.instrument ?? ""} onChange={(e) => onChange("instrument", e.target.value)}>
            <option value="">All</option>
            {(instruments.data ?? []).map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Timeframe
          <select className={field} value={filters.timeframe ?? ""} onChange={(e) => onChange("timeframe", e.target.value)}>
            <option value="">All</option>
            {(timeframes.data ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Agent
          <select className={field} value={filters.agent ?? ""} onChange={(e) => onChange("agent", e.target.value)}>
            <option value="">All</option>
            {(agents.data ?? []).filter((a) => a.role === "research").map((a) => <option key={a.id} value={a.id}>{a.display_name}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Outcome
          <select className={field} value={filters.outcome ?? ""} onChange={(e) => onChange("outcome", e.target.value)}>
            <option value="">All</option><option value="BUY">BUY</option><option value="SELL">SELL</option><option value="HOLD">HOLD</option>
          </select>
        </label>
        <label className="text-xs text-ink-3">Risk
          <select className={field} value={filters.risk ?? ""} onChange={(e) => onChange("risk", e.target.value)}>
            <option value="">All</option><option value="approved">Approved</option><option value="rejected">Rejected</option><option value="not_applicable">N/A (hold)</option>
          </select>
        </label>
        <label className="text-xs text-ink-3">From (UTC)
          <input type="date" className={field} value={filters.date_from ?? ""} onChange={(e) => onChange("date_from", e.target.value)} />
        </label>
        <label className="text-xs text-ink-3">To (UTC)
          <input type="date" className={field} value={filters.date_to ?? ""} onChange={(e) => onChange("date_to", e.target.value)} />
        </label>
        <div className="flex items-end">
          <button type="button" onClick={onReset} className="w-full rounded-md border border-line px-2 py-1.5 text-sm text-ink-2 hover:bg-surface-2">Reset filters</button>
        </div>
      </form>
    </Card>
  );
}

function Votes({ signal }: { signal: SignalView }) {
  const votes = signal.agents.filter((a) => a.action);
  if (!votes.length) return <span className="text-ink-3">{DASH}</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {signal.agents.map((a) => (
        <span key={a.id} className="inline-flex items-center gap-1 rounded bg-surface-2 px-1.5 py-0.5 text-[11px]" title={`${a.agent_id}: ${a.action ?? a.status}`}>
          <span className="font-mono text-ink-3">{a.agent_id}</span>
          {a.action ? <ActionBadge action={a.action} /> : <span className="text-rose-500">{a.status}</span>}
        </span>
      ))}
    </div>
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
  const tally = tallyVotes(signal);
  const total = Object.values(tally).reduce((a, b) => a + b, 0);
  if (!total) return <span className="text-ink-3">{DASH}</span>;
  const label = Object.entries(tally).filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(" · ");
  return (
    <div className={large ? "space-y-1.5" : "w-28"} title={label} aria-label={`Votes: ${label}`}>
      <div className={cx("flex overflow-hidden rounded-full bg-surface-2", large ? "h-3" : "h-2")}>
        {Object.entries(tally).map(([k, n]) => n ? <div key={k} className={VOTE_COLORS[k]} style={{ width: `${(n / total) * 100}%` }} /> : null)}
      </div>
      {large && <div className="flex flex-wrap gap-3 text-[11px] text-ink-3">{Object.entries(tally).map(([k, n]) => <span key={k} className="inline-flex items-center gap-1"><span className={cx("size-2 rounded-full", VOTE_COLORS[k])} />{k} {n}</span>)}</div>}
    </div>
  );
}

/** A plain-language account of how the ensemble reached its decision (from recorded values only). */
export function explainFusion(signal: SignalView): string {
  const tally = tallyVotes(signal);
  const voted = tally.BUY + tally.SELL + tally.HOLD;
  const parts: string[] = [];
  parts.push(`${voted} of ${signal.agents.length} agent(s) answered (${tally.BUY} BUY, ${tally.SELL} SELL, ${tally.HOLD} HOLD${tally.failed ? `, ${tally.failed} failed` : ""}).`);
  const fusion = signal.fusion;
  if (fusion) {
    parts.push(`Fusion decided ${fusion.action}` + (fusion.agreement_ratio !== null ? ` with ${formatPercent(fusion.agreement_ratio)} agreement` : "") +
      (fusion.average_confidence !== null ? ` and ${formatPercent(fusion.average_confidence)} average confidence` : "") + ".");
    if (fusion.regime_ok === false) parts.push("The agents did not agree on the market regime, which forces HOLD.");
    const quorum = fusion.details?.quorum as { ok?: boolean; min_agreeing_agents?: number } | undefined;
    if (quorum?.ok === false) parts.push(`Quorum not met: a BUY or SELL needs at least ${quorum.min_agreeing_agents ?? 2} agents voting for it, so the ensemble says HOLD.`);
  }
  if (signal.risk_outcome === "rejected") {
    parts.push(`The risk layer turned ${signal.research_action} into ${signal.final_action}: ${(signal.warnings?.items ?? []).filter((w) => !w.startsWith("execution:")).join(", ") || "see risk notes"}.`);
  } else if (signal.risk_outcome === "approved") {
    parts.push("The risk layer approved the signal.");
  } else {
    parts.push("Nothing to check in the risk layer (HOLD).");
  }
  parts.push("Nothing was executed: broker writes are locked.");
  return parts.join(" ");
}

function Pager({ total, offset, onPage }: { total: number; offset: number; onPage: (offset: number) => void }) {
  if (total <= PAGE) return null;
  return (
    <div className="flex items-center justify-between border-t border-line px-4 py-2 text-xs text-ink-3">
      <span>{offset + 1}–{Math.min(offset + PAGE, total)} of {total}</span>
      <div className="flex gap-2">
        <button type="button" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - PAGE))} className="rounded border border-line px-2 py-1 disabled:opacity-40">Previous</button>
        <button type="button" disabled={offset + PAGE >= total} onClick={() => onPage(offset + PAGE)} className="rounded border border-line px-2 py-1 disabled:opacity-40">Next</button>
      </div>
    </div>
  );
}

function SignalDetail({ signalId }: { signalId: string }) {
  const query = useSignal(signalId);
  return (
    <QueryView query={query}>
      {(signal) => (
        <div className="space-y-4">
        <Grid className="lg:grid-cols-3">
          <Card title={`${signal.instrument} signal`} subtitle={<Timestamp iso={signal.created_at} relative={false} />} actions={<OriginBadge origin={signal.data_origin} />}>
            <KeyValue
              items={[
                ["Fusion", <ActionBadge key="a" action={signal.research_action} />],
                ["After risk", <ActionBadge key="f" action={signal.final_action} />],
                ["Risk", <StatusPill key="r" state={signal.risk_outcome} />],
                ["Confidence", <ConfidenceBar key="c" value={signal.confidence} />],
                ["Agreement", formatPercent(signal.fusion?.agreement_ratio)],
                ["Directional score", formatNumber(signal.fusion?.directional_score)],
                ["Trading dept.", titleCase(signal.trading_decision)],
                ["Execution", titleCase(signal.execution_status ?? "not executed")],
              ]}
            />
            <Link to={`/runs/${signal.run_id}`} className="mt-3 inline-block text-xs font-medium text-accent hover:underline">Open analysis run →</Link>
          </Card>
          <Card title="Voting and fusion">
            <VoteBar signal={signal} large />
            <p className="mt-3 text-sm leading-relaxed text-ink-2" data-testid="fusion-explanation">{explainFusion(signal)}</p>
            <div className="mt-4"><Lifecycle signal={signal} /></div>
          </Card>
          <Card title="Reasons and warnings">
            {signal.warnings?.items?.length ? (
              <ul className="space-y-1 text-sm">
                {signal.warnings.items.map((w) => <li key={w}><Badge tone="warn">{w}</Badge></li>)}
              </ul>
            ) : (
              <p className="text-sm text-ink-3">No risk notes or warnings recorded.</p>
            )}
            <div className="mt-3 space-y-2">
              {signal.agents.map((a) => (
                <div key={a.id} className="rounded-md bg-surface-2 p-2 text-xs">
                  <div className="flex items-center justify-between"><span className="font-mono">{a.agent_id}</span>{a.action ? <ActionBadge action={a.action} /> : <StatusPill state={a.status} />}</div>
                  <p className="mt-1 text-ink-2">{a.error ?? a.rationale ?? DASH}</p>
                </div>
              ))}
            </div>
          </Card>
        </Grid>
        <Card title={`Chart at signal time · ${signal.instrument} M15`} subtitle="Completed DEMO bars around the decision; the blue line marks this signal" actions={<OriginBadge origin="demo" />}>
          {signal.simulated ? (
            <EmptyState title="Simulated signal" compact>Simulated runs use synthetic data, so no market chart is drawn for them.</EmptyState>
          ) : (
            <>
              <InstrumentChart instrument={signal.instrument} timeframe="M15" count={400} height={320} initialCount={80} focusT={Date.parse(signal.created_at)} markT={Date.parse(signal.created_at)} />
              <p className="mt-2 text-[11px] text-ink-3">The last 400 M15 bars (about four trading days) are loaded; an older signal has no candle to mark.</p>
            </>
          )}
        </Card>
        </div>
      )}
    </QueryView>
  );
}

export function Lifecycle({ signal }: { signal: SignalView }) {
  const stages = signal.lifecycle?.stages ?? [];
  if (!stages.length) return <p className="text-sm text-ink-3">No lifecycle recorded.</p>;
  return (
    <ol className="space-y-2" aria-label="Signal lifecycle">
      {stages.map((stage) => {
        const bad = ["rejected", "reject", "refused", "invalid", "error", "blocked"].includes(stage.status);
        const done = !bad && !["not_executed", "not_recorded", "skip", "not_applicable"].includes(stage.status);
        const Icon = bad ? XCircle : done ? CheckCircle2 : Circle;
        return (
          <li key={stage.stage} className="flex gap-2 text-sm">
            <Icon className={cx("mt-0.5 size-4 shrink-0", bad ? "text-rose-500" : done ? "text-emerald-500" : "text-ink-3")} aria-hidden />
            <div>
              <div className="text-ink"><span className="font-medium">{titleCase(stage.stage)}</span> · <span className="text-ink-2">{titleCase(stage.status)}</span></div>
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
              { key: "regime", header: "Regime", cell: (f) => <>{titleCase(f.regime)} {f.regime_ok === false && <Badge tone="warn">no agreement</Badge>}</> },
            ]}
          />
        )}
      </QueryView>
    </Card>
  );
}
