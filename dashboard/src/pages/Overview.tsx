// Overview, as approved in Figma V3.1 (frame "Overview"): seven answers, the two MT5 engines side by side, their latest closes, the price sources,
// what waits for the operator and how far research got. Each figure belongs to the ledger of its panel; nothing is added up across ledgers.
import { type ReactNode } from "react";
import { Link } from "react-router";
import { useTradeChart, type ChartPosition } from "../api/charts";
import { useBroker, useControlState, useCryptoHealth, useEvents, useLiveTicks, useMarket, useOverview, useRisk, useSignalPaper } from "../api/hooks";
import { useScalping } from "../api/scalping";
import type { Overview } from "../api/types";
import { scheduleWaits } from "../components/ControlState";
import { EvidenceMark, LINK } from "../components/enginePanels";
import { DayBars, EquityChart } from "../components/EquityChart";
import { KpiTile } from "../components/kit";
import { Code, sourceState, StateWord, TagRequired, type SourceState } from "../components/kitV31";
import { STATUS } from "../components/scalping";
import { SCALPING_TERMINAL, useScalpingEquity } from "../components/scalpingOverview";
import { ResearchPipeline } from "../components/strategySummary";
import { ToolTable } from "../components/ToolTable";
import { Badge, Card, cx, EmptyState, NoRows, PageHeader, QueryView, StatusDot } from "../components/ui";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { useT, useTr } from "../lib/i18n";
import { useLiveBook } from "../lib/liveBook";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";
import { accountType, shortName, terminalTitle } from "../lib/terminals";
import { useOperatorActions } from "./Actions";

const EVERY_MS = 60_000;
const usd = (v: number | null | undefined) => formatNumber(v, 2);
const signed = (v: number | null | undefined) => <span className={v && v > 0 ? "text-emerald-400" : v && v < 0 ? "text-rose-400" : undefined}>{formatSigned(v)}</span>;

export function OverviewPage() {
  const query = useOverview();
  return (
    <>
      <PageHeader title="Overview" />
      <QueryView query={query}>{(data) => (
        <div className="space-y-4">
          <Tiles data={data} />
          <div className="grid gap-4 2xl:grid-cols-2"><IntradayBook /><ScalpingBook /></div>
          <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-12">
            <LatestActivity className="lg:col-span-2 2xl:col-span-5" />
            <Sources className="2xl:col-span-4" />
            <OperatorList className="2xl:col-span-3" />
          </div>
          <ResearchPipeline compact />
        </div>
      )}</QueryView>
    </>
  );
}

function Tile({ label, tone, value, note, frame, to }: { label: string; tone?: Tone | "closed"; value: ReactNode; note: ReactNode; frame?: "warn" | "bad"; to: string }) {
  const tr = useTr();
  return (
    <Link to={to} className={cx("flex min-w-0 flex-col gap-1 rounded-xl border bg-surface px-4 py-3 hover:bg-surface-2", frame === "bad" ? "border-rose-500/55" : frame === "warn" ? "border-amber-500/50" : "border-line")}>
      <span className="text-xs leading-4 text-ink-3">{tr(label)}</span>
      <span className={cx("flex items-center gap-2 whitespace-nowrap text-[15px] font-semibold leading-5", frame === "warn" ? "text-amber-400" : "text-ink")}>
        {tone === "closed" ? <i className="size-2 shrink-0 rounded-full border-[1.5px] border-dotted border-ink-3" aria-hidden /> : tone && <StatusDot tone={tone} />}<span className="num truncate">{tr(value)}</span>
      </span>
      <span className="truncate text-xs leading-5 text-ink-3" title={typeof note === "string" ? note : undefined}>{tr(note)}</span>
    </Link>
  );
}

