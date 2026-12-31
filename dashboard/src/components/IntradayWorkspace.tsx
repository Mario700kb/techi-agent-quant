// Intraday PAPER: AI signals, Fusion, risk, PAPER. It reads the primary terminal and the Intraday ledger only.
import { useState } from "react";
import { Link } from "react-router";
import { useTradeChart, type ChartPosition } from "../api/charts";
import { useBars, useBroker, useControlState, useLiveTicks, useMarket, useRisk, useSignalPaper, useSignals } from "../api/hooks";
import type { SignalView } from "../api/types";
import { closedAt } from "../pages/Overview";
import { DASH, formatNumber, formatPrice, formatSigned } from "../lib/format";
import { useT, type Vars } from "../lib/i18n";
import { liveProfit, useLiveBook } from "../lib/liveBook";
import { accountType, shortName, terminalTitle, masked } from "../lib/terminals";
import { useSearchParam } from "./factory/Tabs";
import { BrokerCard, DealsCard, InstrumentsCard, PaperCard, SignalPaperCard, PositionsCard, QuoteHistory, ServerTimeNotice, SpecsCard } from "./brokerDemo";
import { scheduleWaits } from "./ControlState";
import { quoteAge, tickAgeText } from "./market";
import { ColumnChart } from "./Columns";
import { EvidenceMark, LINK } from "./enginePanels";
import { EquityChart } from "./EquityChart";
import { TradeIntelligence } from "./fusion2";
import { IntradayStops, useIntradayHalt } from "./intradayStop";
import { KpiTile, Meter, TechDetails } from "./kit";
import { MarketContext } from "./MarketContext";
import { MarketState } from "./marketState";
import { Facts, Pairs, Seg, sourceState, StateWord, SumRow, TabCard } from "./kitV31";
import { RISK_STEP } from "./paperExecution";
import { REASON, useCode } from "./scalping";
import { ToolTable } from "./ToolTable";
import { ChartCard, ChartNotices, EngineHead, OpenMini, useWorkspaceChart, XAUUSD } from "./workspace";
import { Card, cx, DataTable, EmptyState, Notice, NoRows, Timestamp } from "./ui";

const TFS = ["M5", "M15", "M30", "H1", "H4", "D1"].map((x) => [x, x] as const);
const TF_KEY = "techi.charts.intraday.timeframe";
const num = (v: unknown) => (typeof v === "number" ? v : null);
const usd = (v: number | null | undefined) => formatNumber(v, 2);
const pct = (v: number) => `${(v * 100).toFixed(2)}\u00a0%`;
const tone = (v: number | null | undefined) => (v && v > 0 ? "text-emerald-400" : v && v < 0 ? "text-rose-400" : undefined);
const TABS = ["positions", "history", "decisions", "performance", "demo"] as const;
type Tab = (typeof TABS)[number];

/** "BUY 3 · abstain 1" */
export function votes(s: SignalView, t: (x: string, v?: Vars) => string): string {
  const n = (a: string | null) => s.agents.filter((x) => x.action === a).length;
  return [n("BUY") && `BUY ${n("BUY")}`, n("SELL") && `SELL ${n("SELL")}`, n("HOLD") && `HOLD ${n("HOLD")}`, n(null) && t("abstain {n}", { n: n(null) })].filter(Boolean).join(" · ") || DASH;
}
export const fusionText = (s: SignalView, t: (x: string, v?: Vars) => string) => (s.fusion?.directional_score == null ? s.research_action : t("{action} · score {n}", { action: s.research_action, n: formatSigned(s.fusion.directional_score) }));
const RISK_TONE: Record<string, string> = { approved: "text-emerald-400", rejected: "text-rose-400" };
export function RiskWord({ s }: { s: SignalView }) {
  const t = useT();
  const note = s.risk_outcome === "rejected" ? s.warnings?.items?.[0] : null;
  return <span className={RISK_TONE[s.risk_outcome] ?? "text-ink-3"} title={note ?? undefined}>{t(s.risk_outcome === "not_applicable" ? "not evaluated" : RISK_STEP[s.risk_outcome] ?? s.risk_outcome)}</span>;
}
export const outcomeText = (s: SignalView, t: (x: string, v?: Vars) => string) => (s.paper_execution ? t(s.paper_execution.status.replace("_", " ")) : DASH);

