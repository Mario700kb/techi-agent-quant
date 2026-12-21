// The overview's top (V3.1): one row of states, then the two PAPER engines side by side, then their latest closes, the price sources and what
// waits for the operator. The engines share nothing: every figure stands in the panel of the ledger it comes from, and no sum crosses them.
import { ExternalLink } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useTradeChart, type ChartPosition, type TradeChartView } from "../api/charts";
import { useBroker, useCryptoHealth, useLiveTicks } from "../api/hooks";
import type { Overview } from "../api/types";
import { formatSigned } from "../lib/format";
import { T, useT, useTr } from "../lib/i18n";
import { statusStyle, type Tone } from "../lib/status";
import { blocksProgress, useOperatorActions } from "../pages/Actions";
import { useServerText } from "../lib/serverText";
import { SCALPING_TERMINAL, sourceName } from "./scalpingOverview";
import { STATUS } from "./scalping";
import { ActionBadge, Badge, Card, cx, DataTable, EmptyState, StatusDot, Timestamp } from "./ui";

export const LINK = "text-[13px] text-ink underline decoration-field underline-offset-2 hover:decoration-ink";
const EVERY_MS = 60_000; // the ledgers move at closes; the live figures of the panels have their own reads
export type Engine = "intraday" | "scalping" | "crypto";
export const EDGE: Record<Engine, string> = { intraday: "border-t-intraday", scalping: "border-t-scalping", crypto: "border-t-field" };
export const SWATCH: Record<Engine, string> = { intraday: "bg-intraday", scalping: "bg-scalping", crypto: "bg-ink-3" };

/** One engine's charts in a window of its own, for a second monitor (V3.1 R1). The same address without the navigation. */
export function OwnWindow({ engine }: { engine: "intraday" | "scalping" }) {
  const t = useT();
  return (
    <a href={`/charts/${engine}?window=1`} target={`techi-${engine}`} className="inline-flex items-center gap-2 text-[13px] text-ink-3 hover:text-ink"
      onClick={(event) => { if (window.open(`/charts/${engine}?window=1`, `techi-${engine}`, "popup,width=1600,height=1000")) event.preventDefault(); }}>
      <ExternalLink className="size-4" aria-hidden />{t("Open in its own window")}
    </a>
  );
}

/** One engine of a choice: its colour is a small swatch, the open one has the stronger border. */
export const engineTab = (active: boolean) =>
  cx("inline-flex h-10 items-center gap-3 rounded-lg border px-4 text-sm font-medium", active ? "border-field bg-surface-2 text-ink" : "border-line text-ink-3 hover:text-ink");

