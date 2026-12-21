// Crypto PAPER: three books of their own in USDT on Binance's public prices. No exchange account, no key, never MT5; stopping it stops nothing else.
import { useState } from "react";
import { useCryptoBars, useCryptoHealth, useCryptoInstruments, useCryptoPaper, useCryptoStrategy, useCryptoTick, useRisk } from "../api/hooks";
import type { CryptoLedger, SignalPaperView } from "../api/types";
import { closedAt } from "../pages/Overview";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { CandleLegend } from "./CandleChart";
import { CryptoChart, CryptoStops, FeedCard, formatCrypto, RulesCard, StrategyCard, tickDigits } from "./crypto";
import { EquityChart } from "./EquityChart";
import { useSearchParam } from "./factory/Tabs";
import { FULL_BOX, FullScreenButton, useFullScreen } from "./FullScreen";
import { Meter } from "./kit";
import { Facts, Seg, StateWord, SumRow, TabCard, sourceState } from "./kitV31";
import { Lines } from "./Lines";
import { tickAgeText } from "./market";
import { REASON, useCode } from "./scalping";
import { ToolTable } from "./ToolTable";
import { EngineHead } from "./workspace";
import { Card, cx, DataTable, EmptyState, Notice, NoRows } from "./ui";

const BOOKS: Array<[CryptoLedger, string, string, string]> = [["binance_rule", "Trend rule", "NOT AI · rule", "var(--ink)"], ["binance_veto", "Rule + AI veto", "rule, AI may veto", "var(--ink-3)"], ["binance_spot", "AI-first", "Fusion", "var(--field)"]];
const TFS = ["M5", "M15", "H1", "H4", "D1"].map((x) => [x, x] as const);
const TABS = ["positions", "history", "performance", "risk", "feed"] as const;
type Tab = (typeof TABS)[number];
const tone = (v: number | null | undefined) => (v && v > 0 ? "text-emerald-400" : v && v < 0 ? "text-rose-400" : undefined);
const num = (v: unknown) => (typeof v === "number" ? v : null);
const pct = (v: number) => `${(v * 100).toFixed(2)}\u00a0%`;