/** "Is everything working, and does anything need me?" in seven tiles. */
function Tiles({ data }: { data: Overview }) {
  const t = useT();
  const st = useServerText();
  const intraday = useTradeChart("intraday", EVERY_MS).data;
  const ledger = useSignalPaper();
  const scalping = useScalping(15_000).data;
  const quotes = useLiveTicks(EVERY_MS, SCALPING_TERMINAL).data;
  const control = useControlState();
  const actions = useOperatorActions().data;
  const critical = useEvents({ severity: "critical", limit: 5 }).data;
  const open = (n: number | undefined) => (n === undefined ? DASH : String(n));
  const state = (status: string | undefined): [Tone, string] => STATUS[status ?? ""] ?? ["neutral", "Unknown"];
  const [iTone, iWord] = state(intraday?.status);
  const waits = intraday?.status === "running" ? scheduleWaits(control) : null;
  const [sTone, sWord] = state(scalping?.status);
  const terminal = (id: string, connection: string | null | undefined, login: string | null | undefined, note: string) => {
    const ok = connection === "connected";
    return <Tile label={terminalTitle(t, id, login)} tone={connection ? (ok ? "ok" : "bad") : "neutral"} value={connection ? (ok ? "Connected" : "Disconnected") : "Unknown"} note={note} frame={connection && !ok ? "bad" : undefined} to="/health" />;
  };
  const today = (critical ?? []).filter((e) => e.ts.slice(0, 10) === new Date().toISOString().slice(0, 10));
  const alerts = (data.kill_switch.engaged ? 1 : 0) + today.length + (data.broker.state !== "connected" && data.broker.state !== "not_configured" ? 1 : 0);
  const decision = actions?.actions.find((a) => a.severity === "critical" || a.severity === "warning" || a.severity === "action");
  const xau = quotes?.ticks.find((x) => x.instrument === "XAUUSD");
  return (
    <section aria-label={t("System status")} className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-7">
      <Tile label="Intraday engine" tone={waits ? "warn" : iTone} value={waits ?? iWord} note={intraday?.status_reason ?? "AI → Fusion → risk → PAPER"} frame={iTone === "bad" ? "bad" : waits ? "warn" : undefined} to="/trading/intraday" />
      <Tile label="Scalping engine" tone={sTone} value={sWord} note="rule-based" frame={sTone === "bad" ? "bad" : undefined} to="/trading/scalping" />
      {terminal("primary", data.broker.state === "not_configured" ? null : data.broker.state, data.broker.account?.login_masked, "Intraday prices")}
      {terminal(SCALPING_TERMINAL, quotes?.state, quotes?.source?.account_login_masked, xau?.available ? "live ticks" : "no current quote")}
      <Tile label="Open PAPER positions" value={`${open(ledger.isError ? undefined : ledger.data?.risk?.open_positions ?? ledger.data?.open.length)} · ${open(scalping?.risk.positions)}`} note="Intraday · Scalping · never summed" to="/trading" />
      <Tile label="Critical alerts" tone={critical ? (alerts ? "bad" : "ok") : "neutral"} value={critical ? String(alerts) : DASH} note={data.kill_switch.engaged ? "Global kill switch engaged" : today[0] ? st(today[0].message) : critical ? "none" : "could not be read"} frame={alerts ? "bad" : undefined} to="/health" />
      <Tile label="Operator decision" tone={actions ? (decision ? "warn" : "ok") : "neutral"} value={actions ? (decision ? "Needed" : "None needed") : "Unknown"} note={decision ? st(decision.title, decision.title_msg) : actions ? "nothing waits" : "could not be read"} frame={decision ? "warn" : undefined} to="/actions" />
    </section>
  );
}

function Book({ engine, title, meta, state, tags, kpis, chart, children }: { engine: "intraday" | "scalping"; title: string; meta: string; state: ReactNode; tags?: ReactNode; kpis: ReactNode; chart: ReactNode; children: ReactNode }) {
  const t = useT();
  return (
    <section aria-label={t(title)} className={cx("min-w-0 rounded-xl border border-line bg-surface", engine === "intraday" ? "shadow-[inset_0_3px_0_var(--engine-intraday)]" : "shadow-[inset_0_3px_0_var(--engine-scalping)]")}>
      <header className="flex min-h-14 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-2">
        <div className="min-w-0"><h2 className="text-[15px] font-semibold leading-5 text-ink"><Link to={`/trading/${engine}`}>{t(title)}</Link></h2><p className="text-xs leading-4 text-ink-3">{meta}</p></div>
        <div className="flex flex-wrap items-center gap-2">{tags}{state}</div>
      </header>
      <div className="p-4">
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">{kpis}</div>
        <div className="mb-2 mt-4 flex flex-wrap items-center gap-2">
          <b className="text-[13px] font-semibold text-ink">{t("Equity & drawdown")}</b><span className="text-xs text-ink-3">{t(engine === "intraday" ? "PAPER · Intraday ledger" : "PAPER · Scalping virtual account")}</span>
          <Link to={`/trading/${engine}?tab=performance`} className={cx(LINK, "ml-auto")}>{t("Performance")}</Link>
        </div>
        {chart}
        <div className="mt-3">{children}</div>
      </div>
    </section>
  );
}