/** An engine's own panel: its colour is only the top edge (identity, never a state). */
export function EnginePanel({ engine, id, title, subtitle, state, actions, children }: { engine: Engine; id: string; title: string; subtitle?: ReactNode; state?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const t = useT();
  return (
    <section aria-labelledby={id} className={cx("min-w-0 rounded-xl border border-t-[3px] border-line bg-surface", EDGE[engine])}>
      <header className="flex min-h-14 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-2">
        <div className="min-w-0">
          <h2 id={id} className="text-[15px] font-semibold text-ink">{t(title)}</h2>
          {subtitle && <p className="flex flex-wrap gap-x-1.5 text-xs text-ink-3">{subtitle}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">{state}{actions}</div>
      </header>
      <div className="space-y-4 p-4">{children}</div>
    </section>
  );
}

export function PanelHeading({ title, note, children }: { title: string; note?: string; children?: ReactNode }) {
  const t = useT();
  return (
    <div className="flex flex-wrap items-baseline gap-x-2">
      <h3 className="text-[13px] font-semibold text-ink">{t(title)}</h3>
      {note && <span className="text-xs text-ink-3">{t(note)}</span>}
      {children && <span className="ml-auto">{children}</span>}
    </div>
  );
}

/** A state in words with its dot: running, stopped, halted, off. */
export function EngineState({ status }: { status: string | undefined }) {
  const t = useT();
  const [tone, label] = STATUS[status ?? ""] ?? (["neutral", "Unknown"] as [Tone, string]);
  return <span className="inline-flex items-center gap-2 text-[13px] text-ink"><StatusDot tone={tone} />{t(label)}</span>;
}

function Tile({ label, tone, value, hint, attention, to }: { label: string; tone?: Tone; value: ReactNode; hint?: ReactNode; attention?: boolean; to: string }) {
  const tr = useTr();
  return (
    <Link to={to} className={cx("min-w-0 rounded-xl border bg-surface p-3 hover:bg-surface-2", attention ? "border-amber-500/70" : "border-line")}>
      <div className="truncate text-xs text-ink-3">{tr(label)}</div>
      <div className={cx("mt-1 flex items-center gap-2 text-[15px] font-semibold", attention ? "text-amber-400" : "text-ink")}>{tone && <StatusDot tone={tone} />}<span className="num truncate">{tr(value)}</span></div>
      {hint && <div className="mt-1 truncate text-xs text-ink-3" title={typeof hint === "string" ? hint : undefined}>{tr(hint)}</div>}
    </Link>
  );
}

/** The first thing to read: both engines, both terminals, the open positions of each, the analysts and what waits for the operator. */
export function StatusTiles({ data }: { data: Overview }) {
  const t = useT();
  const intraday = useTradeChart("intraday", EVERY_MS);
  const scalping = useTradeChart("scalping", EVERY_MS);
  const quotes = useLiveTicks(EVERY_MS, SCALPING_TERMINAL);
  const actions = useOperatorActions();
  const engine = (view: TradeChartView | undefined): [Tone, string] => STATUS[view?.status ?? ""] ?? ["neutral", "Unknown"];
  const open = (view: TradeChartView | undefined) => (view ? String(view.positions.filter((p) => p.status === "open").length) : "—");
  const primary = statusStyle(data.broker.state), second = quotes.data ? statusStyle(quotes.data.state) : null;
  const waiting = (actions.data?.actions ?? []).filter(blocksProgress).length;
  const { ok, enabled } = data.agents;
  const [iTone, iState] = engine(intraday.data), [sTone, sState] = engine(scalping.data);
  return (
    <section aria-label={t("System status")} className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-7">
      <Tile label="Intraday engine" tone={iTone} value={iState} hint="AI → Fusion → risk → PAPER" to="/charts/intraday" />
      <Tile label="Scalping engine" tone={sTone} value={sState} hint="rule-based, no AI" to="/charts/scalping" />
      <Tile label="Terminal · Intraday" tone={primary.tone} value={t(primary.label)} hint={data.broker.account ? `${data.broker.account.server ?? ""} · ${data.broker.account.login_masked ?? ""}` : "no account data"} to="/terminals" />
      <Tile label="Terminal · Scalping" tone={second?.tone ?? "neutral"} value={second ? t(second.label) : "Unknown"} hint={quotes.data?.source ? `${quotes.data.source.broker_server ?? ""} · ${quotes.data.source.account_login_masked ?? ""}` : "no account data"} to="/terminals" />
      <Tile label="Open PAPER positions" value={`${open(intraday.data)} · ${open(scalping.data)}`} hint="Intraday · Scalping, never added up" to="/trading" />
      <Tile label="AI agents" tone={enabled > 0 && ok >= enabled ? "ok" : enabled > 0 ? "warn" : "neutral"} value={`${ok}/${enabled} OK`}
        hint={t("{failing} failing · {unavailable} unavailable · {never} never run · {disabled} disabled", { failing: data.agents.failing, unavailable: data.agents.unavailable, never: data.agents.never_run, disabled: data.agents.disabled })} to="/agents" />
      <Tile label="Operator decision" tone={waiting ? "warn" : actions.data ? "ok" : "neutral"} attention={waiting > 0} value={actions.data ? (waiting ? "Needed" : "None needed") : "Unknown"} hint={waiting ? t("{n} open", { n: waiting }) : undefined} to="/actions" />
    </section>
  );
}

const EVIDENCE: Record<string, [string, string]> = {
  reliable: ["Reliable", "bg-emerald-500"], recorded: ["Recorded", "bg-ink-3"], inconclusive: ["Inconclusive", "border-2 border-amber-400"],
  administrative: ["Administrative", "rounded-none border border-ink-3"], unknown: ["Unknown", "border border-ink-3"],
};
export function EvidenceMark({ evidence }: { evidence: string | null }) {
  const t = useT();
  const [label, mark] = EVIDENCE[evidence ?? "unknown"] ?? EVIDENCE.unknown!;
  return <span className="inline-flex items-center gap-2 whitespace-nowrap"><i className={cx("size-2.5 rounded-full", mark)} aria-hidden />{t(label)}</span>;
}

/** The last closes of one ledger at a time. */
export function LatestCloses({ className }: { className?: string }) {
  const t = useT();
  const [engine, setEngine] = useState<"intraday" | "scalping">("intraday");
  const views = { intraday: useTradeChart("intraday", EVERY_MS).data, scalping: useTradeChart("scalping", EVERY_MS).data };
  const closed = (key: keyof typeof views) => (views[key]?.positions ?? []).filter((p) => p.status === "closed").sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? ""));
  const rows = closed(engine).slice(0, 6);
  const currency = views[engine]?.currency;
  return (
    <Card title="Latest trading activity" subtitle="Last closes, one ledger at a time" padded={false} className={className}
      actions={<Link to={`/charts/${engine}`} className={LINK}><T>All positions</T></Link>}>
      <div className="flex gap-2 border-b border-line px-4 py-3" role="group" aria-label={t("PAPER portfolio")}>
        {([["intraday", "Intraday"], ["scalping", "Scalping"]] as const).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={engine === key} onClick={() => setEngine(key)}
            className={cx("h-8 rounded-full border px-3 text-[13px]", engine === key ? "border-field bg-surface-2 text-ink" : "border-line text-ink-3 hover:text-ink")}>
            {t(label)}{views[key] && <span className="num"> · {closed(key).length}</span>}
          </button>
        ))}
      </div>
      <DataTable rows={rows} rowKey={(p: ChartPosition) => p.id} empty={<EmptyState title={views[engine] ? "No closed position yet." : "Unknown"} compact />}
        columns={[
          { key: "c", header: "Closed", cell: (p) => <Timestamp iso={p.closed_at} /> },
          { key: "s", header: "Side", cell: (p) => <ActionBadge action={p.side} /> },
          { key: "v", header: "Lots", align: "right", cell: (p) => <span className="num">{p.volume?.toFixed(2) ?? "—"}</span> },
          { key: "e", header: "Evidence", hideBelow: "sm", cell: (p) => <EvidenceMark evidence={p.evidence} /> },
          { key: "p", header: "P&L", align: "right", cell: (p) => <span className={cx("num", (p.net ?? 0) > 0 ? "text-emerald-400" : (p.net ?? 0) < 0 && "text-rose-400")}>{p.net === null ? "—" : `${formatSigned(p.net)}${currency ? ` ${currency}` : ""}`}</span> },
        ]} />
    </Card>
  );
}

