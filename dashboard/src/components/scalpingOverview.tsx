// The overview's cards of the second engine (2026-12-20): what Intraday PAPER has there, for Scalping Experimental PAPER and its terminal.
// Only what the server says: GET /scalping, the quotes and bars of `ea-scalping`, and that terminal's account. An unknown value is a dash, never
// zero and never primary's. Results of different evidence classes are counted apart, so there is no win rate here.
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { useBars, useExpiring, useLiveTicks } from "../api/hooks";
import { useScalping, type ScalpingView } from "../api/scalping";
import { formatPercent, formatPrice, formatSigned, priceDigits } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { CandleChart, toCandles } from "./CandleChart";
import { useTradeChart } from "../api/charts";
import { EnginePanel, EngineState, LINK, PanelHeading } from "./enginePanels";
import { DayBars, EquityChart } from "./EquityChart";
import { KpiTile } from "./kit";
import { chartQuote, LiveBadge, SemiGauge, TF_MINUTES, useForeignQuote, useLiveCandles } from "./market";
import { PositionsTable } from "./scalping";
import { Badge, Card, cx, EmptyState, Freshness, KeyValue, Money, OriginBadge, StatusPill } from "./ui";

export const SCALPING_TERMINAL = "ea-scalping";
const INSTRUMENT = "XAUUSD";
const EVERY_MS = 15_000; // as the other cards here; the scalping page itself reads every 2.5 s
const BASE_MS = 30_000; // the quote itself arrives on the open event stream (MT-4); this read is its base and tells when the stream is silent
const usd = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const ratio = (part: number | null, whole: number | null) => (part === null || !whole ? null : part / whole);

/** "MT5 *****870 · ea-scalping", from what the server reports; null while unknown. */
export function sourceName(source: { terminal_id?: string | null; account_login_masked?: string | null } | null | undefined): string | null {
  if (!source?.terminal_id) return null;
  return `MT5 ${source.account_login_masked ? `${source.account_login_masked} · ` : ""}${source.terminal_id}`;
}

/** The virtual account over its recorded closes: points, marks and the closes themselves (none while the account is unknown). */
export function useScalpingEquity(view: ScalpingView | undefined) {
  const chart = useTradeChart("scalping", 60_000).data;
  // the account's balance after each recorded close, back from the balance of now: every close moved it, whatever its evidence class
  const closes = (chart?.positions ?? []).filter((p) => p.status === "closed" && p.closed_at !== null && p.net !== null).sort((x, y) => x.closed_at!.localeCompare(y.closed_at!));
  const balance = view?.account.balance ?? null;
  let level = balance === null ? 0 : balance - closes.reduce((sum, p) => sum + p.net!, 0);
  const points = balance === null || !view || closes.length === 0 ? [] : [
    { ts: closes[0]!.opened_at ?? closes[0]!.closed_at!, balance: level, equity: level },
    ...closes.map((p) => { level += p.net!; return { ts: p.closed_at!, balance: level, equity: level }; }),
    { ts: new Date().toISOString(), balance, equity: view.account.equity ?? balance },
  ];
  let after = points[0]?.balance ?? 0;
  const marks = closes.map((p) => { after += p.net!; return { ts: p.closed_at!, profit: p.net!, reason: p.close_reason, instrument: INSTRUMENT, side: p.side, balance_after: after, counted: p.evidence === "reliable" }; });
  return { points, marks, closes };
}

export function ScalpingKpis() {
  const t = useT();
  const query = useScalping(EVERY_MS);
  const view = query.data;
  const { points, marks, closes } = useScalpingEquity(view);
  return (
    <EnginePanel engine="scalping" id="overview-scalping" title="Scalping Experimental PAPER"
      subtitle={<><T>Rule-based, no AI</T>{view && sourceName(view.quote.source) && <><span aria-hidden>·</span><span>{sourceName(view.quote.source)}</span></>}</>}
      state={<><Badge tone="accent">{t("EXPERIMENTAL")}</Badge>{view && <EngineState status={view.status} />}</>}>
      {view && query.isError && <p className="text-xs text-amber-500">{t("The scalping account could not be read. These are the last known values.")}</p>}
      {view ? <Tiles view={view} /> : <p className="text-xs text-ink-3">{t(query.isError ? "The scalping account could not be read." : "Loading the scalping account")}</p>}
      <PanelHeading title="Equity & drawdown" note="PAPER · Scalping virtual account"><Link to="/charts/scalping" className={LINK}><T>Charts and positions</T></Link></PanelHeading>
      <EquityChart points={points} marks={marks} baseline={view?.account.initial_balance ?? 10_000} />
      <p className="text-xs text-ink-3"><T>The balance includes every recorded close. Filled marks are reliable closes; hollow amber marks are no evidence of performance.</T></p>
      <PanelHeading title="Reliable P&L per day" note="USD, UTC days, reliable closes only" />
      <DayBars label={t("Reliable P&L per day")} closes={closes.filter((p) => p.evidence === "reliable").map((p) => ({ ts: p.closed_at!, profit: p.net! }))} />
    </EnginePanel>
  );
}