export function IntradayWorkspace() {
  const t = useT();
  const [timeframe, setTf] = useState(() => { try { const x = window.localStorage.getItem(TF_KEY); return TFS.some(([k]) => k === x) ? x! : "M15"; } catch { return "M15"; } });
  const setTimeframe = (x: string) => { setTf(x); try { window.localStorage.setItem(TF_KEY, x); } catch { /* private mode: this page only */ } };
  const [picked, setPicked] = useState(XAUUSD);
  const [show, setShow] = useState({ ema: false, ai: false, lv: true });
  const [raw, setTab] = useSearchParam("tab");
  const tab: Tab = TABS.find((x) => x === raw) ?? "positions";
  const view = useTradeChart("intraday");
  const ledger = useSignalPaper();
  const paper = ledger.data;
  const limits = useRisk().data?.limits;
  const market = useMarket().data;
  const broker = useBroker().data;
  const control = useControlState();
  const halt = useIntradayHalt(view);
  const c = useWorkspaceChart(view, { portfolio: "intraday", instrument: picked, shown: "primary", timeframe, ema50: show.ema, signals: show.ai, levels: show.lv });
  const quotes = useLiveTicks(1000, "primary").data;
  const book = useLiveBook(paper, quotes);
  const r = paper?.risk;
  const acc = limits?.account_level, daily = limits?.daily_level;
  const lossLimit = num(daily?.daily_loss_limit), openLimit = num(acc?.max_open_risk), max = num(acc?.max_concurrent_positions);
  const worst = r && r.pnl_today_fraction !== null && r.open_risk_fraction !== null ? Math.max(0, r.open_risk_fraction - r.pnl_today_fraction) : null;
  const xau = market?.instruments.find((q) => q.instrument === XAUUSD);
  const login = quotes?.source?.account_login_masked ?? broker?.account?.login_masked;
  const seconds = quoteAge(quotes?.ticks.find((x) => x.instrument === XAUUSD));
  const age = seconds === null ? null : tickAgeText(seconds);
  const why = scheduleWaits(control);
  const waits = why && t(why);
  const blocked = worst !== null && lossLimit !== null && worst >= lossLimit;
  const words = halt.words ?? (blocked ? t("New entries blocked: worst-case daily loss at the limit") : waits ?? t(!view.data || !control.data ? "Loading" : xau?.freshness === "market_closed" ? "Idle until the market opens" : "Running"));
  const quoted = (market?.instruments ?? []).filter((q) => q.freshness !== "unavailable"); // below 1600 px the watchlist is this choice
  const clockWrong = Boolean(market?.server_time?.warning) || market?.server_time?.offset_source === "auto_unverified";
  const price = c.tick?.available ? c.tick : null;
  const first = c.candles.find((k) => new Date(k.t).toISOString().slice(0, 10) === new Date().toISOString().slice(0, 10));
  const change = first && price?.bid ? price.bid - first.o : null;
  const spread = price?.bid != null && price.ask != null ? price.ask - price.bid : null;
  return (
    <>
      <EngineHead engine="intraday" title="Intraday PAPER" state={<StateWord state={sourceState(broker?.state, xau?.freshness)} age={age} />} words={<span className={halt.halted || blocked ? "text-rose-400" : undefined}>{words}</span>}
        facts={<Facts items={[
          ["Effective price source", [terminalTitle(t, "primary", login), accountType(quotes?.source?.account_type)].filter(Boolean).join(" · ")],
          ["Account", `${masked(login) ?? DASH} · ${t("PAPER ledger")}`], ["Decision engine", t("AI agents → Fusion → risk")],
          ["Quote age", <span key="a" className="num">{age ?? DASH}</span>],
          ["Market", xau?.market_status ? <MarketState key="m" m={xau.market_status} /> : xau?.freshness === "market_closed" ? <>{t("Closed")}{xau.next_open_at && <> · {t("opens")} <Timestamp iso={xau.next_open_at} /></>}</> : t(xau?.freshness === "fresh" ? "Open" : "Unknown")],
        ]} />}
        controls={<IntradayStops compact />}
        sum={<SumRow items={[
          { label: "Balance", value: usd(paper?.balance), unit: "USD", hint: r ? t("start of day {v}", { v: usd(r.start_balance) }) : undefined },
          { label: "Equity", value: usd(book?.equity), unit: "USD", hint: paper ? t("start {v}", { v: usd(paper.initial_balance) }) : undefined },
          { label: "Realized P&L today", value: r ? <span className={tone(r.pnl_today)}>{formatSigned(r.pnl_today)}</span> : DASH, unit: "USD", hint: book ? t("open P&L {v}", { v: formatSigned(book.open) }) : undefined },
          { label: "Worst-case daily loss", value: worst === null ? DASH : <span className={blocked ? "text-rose-400" : undefined}>{(worst * 100).toFixed(2)}</span>, unit: "%", hint: lossLimit !== null ? t("limit {v}", { v: pct(lossLimit) }) : undefined },
          { label: "Open positions", value: r ? String(r.open_positions) : DASH, hint: max !== null ? t("of {n} allowed · ≤ {m} per symbol", { n: max, m: num(acc?.max_positions_per_symbol) ?? DASH }) : undefined },
        ]} />} />
      {ledger.isError && <Notice tone="warn" title={paper ? "The Intraday ledger could not be read. These are the last known values." : "The Intraday ledger could not be read."} />}
      {clockWrong && <ServerTimeNotice serverTime={market?.server_time} />}
      <ChartNotices c={c} foreignPositions blockers={view.data?.blockers ?? []} />
      <div className="grid items-stretch gap-4 lg:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[240px_minmax(0,1fr)_360px]">
        <Watchlist picked={picked} onPick={setPicked} title={terminalTitle(t, "primary", login)} />
        <ChartCard c={c} engine="intraday" ema50={show.ema} evidence={["recorded", "inconclusive"]}
          title={<>{picked} · {timeframe} <span className="num ml-2">{formatPrice(price?.bid ?? null, picked)}</span> {change !== null && first && <span className={cx("num text-[13px] font-medium", tone(change))}>{formatSigned(change, picked === XAUUSD ? 2 : 5)} ({formatSigned((change / first.o) * 100)} %)</span>}</>}
          meta={t("ask {a} · spread {b} · {terminal}", { a: formatPrice(price?.ask ?? null, picked), b: formatPrice(spread, picked), terminal: terminalTitle(t, "primary", login) })}
          choices={<>{quoted.length > 1 && <span className="2xl:hidden"><Seg label="Instrument" options={quoted.map((q) => [q.instrument, q.instrument] as const)} value={picked} onChange={setPicked} /></span>}<Seg label="Timeframe" options={TFS} value={timeframe} onChange={setTimeframe} />
            <div className="inline-flex h-8 rounded-lg border border-line bg-surface-2 p-0.5 max-sm:h-11" role="group" aria-label={t("Shown on the chart")}>
              {([["ema", "EMA 20/50"], ["ai", "AI signals"], ["lv", "SL/TP"]] as const).map(([k, l]) => <button key={k} type="button" aria-pressed={show[k]} onClick={() => setShow({ ...show, [k]: !show[k] })} className={cx("whitespace-nowrap rounded-md px-3 text-[13px] font-medium", show[k] ? "bg-surface text-ink ring-1 ring-inset ring-line" : "text-ink-3 hover:text-ink")}>{t(l)}</button>)}
            </div></>} />
        <div className="flex min-w-0 flex-col gap-4">
          <OpenMini max={max} read={ledger} rows={(paper?.open ?? []).map((p) => ({ id: p.id, side: p.side, size: p.volume, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, net: liveProfit(p, quotes) ?? p.profit, instrument: p.instrument }))} />
          <DecisionInspector />
          <Card title="Risk" subtitle="limits from configuration (risk_config.yaml)">
            <div className="grid gap-4">
              <Meter label="Worst-case daily loss" used={worst} limit={lossLimit} format={pct} detail={r ? t("realized {a} USD · open risk at stops {b} USD · vs start-of-day balance", { a: formatSigned(r.pnl_today), b: usd(r.open_risk) }) : undefined} />
              <Meter label="Open risk at stops" used={r?.open_risk_fraction} limit={openLimit} format={pct} />
              <Meter label="Open positions" used={r?.open_positions} limit={max} format={(v) => String(v)} />
              <p className="text-xs leading-5 text-ink-3">{t("Risk per trade {a} · ≤ {b} per symbol · ≤ {c} same direction · {quota} · drawdown hard stop {d}", { a: num(limits?.trade_level?.per_trade_risk) === null ? DASH : pct(num(limits?.trade_level?.per_trade_risk)!), b: num(acc?.max_positions_per_symbol) ?? DASH, c: num(acc?.max_same_direction) ?? DASH, quota: !limits ? DASH : num(daily?.max_daily_trades) === null ? t("no daily trade quota") : t("{n} trades a day", { n: num(daily?.max_daily_trades)! }), d: num(acc?.max_drawdown) === null ? DASH : `${Math.round(num(acc?.max_drawdown)! * 100)}\u00a0%` })}</p>
            </div>
          </Card>
        </div>
      </div>
      <TabCard title="Positions and history" meta="Intraday PAPER only" value={tab} onChange={(k) => setTab(k === "positions" ? null : k)}
        tabs={[{ id: "positions", label: "Open positions", count: paper?.open.length ?? null }, { id: "history", label: "Trade history" }, { id: "decisions", label: "Decisions" }, { id: "performance", label: "Performance" }, { id: "demo", label: "Broker DEMO" }]}>
        {tab === "positions" && <OpenTable />}
        {tab === "history" && <HistoryTable read={view} rows={view.data?.positions ?? []} selected={c.selectedId} onSelect={(id) => { setPicked(XAUUSD); c.setSelectedId(id === c.selectedId ? null : id); }} older={c.older} />}
        {tab === "decisions" && <><DecisionTable /><div className="space-y-4 border-t border-line p-4"><TradeIntelligence /></div></>}
        {tab === "performance" && <Performance />}
        {tab === "demo" && (
          <div className="space-y-4 p-4">
            <Notice tone="info" title={t("Broker DEMO account {login}, read only", { login: login ?? "" })}>{t("This is not the PAPER ledger. Only manual DEMO trades of the operator appear here.")}</Notice>
            <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
              <KpiTile label="Balance" value={usd(broker?.account?.balance)} unit={broker?.account?.currency} /><KpiTile label="Equity" value={usd(broker?.account?.equity)} unit={broker?.account?.currency} />
              <KpiTile label="Free margin" value={usd(broker?.account?.margin_free)} unit={broker?.account?.currency} /><KpiTile label="Open DEMO positions" value={<DemoCount />} hint="manual only" />
            </div>
            {!clockWrong && <ServerTimeNotice serverTime={market?.server_time} />}
            <BrokerCard /><div className="grid gap-4 xl:grid-cols-2"><PositionsCard /><DealsCard /></div><InstrumentsCard /><SpecsCard /><QuoteHistory instrument={picked} />
          </div>
        )}
      </TabCard>
    </>
  );
}
const DemoCount = () => { const e = useRisk().data?.exposure; return <>{e?.available ? e.open_positions ?? 0 : DASH}</>; };