function IntradayBook() {
  const t = useT();
  const paper = useSignalPaper().data;
  const limits = useRisk().data?.limits;
  const quotes = useLiveTicks().data;
  const book = useLiveBook(paper, quotes);
  const r = paper?.risk;
  const max = limits?.account_level?.max_concurrent_positions, lossLimit = limits?.daily_level?.daily_loss_limit;
  const worst = r && r.pnl_today_fraction !== null && r.open_risk_fraction !== null ? Math.max(0, r.open_risk_fraction - r.pnl_today_fraction) * 100 : null;
  const xau = quotes?.ticks.find((x) => x.instrument === "XAUUSD");
  const source = [t("AI signals → Fusion → risk → PAPER"), `${t("price source")} ${terminalTitle(t, "primary", quotes?.source?.account_login_masked)}`, accountType(quotes?.source?.account_type)].filter(Boolean).join(" · ");
  return (
    <Book engine="intraday" title="Intraday PAPER" meta={source} state={<StateWord state={sourceState(quotes?.state, xau?.freshness)} />}
      kpis={<>
        <KpiTile label="Equity" value={usd(book?.equity)} unit="USD" hint={paper ? t("start {v}", { v: usd(paper.initial_balance) }) : undefined} />
        <KpiTile label="P&L today" value={r ? signed(r.pnl_today) : DASH} unit="USD" hint={book ? t("realized · open {v}", { v: formatSigned(book.open) }) : undefined} />
        <KpiTile label="Open positions" value={r ? String(r.open_positions) : DASH} hint={typeof max === "number" ? t("of {n} allowed", { n: max }) : undefined} />
        <KpiTile label="Daily loss used" value={worst === null ? DASH : formatNumber(worst, 2)} unit="%" hint={typeof lossLimit === "number" ? t("worst case at stops · limit {v}", { v: formatPercent(lossLimit, 2) }) : undefined} />
      </>}
      chart={book && book.curve.length >= 2 ? <EquityChart points={book.curve} marks={paper?.equity_marks ?? []} baseline={paper!.initial_balance} first="1M" height={112} /> : <NoCurve />}>
      <DayTitle title="Realized P&L per day" note="USD, last 14 trading days" />
      <DayBars label={t("Realized P&L per day")} closes={paper?.equity_marks ?? []} />
    </Book>
  );
}