export function CryptoWorkspace() {
  const t = useT();
  const health = useCryptoHealth().data;
  const listed = useCryptoInstruments();
  const instruments = listed.data ?? [];
  const reads = { binance_rule: useCryptoPaper("binance_rule"), binance_veto: useCryptoPaper("binance_veto"), binance_spot: useCryptoPaper("binance_spot") };
  const books: Record<CryptoLedger, SignalPaperView | undefined> = { binance_rule: reads.binance_rule.data, binance_veto: reads.binance_veto.data, binance_spot: reads.binance_spot.data };
  const limits = useRisk().data?.limits;
  const [book, setBook] = useState<CryptoLedger>("binance_rule");
  const [picked, setPicked] = useState<string>();
  const [timeframe, setTimeframe] = useState("H1");
  const [raw, setTab] = useSearchParam("tab");
  const tab: Tab = TABS.find((x) => x === raw) ?? "positions";
  const row = instruments.find((r) => r.symbol === picked) ?? instruments.find((r) => r.freshness.state === "fresh") ?? instruments[0];
  const tick = useCryptoTick(row?.symbol);
  const digits = tickDigits(row?.tick_size);
  const bid = tick?.available ? tick.bid : row?.bid ?? null;
  const p = books[book];
  const [, name, kind] = BOOKS.find(([k]) => k === book)!;
  const equity = p && p.open.every((x) => x.profit !== null) ? p.balance + p.open.reduce((a, x) => a + x.profit!, 0) : null; // a position without a value makes it unknown
  const back = p && equity !== null ? equity / p.initial_balance - 1 : null;
  const exposure = p ? p.open.reduce((a, x) => a + x.volume * (x.last_price ?? x.entry_price), 0) : null;
  const at = tick?.time ?? row?.quote_time;
  const age = at ? Math.max(0, (Date.now() - Date.parse(at)) / 1000) : null;
  const halt = health?.halt;
  const r = p?.risk;
  const worst = r && r.pnl_today_fraction !== null && r.open_risk_fraction !== null ? Math.max(0, r.open_risk_fraction - r.pnl_today_fraction) : null;
  const code = useCode();
  const px = (v: number | null) => <span className="num font-medium">{formatCrypto(v, 2)}</span>;
  return (
    <>
      <EngineHead engine="crypto" title="Crypto PAPER" state={<StateWord state={!health ? "unavailable" : !health.enabled ? "idle" : sourceState(health.state, row?.freshness.state)} />}
        words={<span className={halt?.halted ? "text-rose-400" : undefined}>{t(!health ? "Unknown" : !health.enabled ? "The Binance feed is off" : halt?.halted ? (halt.global ? "Entries refused: global kill switch engaged" : "Halted") : "Running")}</span>}
        facts={<Facts items={[["Price source", `Binance Spot · ${t("public market data")}`], ["Account", t("none · three PAPER books in USDT")], ["Quote age", <span key="a" className="num">{age === null ? DASH : tickAgeText(age)}</span>], ["Scope of stop", t("Crypto only, never MT5")]]} />}
        controls={health ? <CryptoStops health={health} /> : <span />}
        sum={<SumRow items={[
          { label: "Book", value: t(name), hint: kind }, { label: "Equity", value: formatNumber(equity, 2), unit: "USDT", hint: p ? t("start {v}", { v: formatNumber(p.initial_balance, 2) }) : undefined },
          { label: "Return since start", value: back === null ? DASH : <span className={tone(back)}>{formatSigned(back * 100)}</span>, unit: "%", hint: p?.equity_curve?.[0] ? t("since {d}", { d: p.equity_curve[0].ts.slice(0, 10) }) : undefined },
          { label: "Open exposure", value: formatNumber(exposure, 2), unit: "USDT", hint: "notional at the current price" }, { label: "Open positions", value: p ? String(p.open.length) : DASH, hint: p ? t("{n} trades so far", { n: p.closed_trades + p.open.length }) : undefined },
        ]} />}>
        <div className="px-4 pb-3"><Seg label="Book" options={BOOKS.map(([k, l]) => [k, l] as const)} value={book} onChange={setBook} /></div>
      </EngineHead>
      {health && !health.enabled && <Notice tone="info" title="The Binance feed is off"><T>Crypto prices appear here once the operator enables the Binance public market-data feed on the server (MAQ_BINANCE_ENABLED=1). It needs no key and cannot place orders.</T></Notice>}
      {health?.enabled && health.state !== "connected" && <Notice tone={health.state === "error" ? "bad" : "warn"} title={t("Binance feed: {state}", { state: t(health.state.replace("_", " ")) })}>{health.detail}</Notice>}
      {reads[book].isError && <Notice tone="warn" title={p ? "This book could not be read. These are the last known values." : "This book could not be read."} />}
      <div className="grid items-stretch gap-4 lg:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[minmax(0,1fr)_360px]">
        {row ? <Chart symbol={row.symbol} digits={digits} bid={bid} ask={tick?.available ? tick.ask : row.ask} timeframe={timeframe}
          choices={<>{instruments.length > 1 && <Seg label="Crypto instruments" options={instruments.map((x) => [x.symbol, x.symbol] as const)} value={row.symbol} onChange={setPicked} />}<Seg label="Timeframe" options={TFS} value={timeframe} onChange={setTimeframe} /></>} />
          : <Card title="Chart"><NoRows reads={[listed]} title="No crypto instruments configured" /></Card>}
        <div className="flex min-w-0 flex-col gap-4">
          <Card title="Equity, all books" subtitle="USDT, each book from its own ledger">
            <Lines height={220} label={t("Equity, all books")} series={BOOKS.map(([k, l,, color]) => ({ name: t(l), color, dash: k === "binance_spot", points: (books[k]?.equity_curve ?? []).map((x) => ({ t: Date.parse(x.ts), v: x.equity })) }))} />
            <p className="mt-2 text-xs text-ink-3"><T>PAPER results, not a qualification.</T></p>
          </Card>
        </div>
      </div>
      <TabCard title="Positions and history" meta={t("{b} only", { b: t(name) })} value={tab} onChange={(k) => setTab(k === "positions" ? null : k)} tabs={[{ id: "positions", label: "Open positions", count: p?.open.length ?? null }, { id: "history", label: "Trade history" }, { id: "performance", label: "Performance" }, { id: "risk", label: "Risk" }, { id: "feed", label: "Rules and feed" }]}>
        {tab === "positions" && <DataTable rows={p?.open ?? []} rowKey={(x) => x.id} empty={<NoRows reads={[reads[book]]} title="No open position in this book" />} columns={[
          { key: "sym", header: "Symbol", cell: (x) => x.instrument }, { key: "side", header: "Side", cell: (x) => x.side }, { key: "qty", header: "Quantity", align: "right", cell: (x) => <span className="num font-medium">{x.volume}</span> }, { key: "entry", header: "Entry", align: "right", cell: (x) => px(x.entry_price) },
          { key: "sl", header: "SL", align: "right", cell: (x) => px(x.stop_loss) }, { key: "tp", header: "TP", align: "right", cell: (x) => px(x.take_profit) }, { key: "price", header: "Price", align: "right", cell: (x) => px(x.last_price) },
          { key: "pnl", header: "P&L USDT", align: "right", cell: (x) => <span className={cx("num font-medium", tone(x.profit))}>{formatSigned(x.profit)}</span> }, { key: "until", header: "Time limit", cell: (x) => <span className="num">{closedAt(x.expires_at)}</span> },
        ]} />}
        {tab === "history" && <ToolTable id="crypto-history" rows={p?.recent_closed ?? []} rowKey={(x) => x.id} pageSize={6} search={(x) => `${x.instrument} ${x.side} ${x.close_reason ?? ""}`} empty={<NoRows reads={[reads[book]]} title="No closed trade in this book" />} columns={[
          { key: "t", header: "Closed UTC", cell: (x) => <span className="num">{closedAt(x.closed_at)}</span> }, { key: "sym", header: "Symbol", cell: (x) => x.instrument }, { key: "side", header: "Side", cell: (x) => x.side }, { key: "qty", header: "Quantity", align: "right", cell: (x) => <span className="num">{x.volume}</span> },
          { key: "entry", header: "Entry", align: "right", cell: (x) => px(x.entry_price) }, { key: "exit", header: "Exit", align: "right", cell: (x) => px(x.exit_price) }, { key: "reason", header: "Reason", cell: (x) => code(x.close_reason, REASON) },
          { key: "pnl", header: "P&L USDT", align: "right", cell: (x) => <span className={cx("num font-medium", tone(x.profit))}>{formatSigned(x.profit)}</span> },
        ]} />}
        {tab === "performance" && <div className="space-y-4 p-4">{(p?.equity_curve?.length ?? 0) >= 2 ? <EquityChart points={p!.equity_curve!} marks={p!.equity_marks ?? []} baseline={p!.initial_balance} currency="USDT" height={300} advanced /> : <EmptyState compact title="Not enough recorded points yet." />}<StrategyCard /></div>}
        {tab === "risk" && <div className="grid max-w-3xl gap-4 p-4">
          <Meter label="Worst-case daily loss" used={worst} limit={num(limits?.daily_level?.daily_loss_limit)} format={pct} /><Meter label="Open risk at stops" used={r?.open_risk_fraction} limit={num(limits?.account_level?.max_open_risk)} format={pct} />
          <p className="text-xs text-ink-3">{t("Each book has its own {v} USDT PAPER ledger and the risk rules of risk_config.yaml.", { v: formatNumber(p?.initial_balance ?? null, 2) })} {t("Win rate")} {p?.win_rate == null ? DASH : formatPercent(p.win_rate, 1)}.</p>
        </div>}
        {tab === "feed" && <div className="grid gap-4 p-4 xl:grid-cols-2">{row && <RulesCard row={row} />}{health && <FeedCard health={health} />}<div className="xl:col-span-2"><DecisionNotes /></div></div>}
      </TabCard>
    </>
  );
}
function DecisionNotes() {
  const t = useT();
  const s = useCryptoStrategy().data;
  return <p className="text-xs text-ink-3">{t("The daily trend rule opens one here when at least 6 of its 12 rules are long, and closes it when fewer are, or at the stop.")} {t("A real analysis of BTCUSDT or ETHUSDT whose final signal is BUY can open one here: two agreeing agents, the preliminary risk check and the final entry check at the live price. A SELL only closes an open position.")} {s && !s.enabled && t("The trend strategy is off in the crypto profile")}</p>;
}