function Watchlist({ picked, onPick, title }: { picked: string; onPick: (i: string) => void; title: string }) {
  const t = useT();
  const market = useMarket();
  const ticks = useLiveTicks(1000, "primary").data?.ticks;
  const all = market.data?.instruments ?? [];
  const quoted = all.filter((q) => q.freshness !== "unavailable"), rest = all.length - quoted.length;
  return (
    <Card title="Watchlist" subtitle={title} padded={false} className="hidden self-start 2xl:block">
      <ul className="grid divide-line max-2xl:sm:grid-cols-2 2xl:divide-y">
        {quoted.map((q) => {
          const live = ticks?.find((x) => x.instrument === q.instrument && x.available);
          const bid = live?.bid ?? q.bid, ask = live?.ask ?? q.ask;
          const current = q.freshness === "fresh";
          return (
            <li key={q.instrument}>
              <button type="button" onClick={() => onPick(q.instrument)} aria-pressed={q.instrument === picked} className={cx("grid w-full grid-cols-[1fr_auto] gap-3 px-4 py-3 text-left hover:bg-surface-2", q.instrument === picked && "bg-surface-2")}>
                <span><b className="block text-sm font-bold text-ink">{q.instrument}</b><span className="text-xs text-ink-3">{t("spread")} <span className="num">{formatPrice(bid !== null && ask !== null ? ask - bid : null, q.instrument)}</span></span></span>
                <span className="num text-right"><span className={cx("block text-sm", current ? "text-ink" : "text-ink-3")}>{formatPrice(bid, q.instrument)}</span><span className="text-xs text-ink-3">{current ? <DayChange instrument={q.instrument} bid={bid} /> : q.quote_time ? t("as of {t}", { t: q.quote_time.slice(11, 19) }) : DASH}</span></span>
              </button>
            </li>
          );
        })}
      </ul>
      {market.data && rest > 0 && <p className="border-t border-line px-4 py-3 text-xs leading-5 text-ink-3">{t("{n} symbols have no quotes on this account.", { n: rest })} <Link to="/trading/intraday?tab=demo" className="text-ink underline decoration-field underline-offset-2">{t("Why")}</Link></p>}
      {market.data && all.length === 0 && <EmptyState compact title="No instruments monitored" />}
    </Card>
  );
}