/** Each price source with its own state: never one for the other. */
export function SourcesCard({ className }: { className?: string }) {
  const t = useT();
  const broker = useBroker().data;
  const quotes = useLiveTicks(EVERY_MS, SCALPING_TERMINAL).data;
  const crypto = useCryptoHealth(10_000).data;
  const rows: Array<[string, string, string | null, string | null]> = [
    ["MT5 · Intraday", "prices Intraday PAPER", broker?.state ?? null, broker?.checked_at ?? null],
    ["MT5 · Scalping", sourceName(quotes?.source) ?? "prices Scalping PAPER", quotes?.state ?? null, quotes?.ticks.find((x) => x.instrument === "XAUUSD")?.time ?? null],
    ["Binance", "public prices, Crypto PAPER", crypto ? (crypto.enabled ? crypto.state : "disabled") : null, crypto?.last_success_at ?? null],
  ];
  return (
    <Card title="Market data and terminals" subtitle="The state each source reports now" padded={false} className={className} actions={<Link to="/terminals" className={LINK}><T>System</T></Link>}>
      <ul className="divide-y divide-line">
        {rows.map(([name, role, state, at]) => {
          const style = statusStyle(state);
          return (
            <li key={name} className="flex items-center justify-between gap-3 px-4 py-3">
              <span className="min-w-0"><span className="block text-[13px] font-medium text-ink">{name}</span><span className="block truncate text-xs text-ink-3">{t(role)}</span></span>
              <span className="text-right"><span className="inline-flex items-center gap-2 text-[13px] text-ink"><StatusDot tone={style.tone} />{t(state ? style.label : "Unknown")}</span>
                {at && <span className="block text-xs text-ink-3"><Timestamp iso={at} /></span>}</span>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

/** What waits for the operator, from GET /operator/actions: never the blocked or optional entries. */
export function OperatorCard({ className }: { className?: string }) {
  const t = useT();
  const st = useServerText();
  const q = useOperatorActions();
  const open = (q.data?.actions ?? []).filter(blocksProgress);
  return (
    <Card title="Operator actions" subtitle={q.data ? t("{n} open, by urgency", { n: open.length }) : undefined} padded={false} className={className} actions={<Link to="/actions" className={LINK}>{t("All operator actions ({n})", { n: q.data?.count ?? open.length })}</Link>}>
      {open.length === 0 ? <EmptyState title={q.data ? "Nothing waits for you" : "Unknown"} compact /> : (
        <ul className="divide-y divide-line" data-testid="overview-actions">
          {open.slice(0, 5).map((a) => (
            <li key={a.id} className="flex items-center gap-3 px-4 py-3">
              <Badge tone={a.severity === "critical" ? "bad" : a.severity === "warning" ? "warn" : "neutral"}>{t(a.severity === "critical" ? "Critical" : a.severity === "warning" ? "Blocks work" : "Required")}</Badge>
              <Link to={a.link} className="min-w-0 text-[13px] text-ink hover:underline">{st(a.title, a.title_msg)}</Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
