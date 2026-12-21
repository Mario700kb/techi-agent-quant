// Trading charts (CH-2): one PAPER portfolio per view, each with its own terminal, bars, quote, timeframe, zoom and selection.
// The view reads GET /charts/{portfolio} and draws what it says: entries, exits, levels. It computes no result of its own, shows
// an unknown number as a dash and never reads another terminal's bars or quotes. A position or signal is drawn only on the candles of the
// terminal that priced it (its recorded source, never guessed); the others stay in the tables with a warning. Nothing here can reach a broker.
import { useMemo, useRef, useState, type ReactNode } from "react";
import { useTradeChart, type ChartEvidence, type ChartPortfolio, type ChartPosition, type ChartSource } from "../api/charts";
import { useBars, useLiveTick, useLiveTicks, useSignals } from "../api/hooks";
import { DASH, formatDuration, formatMoney, formatPercent, formatPrice, formatSigned, priceDigits } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { CandleChart, CandleLegend, sourceCaption, toCandles, useChartHeight, type ChartLevels, type ChartMarker, type ChartTrade } from "./CandleChart";
import { EnginePanel, EngineState } from "./enginePanels";
import { chartQuote, LiveBadge, signalMarkers, sourceDiffers, TF_MINUTES, tickIsFresh, useForeignQuote, useLiveCandles } from "./market";
import { BLOCKER, NOTE, REASON, REFUSAL, STATUS, useCode } from "./scalping";
import { ActionBadge, Badge, Card, cx, DataTable, EmptyState, KeyValue, Loading, Notice, QueryView, Stat, Timestamp } from "./ui";

const INSTRUMENT = "XAUUSD";

/** Which terminal prices each view, and the timeframes it offers (OD-47: one terminal per engine, never another one instead).
 * Scalping has no fixed one: protocol 1 is priced by `primary`, protocol 2 by `ea-scalping`; the view shows the one of the experiment or the operator's choice. */
export const CHART_VIEWS = {
  intraday: { title: "Intraday PAPER", terminal: "primary", timeframes: ["M5", "M15", "M30", "H1", "H4", "D1"], first: "M15" },
  scalping: { title: "Scalping Experimental PAPER", terminal: null, timeframes: ["M1", "M5", "M15"], first: "M1" },
} as const;

/** The two terminals by the account behind them, as the operator knows them (an unknown id is shown as it is). */
const TERMINAL_LABEL: Record<string, string> = { primary: "MT5 *****361 · Standard", "ea-scalping": "MT5 *****870 · Raw Spread" };
/** ``login``: the recorded or reported one. When it is not the terminal's usual account, the name says the real one. */
const terminalName = (id: string, login?: string | null) => (login && !TERMINAL_LABEL[id]?.includes(login) ? `MT5 ${login} · ${id}` : TERMINAL_LABEL[id] ?? id);
const terminalOf = (x: { source?: ChartSource | null }) => x.source?.terminal_id || null; // null: not recorded, never guessed
/** A position without a terminal or without a broker server cannot be placed on any candles. */
const placed = (p: ChartPosition) => terminalOf(p) !== null && !!p.source.broker_server;

const EVIDENCE: Record<string, string> = { reliable: "Reliable", recorded: "Recorded", inconclusive: "Inconclusive", administrative: "Administrative", unknown: "Unknown" };
const TONE: Record<string, "ok" | "warn" | "neutral"> = { reliable: "ok", recorded: "neutral", inconclusive: "warn", administrative: "neutral", unknown: "neutral" };

const timeframeKey = (portfolio: ChartPortfolio) => `techi.charts.${portfolio}.timeframe`;
function savedTimeframe(portfolio: ChartPortfolio): string {
  const { timeframes, first } = CHART_VIEWS[portfolio];
  try {
    const saved = window.localStorage.getItem(timeframeKey(portfolio));
    if (saved && (timeframes as readonly string[]).includes(saved)) return saved;
  } catch {
    /* private mode: the default */
  }
  return first;
}

/** The mark of an exit: "recorded" has its own, so that a recorded exit is never drawn or named as a reliable one. */
const evidenceKind = (e: ChartEvidence | null): ChartTrade["evidence"] => (e === "reliable" || e === "recorded" || e === "inconclusive" || e === "administrative" ? e : "unknown");