/** Since the first H1 bar of the UTC day, on this terminal. */
function DayChange({ instrument, bid }: { instrument: string; bid: number | null }) {
  const today = new Date().toISOString().slice(0, 10);
  const first = useBars(instrument, "H1", 48, 60_000, "primary").data?.bars.find((b) => b.time.slice(0, 10) === today);
  if (!first || bid === null) return <>{DASH}</>;
  return <>{formatSigned((bid / first.open - 1) * 100)} %</>;
}

const useDecisions = () => {
  const read = useSignals({ instrument: XAUUSD, limit: 100 });
  return { read, rows: (read.data?.items ?? []).filter((s) => !s.simulated) };
};

function DecisionInspector() {
  const t = useT();
  const { read, rows } = useDecisions();
  const s = rows[0];
  const entry = useTradeChart("intraday").data?.positions.find((p) => p.id === s?.paper_execution?.trade_id)?.entry_price ?? null;
  return (
    <Card title="Decision inspector" subtitle={s ? t("{i} · {t} UTC · latest cycle", { i: s.instrument, t: s.created_at.slice(11, 16) }) : undefined} actions={s && <Link to={`/signals/${s.id}`} className={LINK}>{t("Explain")}</Link>}>
      {s ? <Pairs items={[
        [`1 · ${t("AI recommendations")}`, votes(s, t)], [`2 · ${t("Fusion decision")}`, fusionText(s, t)], [`3 · ${t("Risk decision")}`, <RiskWord key="r" s={s} />],
        [`4 · ${t("PAPER outcome")}`, <span key="o" title={s.paper_execution?.reason ?? undefined}>{s.paper_execution?.status === "EXECUTED" && entry !== null ? t("EXECUTED at {v}", { v: formatPrice(entry, s.instrument) }) : outcomeText(s, t)}</span>],
      ]} /> : <NoRows reads={[read]} title="No real AI decision yet" />}
    </Card>
  );
}