function Chart({ symbol, digits, bid, ask, timeframe, choices }: { symbol: string; digits: number; bid: number | null; ask: number | null; timeframe: string; choices: React.ReactNode }) {
  const t = useT();
  const screen = useFullScreen(170);
  const day = useCryptoBars(symbol, "H1", 48, 60_000);
  const first = day.data?.bars.find((b) => b.time.slice(0, 10) === new Date().toISOString().slice(0, 10));
  const change = first && bid ? bid / first.open - 1 : null;
  return (
    <section className={cx("min-w-0 rounded-xl border border-line bg-surface max-lg:order-last", screen.full && FULL_BOX)} aria-label={t("Chart")}>
      <header className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-2">
        <div><h2 className="text-[15px] font-semibold leading-5 text-ink">{symbol} · {timeframe} <span className="num ml-2">{formatCrypto(bid, digits)}</span> {change !== null && <span className={cx("num text-[13px] font-medium", tone(change))}>{formatSigned(change * 100)} %</span>}</h2>
          <p className="text-xs leading-4 text-ink-3">{t("Binance Spot · public")} · {t("ask")} {formatCrypto(ask, digits)} · {t("spread")} {bid !== null && ask !== null ? formatCrypto(ask - bid, digits) : DASH}</p></div>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{choices}<FullScreenButton full={screen.full} onClick={screen.toggle} /></div>
      </header>
      <div className="p-4"><CryptoChart symbol={symbol} timeframe={timeframe} digits={digits} height={screen.height} full={screen.full} /><CandleLegend ema="var(--ink-3)" signals /></div>
    </section>
  );
}