function Tiles({ view }: { view: ScalpingView }) {
  const t = useT();
  const { account: a, risk: r, today } = view;
  const since = a.equity === null ? null : a.equity / a.initial_balance - 1;
  const closed = view.results.filter((x) => view.experiment !== null && x.experiment_id === view.experiment.id);
  const n = (cls: string | null) => closed.filter((x) => x.evidence === cls).reduce((s, x) => s + x.n, 0);
  const known = a.balance !== null; // without a balance the account was never activated; an open position without a price only hides the equity
  const others = closed.reduce((s, x) => s + x.n, 0) - n("reliable");
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
      <KpiTile label="Paper equity" value={usd(a.equity)}
        hint={!known ? t("never activated") : since === null ? t("The virtual equity cannot be computed") : <span className={since >= 0 ? "text-emerald-400" : "text-rose-400"}>{since >= 0 ? "+" : "−"}{formatPercent(Math.abs(since), 2)} {t("since start")}</span>} />
      <KpiTile label="Booked today" value={known ? <span className={(today.net ?? 0) > 0 ? "text-emerald-400" : (today.net ?? 0) < 0 ? "text-rose-400" : ""}>{formatSigned(today.net)}</span> : "—"} hint={t("{n} closed · all evidence classes", { n: today.closed })} />
      <KpiTile label="Reliable results" value={view.experiment ? String(n("reliable")) : "—"} hint={t("{n} closed without reliable evidence", { n: others })} />
      <KpiTile label="Open risk" value={known ? usd(r.open_risk) : "—"} hint={t("{n} open · limit {limit}", { n: r.positions, limit: usd(r.aggregate_limit) })} />
      <KpiTile label="Opened today" value={known ? String(today.opened) : "—"} hint={t("a counter, not a quota")} />
      <KpiTile label="Loss today" value={usd(r.day_loss)} hint={r.breaker_at ? t("daily breaker tripped") : t("limit {n}", { n: usd(r.day_limit) })} />
    </div>
  );
}

/** Price and chart, limits, positions and the DEMO account of the scalping terminal. */
export function ScalpingCards() {
  const t = useT();
  const view = useScalping(EVERY_MS).data;
  const shown = view?.experiment?.config ?? view?.config.values;
  return (
    <section aria-label={t("Scalping cards")} className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-12">
        <PriceCard className="lg:col-span-8" engine={view?.quote.source} />
        <Card className="lg:col-span-4" title="Scalping limits" subtitle="Virtual account · resets 00:00 UTC">
          {view ? (
            <div className="grid grid-cols-3 gap-2">
              <SemiGauge label="Daily loss" value={view.risk.day_loss} max={view.risk.day_limit} format={usd} />
              <SemiGauge label="Open positions" value={view.account.balance === null ? null : view.risk.positions} max={view.risk.max_positions} format={(v) => String(Math.round(v))} />
              <SemiGauge label="Open risk" value={ratio(view.risk.open_risk, view.account.balance)} max={ratio(view.risk.aggregate_limit, view.account.balance)} format={(v) => formatPercent(v, 2)} />
            </div>
          ) : <EmptyState title="No scalping data" compact />}
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-8" title="Scalping positions" subtitle="Virtual positions · never sent to a broker" actions={<OriginBadge origin="paper" />} padded={false}>
          <PositionsTable rows={view?.active ?? []} maxHold={shown?.max_holding_seconds ?? null} live empty={<EmptyState title={view ? "No active position." : "No scalping data"} compact />} />
        </Card>
        <TerminalAccountCard className="lg:col-span-4" />
      </div>
    </section>
  );
}