function DecisionTable() {
  const t = useT();
  const { read, rows } = useDecisions();
  return <ToolTable id="intraday-decisions" rows={rows} rowKey={(s) => s.id} pageSize={6} search={(s) => `${s.instrument} ${s.research_action} ${s.risk_outcome} ${s.paper_execution?.status ?? ""}`} empty={<NoRows reads={[read]} title="No real AI decision yet" />}
    expand={(s) => <ul className="space-y-1 text-[13px]">{s.agents.map((a) => <li key={a.id}><b className="font-medium text-ink">{a.agent_id}</b> · {a.action ?? a.status}{a.confidence !== null && ` · ${formatNumber(a.confidence, 2)}`}{a.rationale && ` · ${a.rationale}`}</li>)}<li><Link to={`/signals/${s.id}`} className={LINK}>{t("Open signal details")}</Link></li></ul>}
    columns={[
      { key: "t", header: "UTC", cell: (s) => <span className="num">{closedAt(s.created_at)}</span> }, { key: "ag", header: "AI agents", cell: (s) => votes(s, t) }, { key: "fu", header: "Fusion", cell: (s) => fusionText(s, t) },
      { key: "rk", header: "Risk", cell: (s) => <RiskWord s={s} /> }, { key: "out", header: "PAPER outcome", cell: (s) => <span title={s.paper_execution?.reason ?? undefined}>{outcomeText(s, t)}</span> },
    ]} />;
}