function ScalpingBook() {
  const t = useT();
  const query = useScalping(15_000);
  const view = query.data;
  const quotes = useLiveTicks(EVERY_MS, SCALPING_TERMINAL).data;
  const { points, marks, closes, read } = useScalpingEquity(view);
  const summed = read.data !== undefined && !read.isError;
  const r = view?.risk;
  const running = view?.status === "running";
  const day = new Date().toISOString().slice(0, 10);
  const today = closes.filter((p) => p.closed_at!.slice(0, 10) === day);
  const sum = (cls: boolean) => today.filter((p) => (p.evidence === "reliable") === cls).reduce((a, p) => a + p.net!, 0);
  const known = view?.account.balance != null;
  const own = view?.quote.source;
  const state: SourceState = !view ? "unavailable" : !running ? "idle" : sourceState("connected", view.quote.freshness);
  const meta = [t("Rule-based"), own?.terminal_id && `${t("price source")} ${terminalTitle(t, own.terminal_id, own.account_login_masked)}`, own?.terminal_id === "primary" && `${terminalTitle(t, SCALPING_TERMINAL, quotes?.source?.account_login_masked)} ${t("validates ticks only")}`].filter(Boolean).join(" · ");
  return (
    <Book engine="scalping" title="Scalping Experimental PAPER" meta={meta} state={<StateWord state={state} />} tags={<><Code scalping>EXPERIMENTAL</Code><Code>NOT AI</Code></>}
      kpis={<>
        <KpiTile label="Equity" value={usd(view?.account.equity)} unit="USD" hint={!view ? (query.isError ? "The scalping account could not be read." : undefined) : !known ? "never activated" : t("start {v}", { v: usd(view.account.initial_balance) })} />
        <KpiTile label="P&L today" value={known && summed ? signed(sum(true)) : DASH} unit="USD" hint={known && summed ? t("reliable · {v} not counted", { v: formatSigned(sum(false)) }) : undefined} />
        <KpiTile label="Open positions" value={known && r ? String(r.positions) : DASH} hint={r ? t("of {n} allowed", { n: r.max_positions }) : undefined} />
        <KpiTile label="Daily loss used" value={known && r?.day_loss != null && r.day_baseline ? formatNumber((r.day_loss / r.day_baseline) * 100, 2) : DASH} unit="%" hint={r?.breaker_at ? "daily breaker tripped" : r?.day_limit && r.day_baseline ? t("baseline − equity · limit {v}", { v: formatPercent(r.day_limit / r.day_baseline, 2) }) : undefined} />
      </>}
      chart={points.length >= 2 ? <EquityChart points={points} marks={marks} baseline={view!.account.initial_balance} height={112} /> : <NoCurve />}>
      <DayTitle title="Reliable P&L per day" note="USD, inconclusive results excluded" />
      <DayBars label={t("Reliable P&L per day")} closes={closes.filter((p) => p.evidence === "reliable").map((p) => ({ ts: p.closed_at!, profit: p.net! }))} />
    </Book>
  );
}

const DayTitle = ({ title, note }: { title: string; note: string }) => {
  const t = useT();
  return <div className="mb-1 flex flex-wrap items-center gap-2"><b className="text-[13px] font-semibold text-ink">{t(title)}</b><span className="text-xs text-ink-3">{t(note)}</span></div>;
};
const NoCurve = () => <div className="rounded-lg border border-dashed border-line"><EmptyState compact title="Not enough recorded points yet." /></div>;

