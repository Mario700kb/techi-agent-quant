// Trading charts (CH-2): one PAPER portfolio per view, each with its own terminal, bars, quote, timeframe, zoom and selection.
// The view reads GET /charts/{portfolio} and draws what it says: entries, exits, levels. It computes no result of its own, shows
// an unknown number as a dash and never reads another terminal's bars or quotes. Nothing here can reach a broker.
import { useMemo, useRef, useState } from "react";
import { useTradeChart, type ChartEvidence, type ChartPortfolio, type ChartPosition } from "../api/charts";
import { useBars, useLiveTick, useLiveTicks, useSignals } from "../api/hooks";
import { DASH, formatDuration, formatMoney, formatPercent, formatPrice, formatSigned, priceDigits } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { CandleChart, CandleLegend, sourceCaption, toCandles, useChartHeight, type ChartLevels, type ChartMarker, type ChartTrade } from "./CandleChart";
import { chartQuote, LiveBadge, signalMarkers, sourceDiffers, TF_MINUTES, tickIsFresh, useForeignQuote, useLiveCandles } from "./market";
import { BLOCKER, NOTE, REASON, REFUSAL, STATUS, useCode } from "./scalping";
import { ActionBadge, Badge, Card, cx, DataTable, EmptyState, KeyValue, Loading, Notice, QueryView, Stat, Timestamp } from "./ui";

const INSTRUMENT = "XAUUSD";

/** Which terminal prices each view, and the timeframes it offers (OD-47: one terminal per engine, never another one instead). */
export const CHART_VIEWS = {
  intraday: { title: "Intraday PAPER", terminal: "primary", timeframes: ["M5", "M15", "M30", "H1", "H4", "D1"], first: "M15" },
  scalping: { title: "Scalping Experimental PAPER", terminal: "ea-scalping", timeframes: ["M1", "M5", "M15"], first: "M1" },
} as const;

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