function OpenTable() {
  const t = useT();
  const ledger = useSignalPaper();
  const paper = ledger.data;
  const quotes = useLiveTicks(1000, "primary").data;
  const next = useControlState().data?.scheduler;
  const px = (v: number | null, i: string) => <span className="num font-medium">{formatPrice(v, i)}</span>;
  return <DataTable rows={paper?.open ?? []} rowKey={(p) => p.id} empty={<NoRows reads={[ledger]} title="No open Intraday position">{next?.last_actual_run_at ? <>{t("Last actual scheduler run")} · <Timestamp iso={next.last_actual_run_at} /></> : undefined}</NoRows>} columns={[
    { key: "sym", header: "Symbol", cell: (p) => p.instrument }, { key: "side", header: "Side", cell: (p) => p.side }, { key: "size", header: "Size", align: "right", cell: (p) => <span className="num font-medium">{p.volume.toFixed(2)}</span> },
    { key: "entry", header: "Entry", align: "right", cell: (p) => px(p.entry_price, p.instrument) }, { key: "sl", header: "SL", align: "right", cell: (p) => px(p.stop_loss, p.instrument) }, { key: "tp", header: "TP", align: "right", cell: (p) => px(p.take_profit, p.instrument) },
    { key: "price", header: "Price", align: "right", cell: (p) => { const q = quotes?.ticks.find((x) => x.instrument === p.instrument && x.available); return px(q ? (p.side === "BUY" ? q.bid : q.ask) : null, p.instrument); } },
    { key: "risk", header: "Loss at stop USD", align: "right", cell: (p) => <span className="num font-medium">{usd(p.risk_money)}</span> },
    { key: "pnl", header: "Open P&L USD", align: "right", cell: (p) => { const v = liveProfit(p, quotes) ?? p.profit; return <span className={cx("num font-medium", tone(v))}>{formatSigned(v)}</span>; } },
    { key: "opened", header: "Opened UTC", cell: (p) => <span className="num">{closedAt(p.opened_at)}</span> },
  ]} />;
}