type Close = ChartPosition & { book: "intraday" | "scalping" };
function LatestActivity({ className }: { className?: string }) {
  const i = useTradeChart("intraday", EVERY_MS), s = useTradeChart("scalping", EVERY_MS);
  const intraday = i.data, scalping = s.data;
  const closed = (book: Close["book"], list: ChartPosition[] | undefined): Close[] => (list ?? []).filter((p) => p.status === "closed").map((p) => ({ ...p, book }));
  const rows = [...closed("intraday", intraday?.positions), ...closed("scalping", scalping?.positions)].sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? ""));
  return (
    <Card title="Latest trading activity" subtitle="Last XAUUSD closes, one book at a time" padded={false} className={className}>
      <ToolTable id="overview-closes" rows={rows} rowKey={(p) => `${p.book}-${p.id}`} pageSize={5} plain empty={<NoRows reads={[i, s]} title="No closed trade yet" />}
        chips={[{ id: "intraday", label: "Intraday", match: (p) => p.book === "intraday" }, { id: "scalping", label: "Scalping", match: (p) => p.book === "scalping" }]}
        columns={[
          { key: "t", header: "Closed UTC", cell: (p) => <span className="num" title={p.closed_at ?? undefined}>{closedAt(p.closed_at)}</span> },
          { key: "side", header: "Side", cell: (p) => p.side },
          { key: "size", header: "Size", align: "right", cell: (p) => <span className="num font-medium text-ink">{formatNumber(p.volume, 2)}</span> },
          { key: "ev", header: "Evidence", cell: (p) => <EvidenceMark evidence={p.evidence} /> },
          { key: "pnl", header: "P&L USD", align: "right", cell: (p) => <span className={cx("num font-medium", p.evidence !== "reliable" && p.evidence !== "recorded" ? "text-ink-3" : (p.net ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400")}>{formatSigned(p.net)}</span> },
        ]} />
    </Card>
  );
}
/** "19 Dec", in the page's language. */
export const dayName = (iso: string) => new Date(iso).toLocaleDateString(document.documentElement.lang === "sq" ? "sq-AL" : "en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
/** "18:12:40" today, "19 Dec 14:02" before; UTC, the month in the page's language. */
export function closedAt(iso: string | null | undefined): string {
  if (!iso) return DASH;
  if (iso.slice(0, 10) === new Date().toISOString().slice(0, 10)) return iso.slice(11, 19);
  return `${dayName(iso)} ${iso.slice(11, 16)}`;
}

function Sources({ className }: { className?: string }) {
  const t = useT();
  const broker = useBroker().data;
  const market = useMarket().data?.instruments.find((q) => q.instrument === "XAUUSD");
  const quotes = useLiveTicks(EVERY_MS, SCALPING_TERMINAL).data;
  const scalping = useScalping(15_000).data;
  const crypto = useCryptoHealth(10_000).data;
  const priced = scalping?.quote.source?.terminal_id;
  const rows: Array<[string, string, SourceState]> = [
    [shortName("primary", broker?.account?.login_masked), priced === "primary" ? "Intraday + Scalping P1 prices" : "Intraday prices", sourceState(broker?.state, market?.freshness)],
    [shortName(SCALPING_TERMINAL, quotes?.source?.account_login_masked), priced === SCALPING_TERMINAL ? "Scalping prices" : scalping ? "tick validation only" : "Scalping terminal", sourceState(quotes?.state, quotes?.ticks.find((x) => x.instrument === "XAUUSD")?.freshness)],
    ["Binance", "Crypto PAPER", crypto?.enabled ? sourceState(crypto.state, crypto.state === "connected" ? "fresh" : null) : "idle"],
  ];
  return (
    <Card title="Market data and terminals" subtitle="Availability per hour, last 24 h (UTC)" className={className} actions={<Link to="/health" className={LINK}>{t("System")}</Link>}>
      <div className="grid gap-3">
        {rows.map(([name, use, state]) => (
          <div key={name} className="grid grid-cols-[136px_minmax(0,1fr)_auto] items-center gap-3">
            <div className="min-w-0"><b className="font-medium text-ink">{name}</b><div className="truncate text-[11px] leading-[14px] text-ink-3">{t(use)}</div></div>
            {/* the hours are not recorded by the server yet: an empty strip, never a guess */}
            <div className="grid grid-cols-[repeat(24,1fr)] gap-0.5" role="img" aria-label={t("The hourly availability is not recorded yet")} title={t("The hourly availability is not recorded yet")}>
              {Array.from({ length: 24 }, (_, i) => <i key={i} className="h-4 rounded-sm bg-surface-2" />)}
            </div>
            <StateWord state={state} />
          </div>
        ))}
      </div>
    </Card>
  );
}

function OperatorList({ className }: { className?: string }) {
  const t = useT();
  const st = useServerText();
  const query = useOperatorActions();
  const rows = (query.data?.actions ?? []).filter((a) => a.severity !== "blocked");
  const waiting = rows.filter((a) => a.severity !== "info");
  return (
    <Card title="Operator actions" subtitle={query.data ? t("{n} open, by urgency", { n: waiting.length }) : undefined} padded={false} className={className} actions={<Link to="/actions" className={LINK}>{t("All")}</Link>}>
      {waiting.length === 0 ? <EmptyState compact title={query.data ? "Nothing waits for you" : "Unknown"} /> : (
        <ul className="divide-y divide-line" data-testid="overview-actions">
          {waiting.slice(0, 4).map((a) => (
            <li key={a.id} className="grid grid-cols-[104px_1fr] items-center gap-3 px-4 py-3">
              <span>{a.severity === "action" ? <TagRequired>{t("Required")}</TagRequired> : <Badge tone={a.severity === "critical" ? "bad" : "warn"}>{t("Blocks work")}</Badge>}</span>
              <Link to={a.link} className="min-w-0 text-[13px] font-medium text-ink hover:underline">{st(a.title, a.title_msg)}</Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