export function TradeChartView({ portfolio }: { portfolio: ChartPortfolio }) {
  const cfg = CHART_VIEWS[portfolio];
  const t = useT();
  const st = useServerText();
  const code = useCode();
  const [timeframe, setTimeframe] = useState(() => savedTimeframe(portfolio));
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const view = useTradeChart(portfolio);
  const bars = useBars(INSTRUMENT, timeframe, 300, 15_000, cfg.terminal);
  const ticks = useLiveTicks(1000, cfg.terminal);
  const liveTick = useLiveTick(INSTRUMENT, cfg.terminal);
  const foreign = useForeignQuote(bars.data?.source, ticks.data?.source, () => void bars.refetch());
  const tick = foreign ? undefined : liveTick; // a quote of another account is neither the live price nor a forming update of these bars
  const chartRef = useRef<HTMLDivElement | null>(null);
  const signals = useSignals({ instrument: INSTRUMENT, limit: 100 }, portfolio === "intraday"); // the scalping view never reads the AI signals
  const height = useChartHeight();
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(INSTRUMENT, timeframe, completed, forming, tick, bars.data?.source);
  const { livePrice, staleQuote } = chartQuote(tick, t);
  const data = view.data;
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

  const selected = positions.find((p) => p.id === selectedId) ?? null;
  const selectedAt = selected?.opened_at ? Date.parse(selected.opened_at) : null;
  const older = selectedAt !== null && firstT !== null && selectedAt < firstT; // before the loaded bars: the view stays as it is
  const focusT = selectedAt !== null && !older ? selectedAt : undefined;

  const levels: ChartLevels[] = positions.flatMap((p) => {
    const shown = p.status === "open" || p.id === selectedId;
    if (!shown || p.opened_at === null || p.entry_price === null || p.stop_loss === null) return [];
    return [{ id: p.id, t: Date.parse(p.opened_at), side: p.side, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, label: p.strategy, ...(p.closed_at ? { tEnd: Date.parse(p.closed_at) } : {}) }];
  });
  const trades: ChartTrade[] = positions.flatMap((p) => {
    if (p.status !== "closed" || p.opened_at === null || p.closed_at === null || p.entry_price === null || p.exit_price === null) return [];
    const tIn = Date.parse(p.opened_at);
    if (firstT === null || tIn < firstT) return []; // only the positions inside the loaded bars
    const text = [`${p.side} ${p.strategy}`, reasonName(p), evidenceName(p.evidence), result(p.net)].join(" · ");
    return [{ id: p.id, side: p.side, tIn, tOut: Date.parse(p.closed_at), entry: p.entry_price, exit: p.exit_price, evidence: evidenceKind(p.evidence), text,
      result: p.net === null ? "unknown" : p.net > 0 ? "win" : p.net < 0 ? "loss" : "flat" }];
  });
  const markers: ChartMarker[] = portfolio === "intraday"
    ? signalMarkers(signals.data?.items, t)
    : (data?.signals ?? []).map((s) => ({
      t: Date.parse(s.at), action: s.side, approved: s.accepted, name: t("Signal"), detail: s.strategy ?? undefined,
      status: s.accepted ? t("accepted") : `${t("refused")}${s.code ? ` · ${code(s.code, REFUSAL)}` : ""}`,
    }));

  const differing = positions.filter((p) => data && sourceDiffers(p.source, data.source)).length;
  const sourceUnknown = data !== undefined && !data.source.broker_server && !data.source.account_login_masked;
  const quoteProblem = !ticks.isPending && !foreign && !tickIsFresh(tick);
  const notConfigured = ticks.data?.state === "not_configured";

  const onSelect = (p: ChartPosition) => {
    setSelectedId(p.id === selectedId ? null : p.id);
    // a narrow screen shows the tables below the chart: bring the chart into view (jsdom and old browsers have no scrollIntoView)
    if (p.id !== selectedId && window.innerWidth < 1024 && typeof chartRef.current?.scrollIntoView === "function") chartRef.current.scrollIntoView({ block: "nearest" });
  };
  const price = (v: number | null) => formatPrice(v, INSTRUMENT);
  const resultCell = (p: ChartPosition) => <span className={cx("num", p.net !== null && p.net > 0 && "text-emerald-400", p.net !== null && p.net < 0 && "text-rose-400")}>{result(p.net)}</span>;
  const evidenceCell = (p: ChartPosition) => (p.evidence ? <Badge tone={TONE[p.evidence] ?? "neutral"}>{evidenceName(p.evidence)}</Badge> : <span className="text-ink-3">{DASH}</span>);

  const active = positions.filter((p) => p.status !== "closed");
  const closed = positions.filter((p) => p.status === "closed");

  return (
    <section aria-label={t(cfg.title)} className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="text-lg font-semibold text-ink">{t(cfg.title)}</h2>
        <Badge tone="neutral" title={t("The terminal that prices this view")}>{t("Terminal {terminal}", { terminal: cfg.terminal })}</Badge>
        <div className="ml-auto flex flex-wrap items-center gap-1" role="group" aria-label={t("Timeframe")}>
          {cfg.timeframes.map((tf) => (
            <button key={tf} type="button" aria-pressed={timeframe === tf} onClick={() => choose(tf)}
              className={cx("min-h-9 rounded-md border px-2.5 text-xs font-semibold", timeframe === tf ? "border-sky-500 bg-surface-2 text-ink" : "border-line text-ink-3 hover:text-ink")}>{tf}</button>
          ))}
        </div>
      </div>

      {data && (
        <Notice tone="info" title="PAPER only">
          {st(data.notice)} <T>Inconclusive, administrative and unknown results are not evidence of performance.</T>
        </Notice>
      )}
      <div className="space-y-2" aria-label={t("Warnings")} role="group">
        {quoteProblem && (
          <Notice tone="warn" title="Stale or missing quote">
            {notConfigured ? t("The terminal {terminal} is not configured: it gives no quotes.", { terminal: cfg.terminal })
              : tick?.detail ? st(tick.detail) : t("No fresh quote from the terminal {terminal}: the price line is not live.", { terminal: cfg.terminal })}
          </Notice>
        )}
        {foreign && <Notice tone="warn" title="Quote from another account">{t("The latest quote was read under another terminal, server or account than these bars. No live price is drawn until the bars are read again.")}</Notice>}
        {sourceUnknown && <Notice tone="warn" title="Source unknown">{t("The terminal {terminal} has not reported its broker server and account.", { terminal: cfg.terminal })}</Notice>}
        {differing > 0 && <Notice tone="warn" title="Another source">{t("{n} position(s) were priced by a source other than this page's source.", { n: differing })}</Notice>}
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
          {bars.isPending ? <Loading label="Loading bars" />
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
                  seriesKey={`${cfg.terminal}:${INSTRUMENT}:${timeframe}`} source={bars.data.source} focusT={focusT} initialCount={110}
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

      {view.isError && data && (
        <Notice tone="warn" title="The chart data could not be refreshed">{t("The last read of the portfolio failed: the equity and the positions below are those of the last successful read (see Last read).")}</Notice>
      )}
      <QueryView query={view}>{(d) => (
        <>
          <Card title="Summary">
            <div className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3 lg:grid-cols-4">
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
          </Card>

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
                { key: "side", header: "Side", cell: (p) => <ActionBadge action={p.side} /> },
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
                { key: "at", header: "Closed", cell: (p) => <span><Timestamp iso={p.closed_at} relative={false} />{p.experiment_id !== d.account.experiment_id && <span className="block text-xs text-ink-3">{t("Earlier experiment")}</span>}</span> },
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