/** The figures of the last read, under the engine's name. */
function Summary({ children }: { children: ReactNode }) {
  return <section aria-labelledby="charts-summary"><h3 id="charts-summary" className="sr-only"><T>Summary</T></h3>{children}</section>;
}

export function TradeChartView({ portfolio }: { portfolio: ChartPortfolio }) {
  const cfg = CHART_VIEWS[portfolio];
  const intraday = portfolio === "intraday";
  const t = useT();
  const st = useServerText();
  const code = useCode();
  const [timeframe, setTimeframe] = useState(() => savedTimeframe(portfolio));
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null); // Scalping: the terminal whose candles the operator picked
  const view = useTradeChart(portfolio);
  const data = view.data;
  const shown = cfg.terminal ?? chosen ?? data?.source.terminal_id ?? null; // the terminal whose candles, quotes and positions are drawn
  const bars = useBars(INSTRUMENT, timeframe, 300, 15_000, shown ?? undefined, shown !== null); // nothing is requested before the terminal is known
  const ticks = useLiveTicks(1000, shown ?? undefined, shown !== null);
  const liveTick = useLiveTick(INSTRUMENT, shown ?? undefined, shown !== null);
  const foreign = useForeignQuote(bars.data?.source, ticks.data?.source, () => void bars.refetch());
  const tick = foreign ? undefined : liveTick; // a quote of another account is neither the live price nor a forming update of these bars
  const chartRef = useRef<HTMLDivElement | null>(null);
  const signals = useSignals({ instrument: INSTRUMENT, limit: 100 }, intraday); // the scalping view never reads the AI signals
  const height = useChartHeight();
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(INSTRUMENT, timeframe, completed, forming, tick, bars.data?.source);
  const { livePrice, staleQuote } = chartQuote(tick, t);
  const positions = data?.positions ?? [];
  const firstT = candles[0]?.t ?? null;
  const currency = data?.currency ?? null;
  const money = (value: number | null) => formatMoney(value, currency);
  const result = (value: number | null) => (value === null ? DASH : `${formatSigned(value)}${currency ? ` ${currency}` : ""}`);
  const evidenceName = (e: ChartEvidence | null) => (e ? t(EVIDENCE[e] ?? e) : DASH);
  const reasonName = (p: ChartPosition) => code(p.close_reason, REASON);

  const choose = (next: string) => {
    setTimeframe(next);
    try {
      window.localStorage.setItem(timeframeKey(portfolio), next);
    } catch {
      /* private mode: the choice lasts for this page only */
    }
  };

  // a position is drawn only on the candles of the terminal (and account) that priced it
  const barsOk = !!bars.data && bars.data.available && bars.data.bars.length >= 2;
  const barsSource = barsOk ? bars.data!.source : undefined;
  const sameSource = (x: { source?: ChartSource | null }) => !!barsSource && terminalOf(x) !== null && terminalOf(x) === shown && !sourceDiffers(x.source, barsSource);
  const drawable = (p: ChartPosition) => placed(p) && sameSource(p);

  const selected = positions.find((p) => p.id === selectedId) ?? null;
  const selectedAt = selected?.opened_at ? Date.parse(selected.opened_at) : null;
  const older = selectedAt !== null && firstT !== null && drawable(selected!) && selectedAt < firstT; // before the loaded bars: the view stays as it is
  const focusT = selectedAt !== null && !older && drawable(selected!) ? selectedAt : undefined;

  const levels: ChartLevels[] = positions.flatMap((p) => {
    if (!drawable(p) || !(p.status === "open" || p.id === selectedId) || p.opened_at === null || p.entry_price === null || p.stop_loss === null) return [];
    return [{ id: p.id, t: Date.parse(p.opened_at), side: p.side, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, label: p.strategy, ...(p.closed_at ? { tEnd: Date.parse(p.closed_at) } : {}) }];
  });
  const trades: ChartTrade[] = positions.flatMap((p) => {
    if (!drawable(p) || p.status !== "closed" || p.opened_at === null || p.closed_at === null || p.entry_price === null || p.exit_price === null) return [];
    const tIn = Date.parse(p.opened_at);
    if (firstT === null || tIn < firstT) return []; // only the positions inside the loaded bars
    const text = [`${p.side} ${p.strategy}`, reasonName(p), evidenceName(p.evidence), result(p.net)].join(" · ");
    return [{ id: p.id, side: p.side, tIn, tOut: Date.parse(p.closed_at), entry: p.entry_price, exit: p.exit_price, evidence: evidenceKind(p.evidence), text,
      result: p.net === null ? "unknown" : p.net > 0 ? "win" : p.net < 0 ? "loss" : "flat" }];
  });
  const markers: ChartMarker[] = intraday
    ? signalMarkers(signals.data?.items, t)
    : (data?.signals ?? []).filter(sameSource).map((s) => ({
      t: Date.parse(s.at), action: s.side, approved: s.accepted, name: t("Signal"), detail: s.strategy ?? undefined,
      status: s.accepted ? t("accepted") : `${t("refused")}${s.code ? ` · ${code(s.code, REFUSAL)}` : ""}`,
    }));

  const unrecorded = positions.filter((p) => !placed(p)).length;
  const notDrawn = positions.filter((p) => placed(p) && (terminalOf(p) !== shown || sourceDiffers(p.source, barsSource))).length; // another terminal, server or account than the candles
  const historyDown = shown !== null && !bars.isPending && !barsOk;
  const ofShown = historyDown ? positions.filter((p) => terminalOf(p) === shown).length : 0;
  const reported = shown !== null && shown === data?.source.terminal_id ? data.source : bars.data?.source ?? undefined; // what the shown terminal says about its server and account
  const sourceUnknown = (reported !== undefined && !reported.broker_server && !reported.account_login_masked) || (barsOk && !barsSource); // then nothing is drawn
  const involved = intraday ? [] : [...new Set([shown, data?.source.terminal_id ?? null, ...positions.map(terminalOf)].filter((x): x is string => x !== null))].sort((a, b) => Object.keys(TERMINAL_LABEL).indexOf(a) - Object.keys(TERMINAL_LABEL).indexOf(b) || a.localeCompare(b));
  const quoteProblem = shown !== null && !ticks.isPending && !foreign && !tickIsFresh(tick);
  const notConfigured = ticks.data?.state === "not_configured";

  const onSelect = (p: ChartPosition) => {
    setSelectedId(p.id === selectedId ? null : p.id);
    const own = terminalOf(p);
    if (!intraday && p.id !== selectedId && own !== null && own !== shown) setChosen(own); // the candles of the terminal that priced it, then the focus
    // a narrow screen shows the tables below the chart: bring the chart into view (jsdom and old browsers have no scrollIntoView)
    if (p.id !== selectedId && window.innerWidth < 1024 && typeof chartRef.current?.scrollIntoView === "function") chartRef.current.scrollIntoView({ block: "nearest" });
  };
  const price = (v: number | null) => formatPrice(v, INSTRUMENT);
  const resultCell = (p: ChartPosition) => <span className={cx("num", p.net !== null && p.net > 0 && "text-emerald-400", p.net !== null && p.net < 0 && "text-rose-400")}>{result(p.net)}</span>;
  const terminalLine = (p: ChartPosition) => (intraday ? null : <span className="block text-xs text-ink-3">{terminalOf(p) ? terminalName(terminalOf(p)!, p.source.account_login_masked) : t("Terminal not recorded")}</span>);
  const evidenceCell = (p: ChartPosition) => (p.evidence ? <Badge tone={TONE[p.evidence] ?? "neutral"}>{evidenceName(p.evidence)}</Badge> : <span className="text-ink-3">{DASH}</span>);

  const active = positions.filter((p) => p.status !== "closed");
  const closed = positions.filter((p) => p.status === "closed");

  return (
    <section aria-label={t(cfg.title)} className="space-y-4">
      {view.isError && data && (
        <Notice tone="warn" title="The chart data could not be refreshed">{t("The last read of the portfolio failed: the equity and the positions below are those of the last successful read (see Last read).")}</Notice>
      )}
      <EnginePanel engine={portfolio} id={`charts-${portfolio}`} title={cfg.title}
        subtitle={shown !== null ? <span title={t("The terminal that prices this view")}>{t("Terminal {terminal}", { terminal: shown })}</span> : undefined}
        state={data && <EngineState status={data.status} />}
        actions={<>
          {involved.length > 1 && (
            <div className="flex flex-wrap items-center gap-1" role="group" aria-label={t("Chart terminal")}>
              {involved.map((id) => (
                <button key={id} type="button" aria-pressed={shown === id} onClick={() => setChosen(id)}
                  className={cx("min-h-9 rounded-md border px-2.5 text-xs font-semibold", shown === id ? "border-field bg-surface-2 text-ink" : "border-line text-ink-3 hover:text-ink")}>{terminalName(id, id === data?.source.terminal_id ? data.source.account_login_masked : null)}</button>
              ))}
            </div>
          )}
            <div className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5" role="group" aria-label={t("Timeframe")}>
            {cfg.timeframes.map((tf) => (
              <button key={tf} type="button" aria-pressed={timeframe === tf} onClick={() => choose(tf)}
                className={cx("h-8 rounded-md px-2.5 text-xs font-medium", timeframe === tf ? "bg-surface text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink")}>{tf}</button>
            ))}
          </div>
        </>}>
        {data ? <Summary>{((d) => (
          <div className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5">
            <Stat label="Last read" value={<span className="text-sm font-medium"><Timestamp iso={d.as_of} /></span>} />
            <Stat label="Status" value={<Badge tone={STATUS[d.status]?.[0] ?? "neutral"}>{t(STATUS[d.status]?.[1] ?? d.status)}</Badge>} hint={d.status_reason ? st(d.status_reason) : undefined} />
            <Stat label="Balance" value={<span className="num">{money(d.account.balance)}</span>} />
            <Stat label="Equity" value={<span className="num">{money(d.account.equity)}</span>} />
            {d.account.experiment_id === null && d.account.results.length === 0
              ? <Stat label="Realized result" value={<span className="num">{result(d.account.realized)}</span>} />
              : <Stat label="Realized result of this experiment" value={d.account.results.length === 0 ? DASH : (
                <ul className="space-y-0.5 text-sm">{d.account.results.map((r) => (
                  <li key={r.evidence}><span className="num">{result(r.net)}</span> <span className="text-ink-3">({r.closed}) {evidenceName(r.evidence)}</span></li>))}</ul>)} />}
            <Stat label="Drawdown now" value={<span className="num">{d.account.drawdown.current === null ? DASH : `${money(d.account.drawdown.current)} (${formatPercent(d.account.drawdown.current_share, 2)})`}</span>} />
            <Stat label="Maximum drawdown" value={<span className="num">{d.account.drawdown.max === null ? DASH : `${money(d.account.drawdown.max)} (${formatPercent(d.account.drawdown.max_share, 2)})`}</span>} />
            <Stat label="Closed positions" value={<span className="num">{d.account.closed ?? DASH}</span>} />
            <Stat label="Source" value={<span className="text-sm font-medium [overflow-wrap:anywhere]">{sourceCaption(d.source) ?? t("source unknown")}</span>} />
          </div>
            ))(data)}</Summary> : <p className="text-xs text-ink-3">{t(view.isError ? "The portfolio could not be read." : "Loading the portfolio")}</p>}
        {data && <p className="border-t border-line pt-3 text-xs text-ink-3"><b className="font-medium text-ink-2">{t("PAPER only")}</b> · {st(data.notice)} <T>Inconclusive, administrative and unknown results are not evidence of performance.</T></p>}
      </EnginePanel>

      <div className="space-y-2" aria-label={t("Warnings")} role="group">
        {quoteProblem && (
          <Notice tone="warn" title="Stale or missing quote">
            {notConfigured ? t("The terminal {terminal} is not configured: it gives no quotes.", { terminal: shown ?? "" })
              : tick?.detail ? st(tick.detail) : t("No fresh quote from the terminal {terminal}: the price line is not live.", { terminal: shown ?? "" })}
          </Notice>
        )}
        {foreign && <Notice tone="warn" title="Quote from another account">{t("The latest quote was read under another terminal, server or account than these bars. No live price is drawn until the bars are read again.")}</Notice>}
        {sourceUnknown && <Notice tone="warn" title="Source unknown">{t("The terminal {terminal} has not reported its broker server and account.", { terminal: shown ?? "" })}</Notice>}
        {notDrawn > 0 && <Notice tone="warn" title="Positions not drawn on these candles">{t("{n} position(s) were priced by another terminal or account than these candles. They stay in the tables and are never drawn on these candles.", { n: notDrawn })}</Notice>}
        {unrecorded > 0 && <Notice tone="warn" title="Positions without a recorded source">{t("{n} position(s) have no recorded terminal or broker server. They stay in the tables and are not drawn.", { n: unrecorded })}</Notice>}
        {ofShown > 0 && <Notice tone="warn" title="Original market data unavailable">{t("The candle history of {terminal} is unavailable: the original market data source of {n} position(s). Nothing is drawn on another terminal's candles.", { terminal: terminalName(shown!), n: ofShown })}</Notice>}
        {data && data.blockers.length > 0 && (
          <Notice tone="warn" title="The engine cannot enter now">
            <ul className="mt-1 flex flex-wrap gap-1.5" aria-label={t("Current blockers")}>
              {data.blockers.map((b) => <li key={b} className="max-w-full [&>*]:max-w-full [&>*]:whitespace-normal"><Badge tone="warn" title={b}>{code(b, BLOCKER)}</Badge></li>)}
            </ul>
          </Notice>
        )}
      </div>

      <Card padded={false}>
        <div ref={chartRef} className="p-3 sm:p-4">
          {shown === null ? (view.isError ? <EmptyState title="Bars unavailable" compact>{t("The terminal of this view is not known yet.")}</EmptyState> : <Loading label="Loading bars" />)
            : bars.isPending ? <Loading label="Loading bars" />
            : bars.isError || !bars.data ? <EmptyState title="Bars unavailable" compact>{t("The API could not be reached for {instrument} bars.", { instrument: INSTRUMENT })}</EmptyState>
            : !bars.data.available || bars.data.bars.length < 2 ? (
              <EmptyState title={t("No {timeframe} bars for {instrument}", { timeframe, instrument: INSTRUMENT })} compact>
                {bars.data.detail ? st(bars.data.detail) : t("The terminal returned no bars.")} {t("Nothing is drawn from another terminal.")}
              </EmptyState>
            ) : (
              <>
                <CandleChart
                  candles={candles} digits={priceDigits(INSTRUMENT)} tfMinutes={TF_MINUTES[timeframe] ?? 15} height={height}
                  markers={markers} levels={levels} trades={trades} selectedTradeId={selectedId} onSelectTrade={(id) => { const p = positions.find((x) => x.id === id); if (p) onSelect(p); }} livePrice={livePrice} staleQuote={staleQuote}
                  seriesKey={`${shown}:${INSTRUMENT}:${timeframe}`} source={bars.data.source} focusT={focusT} initialCount={110}
                  label={t("{instrument} {timeframe} candlestick chart, DEMO bars", { instrument: INSTRUMENT, timeframe })}
                  toolbar={<LiveBadge tick={tick} />}
                />
                <div className="mt-2">
                  <CandleLegend trades signals={markers.length > 0}
                    accepted={portfolio === "scalping" ? "Signal accepted by the engine" : undefined} refused={portfolio === "scalping" ? "Signal refused by the engine" : undefined} />
                </div>
              </>
            )}
        </div>
      </Card>

      <QueryView query={view}>{(d) => (
        <>
          {selected && (
            <Card title="Selected position" actions={<button type="button" className="min-h-8 rounded-md border border-line px-2 text-xs text-ink-2 hover:bg-surface-2" onClick={() => setSelectedId(null)}>{t("Clear selection")}</button>}>
              {older && <div className="mb-3"><Notice tone="warn" title="Older than the loaded bars">{t("This position opened before the first loaded bar, so the chart is not moved. A longer timeframe loads more history.")}</Notice></div>}
              <KeyValue items={[
                ["Position", <span key="p" className="inline-flex items-center gap-2"><ActionBadge action={selected.side} />{selected.strategy}</span>],
                ["Entry", <span key="e" className="num">{price(selected.entry_price)} · <Timestamp iso={selected.opened_at} relative={false} /></span>],
                ["Exit", <span key="x" className="num">{price(selected.exit_price)} · <Timestamp iso={selected.closed_at} relative={false} /></span>],
                ["Stop", <span key="s" className="num">{price(selected.stop_loss)}</span>],
                ["Target", <span key="g" className="num">{price(selected.take_profit)}</span>],
                ["Closed by", selected.status === "closed" ? reasonName(selected) : DASH],
                ["Evidence", <span key="v">{evidenceCell(selected)}{selected.notes.length > 0 && <span className="ml-2 text-xs text-ink-3">{selected.notes.map((n) => code(n, NOTE)).join("; ")}</span>}</span>],
                ["Result", <span key="r">{resultCell(selected)} · {formatSigned(selected.net_r)} R</span>],
                ["Priced by", sourceCaption(selected.source) ?? DASH],
              ]} />
            </Card>
          )}

          <Card title="Active positions" padded={false}>
            <DataTable rows={active} rowKey={(p) => p.id} dense onRowClick={onSelect} selected={selectedId}
              empty={<EmptyState compact title="No active position" />}
              columns={[
                { key: "side", header: "Side", cell: (p) => <span><ActionBadge action={p.side} />{terminalLine(p)}</span> },
                { key: "status", header: "Status", cell: (p) => <Badge tone={p.status === "open" ? "info" : "warn"}>{t(p.status)}</Badge> },
                { key: "strategy", header: "Strategy", hideBelow: "sm", cell: (p) => p.strategy },
                { key: "entry", header: "Entry", align: "right", cell: (p) => <span className="num">{price(p.entry_price)}</span> },
                { key: "sl", header: "Stop", align: "right", cell: (p) => <span className="num">{price(p.stop_loss)}</span> },
                { key: "tp", header: "Target", align: "right", cell: (p) => <span className="num">{price(p.take_profit)}</span> },
                { key: "held", header: "Duration", align: "right", hideBelow: "md", cell: (p) => <span className="num">{formatDuration(p.held_seconds)}</span> },
                { key: "net", header: "Unrealized result", align: "right", cell: resultCell },
              ]} />
          </Card>

          <Card title="Closed positions" subtitle="Click, or press Enter or Space on a row to show it on the chart." padded={false}>
            <DataTable rows={closed} rowKey={(p) => p.id} dense onRowClick={onSelect} selected={selectedId}
              empty={<EmptyState compact title="No closed position yet" />}
              columns={[
                { key: "at", header: "Closed", cell: (p) => <span><Timestamp iso={p.closed_at} relative={false} />{p.experiment_id !== d.account.experiment_id && <span className="block text-xs text-ink-3">{t("Earlier experiment")}</span>}{terminalLine(p)}</span> },
                { key: "side", header: "Side", cell: (p) => <ActionBadge action={p.side} /> },
                { key: "strategy", header: "Strategy", hideBelow: "md", cell: (p) => p.strategy },
                { key: "entry", header: "Entry", align: "right", cell: (p) => <span className="num">{price(p.entry_price)}</span> },
                { key: "exit", header: "Exit", align: "right", cell: (p) => <span className="num">{price(p.exit_price)}</span> },
                { key: "reason", header: "Closed by", hideBelow: "sm", cell: (p) => <span className="block max-w-44 whitespace-normal text-xs">{reasonName(p)}</span> },
                { key: "held", header: "Duration", align: "right", hideBelow: "md", cell: (p) => <span className="num">{formatDuration(p.held_seconds)}</span> },
                { key: "net", header: "Result", align: "right", cell: (p) => <span>{resultCell(p)} <span className="num text-xs text-ink-3">{formatSigned(p.net_r)} R</span></span> },
                { key: "evidence", header: "Evidence", cell: evidenceCell },
              ]} />
          </Card>
        </>
      )}</QueryView>
    </section>
  );
}