function HistoryTable({ read, rows, selected, onSelect, older }: { read: { data: unknown; isError: boolean }; rows: ChartPosition[]; selected: string | null; onSelect: (id: string) => void; older: boolean }) {
  const t = useT();
  const code = useCode();
  const closed = rows.filter((p) => p.status === "closed").sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? ""));
  return <>
    {older && <div className="p-4 pb-0"><Notice tone="warn" title="Older than the loaded bars">{t("This position opened before the first loaded bar, so the chart is not moved. A longer timeframe loads more history.")}</Notice></div>}
    <ToolTable id="intraday-history" rows={closed} rowKey={(p) => p.id} pageSize={6} onRowClick={(p) => onSelect(p.id)} selected={selected} search={(p) => `${p.side} ${p.strategy} ${p.close_reason ?? ""} ${p.evidence ?? ""} ${p.closed_at ?? ""}`} empty={<NoRows reads={[read]} title="No closed trade yet" />}
      chips={[{ id: "all", label: "All", match: () => true }, { id: "w", label: "Gains", match: (p) => (p.net ?? 0) > 0 }, { id: "l", label: "Losses", match: (p) => (p.net ?? 0) < 0 }, { id: "inc", label: "Inconclusive", match: (p) => p.evidence === "inconclusive" }]}
      expand={(p) => <span className="text-[13px]">{p.notes.length ? <><b className="font-medium text-ink">{t("Evidence note")}</b> · <span className="font-mono text-xs">{p.notes.join(", ")}</span></> : t("Observed by the engine; no evidence note.")} · SL {formatPrice(p.stop_loss, XAUUSD)} · TP {formatPrice(p.take_profit, XAUUSD)} · {formatSigned(p.net_r)} R · {t("Priced by")} {shortName(p.source.terminal_id ?? "?", p.source.account_login_masked)}</span>}
      columns={[
        { key: "t", header: "Closed UTC", cell: (p) => <span className="num">{closedAt(p.closed_at)}</span> }, { key: "side", header: "Side", cell: (p) => p.side }, { key: "size", header: "Size", align: "right", cell: (p) => <span className="num font-medium">{formatNumber(p.volume, 2)}</span> },
        { key: "entry", header: "Entry", align: "right", cell: (p) => <span className="num font-medium">{formatPrice(p.entry_price, XAUUSD)}</span> }, { key: "exit", header: "Exit", align: "right", cell: (p) => <span className="num font-medium">{formatPrice(p.exit_price, XAUUSD)}</span> },
        { key: "reason", header: "Reason", cell: (p) => code(p.close_reason, REASON) }, { key: "ev", header: "Evidence", cell: (p) => <EvidenceMark evidence={p.evidence} /> },
        { key: "pnl", header: "P&L USD", align: "right", cell: (p) => <span className={cx("num font-medium", tone(p.net))}>{formatSigned(p.net)}</span> },
      ]} />
    <p className="border-t border-line px-4 py-3 text-xs text-ink-3">{t("XAUUSD only, the trades the chart can draw. Every instrument of the ledger is under Performance.")}</p></>;
}

function Performance() {
  const t = useT();
  const paper = useSignalPaper().data;
  const book = useLiveBook(paper, useLiveTicks(1000, "primary").data);
  const marks = paper?.equity_marks ?? [];
  const won = marks.filter((m) => m.profit > 0).reduce((a, m) => a + m.profit, 0), lost = -marks.filter((m) => m.profit < 0).reduce((a, m) => a + m.profit, 0);
  const by = new Map<string, number>();
  for (const m of marks) by.set(m.instrument, (by.get(m.instrument) ?? 0) + m.profit);
  const bars = [...by.entries()].sort((a, b) => b[1] - a[1]);
  return (
    <div className="space-y-4 p-4">
      {book && paper && book.curve.length >= 2 ? <EquityChart points={book.curve} marks={marks} baseline={paper.initial_balance} height={300} advanced /> : <EmptyState compact title="Not enough recorded points yet." />}
      <div className="grid gap-4 2xl:grid-cols-12">
        <div className="2xl:col-span-4">
          <div className="grid grid-cols-2 gap-2">
            <KpiTile label="Closed trades" value={paper ? String(paper.closed_trades) : DASH} hint={marks[0] ? t("since {d}", { d: marks[0].ts.slice(0, 10) }) : undefined} /><KpiTile label="Win rate" value={paper?.win_rate == null ? DASH : formatNumber(paper.win_rate * 100, 1)} unit="%" />
            <KpiTile label="Profit factor" value={lost > 0 ? formatNumber(won / lost, 2) : DASH} /><KpiTile label="Average close" value={marks.length ? formatSigned((won - lost) / marks.length) : DASH} unit="USD" />
          </div>
          <p className="mt-2 text-xs text-ink-3">{t("Computed from recorded PAPER trades only.")}</p>
        </div>
        <div className="2xl:col-span-8">{bars.length > 0 && <ColumnChart signed label={t("P&L by instrument, USD")} bars={bars.map(([label, v]) => ({ label, parts: [{ value: v, fill: v >= 0 ? "ok" : "bad" }] }))} />}<p className="text-xs text-ink-3">{t("P&L by instrument, USD")}</p></div>
      </div>
      <TechDetails lazy summary="Every position of the ledger with its sizing, spread and slippage"><SignalPaperCard /></TechDetails>
      <TechDetails lazy summary="Market context: sessions, scheduled releases, trend, dollar and silver"><MarketContext /></TechDetails>
      <TechDetails lazy summary="Results of the earlier paper loop"><PaperCard /></TechDetails>
    </div>
  );
}