function PriceCard({ className, engine }: { className?: string; engine: ScalpingView["quote"]["source"] }) {
  const t = useT();
  const timeframe = "M5";
  const bars = useBars(INSTRUMENT, timeframe, 200, 60_000, SCALPING_TERMINAL);
  const quotes = useLiveTicks(BASE_MS, SCALPING_TERMINAL);
  const source = quotes.data?.source;
  const live = useExpiring(quotes.data?.ticks.find((x) => x.instrument === INSTRUMENT), quotes.dataUpdatedAt);
  const foreign = useForeignQuote(bars.data?.source, source, () => void bars.refetch());
  const tick = foreign ? undefined : live;
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(INSTRUMENT, timeframe, completed, forming, tick, bars.data?.source);
  const { livePrice, staleQuote } = chartQuote(tick, t);
  const spread = tick?.available && tick.bid !== null && tick.ask !== null ? tick.ask - tick.bid : null;
  return (
    <Card className={className} title={`${INSTRUMENT} · ${timeframe}`} subtitle={sourceName(source ?? bars.data?.source) ?? `MT5 · ${SCALPING_TERMINAL}`} actions={<OriginBadge origin="demo" />} padded={false}>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-b border-line px-3 py-2 text-xs text-ink-3">
        <span><T>Bid</T> <b className="num text-sm text-ink">{formatPrice(tick?.available ? tick.bid : null, INSTRUMENT)}</b></span>
        <span><T>Ask</T> <b className="num text-sm text-ink">{formatPrice(tick?.available ? tick.ask : null, INSTRUMENT)}</b></span>
        <span><T>Spread</T> <b className="num text-sm text-ink">{formatPrice(spread, INSTRUMENT)}</b></span>
        {engine?.terminal_id && engine.terminal_id !== SCALPING_TERMINAL && (
          <span className="text-amber-500">{t("The running experiment is priced by {terminal}, not by this terminal.", { terminal: sourceName(engine) ?? engine.terminal_id })}</span>
        )}
      </div>
      <div className="p-3">
        {bars.data?.available && candles.length > 1 ? (
          <CandleChart candles={candles} digits={priceDigits(INSTRUMENT)} tfMinutes={TF_MINUTES[timeframe] ?? 5} height={260} livePrice={livePrice} staleQuote={staleQuote}
            seriesKey={`${SCALPING_TERMINAL}:${INSTRUMENT}:${timeframe}`} source={bars.data.source} initialCount={110}
            label={t("{instrument} {timeframe} candlestick chart, DEMO bars", { instrument: INSTRUMENT, timeframe })} toolbar={<LiveBadge tick={tick} />} />
        ) : <EmptyState title={bars.isPending ? "Loading bars" : "Bars unavailable"} compact>{bars.data?.detail ?? undefined}</EmptyState>}
      </div>
    </Card>
  );
}

function TerminalAccountCard({ className }: { className?: string }) {
  const t = useT();
  const { data, isPending } = useQuery({ queryKey: ["terminal", SCALPING_TERMINAL], queryFn: () => api.terminal(SCALPING_TERMINAL), refetchInterval: 60_000 });
  const p = data?.positions.available ? data.positions : null;
  const ok = data?.identity.status === "verified";
  return (
    <Card className={cx(className)} title="MT5 Demo account · Scalping" subtitle="Read from the broker through the gateway (read-only)"
      actions={data?.health.connection ? <StatusPill state={data.health.connection} /> : undefined}>
      {data ? (
        <div className="space-y-3">
          <KeyValue items={[
            ["Balance", <Money key="b" value={p?.balance ?? null} origin="demo" />],
            ["Equity", <Money key="e" value={p?.equity ?? null} origin="demo" />],
            ["Broker positions", p ? p.positions.length : "—"],
            ["Identity", <Badge key="i" tone={ok ? "ok" : "warn"} title={data.identity.detail}>{t(ok ? "Identity verified" : "Not verified")}</Badge>],
          ]} />
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
            {p && <Freshness ageSeconds={Math.max(0, (Date.now() - Date.parse(p.observed_at)) / 1000)} staleAfter={360} /* an unchanged account is recorded every five minutes */ />}
            {data.binding ? `${data.binding.server} · ${data.binding.login_masked ?? ""}` : t("No account bound")}
          </div>
        </div>
      ) : <EmptyState title={isPending ? "Loading the account" : "No account data"} compact />}
    </Card>
  );
}
