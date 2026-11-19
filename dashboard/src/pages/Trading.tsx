import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { useBroker, useDeals, useMarket, useMarketHistory, usePaper, usePositions, useSignalPaper, useSpecs } from "../api/hooks";
import type { MarketView, ServerTime } from "../api/types";
import { EquityChart } from "../components/EquityChart";
import { LineChart } from "../components/LineChart";
import {
  ActionBadge,
  Badge,
  Modal,
  Button,
  Card,
  cx,
  DataTable,
  EmptyState,
  FreshnessBadge,
  Grid,
  KeyValue,
  Money,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatDuration, formatLatency, formatNumber, formatPercent, formatPrice, formatUtcOffset, priceDigits, titleCase } from "../lib/format";

export function TradingPage() {
  const market = useMarket();
  const [selected, setSelected] = useState<string | undefined>();
  return (
    <>
      <PageHeader
        title="Trading Monitor"
        description="Quotes, the MT5 demo account, positions and deals — read-only. Every value is labelled DEMO, PAPER or UNAVAILABLE."
      />
      <div className="space-y-4">
        <BrokerCard />
        <Card
          title="Instruments"
          subtitle="Only FRESH quotes are current prices. Thresholds are per symbol; times are UTC (hover for local)."
          padded={false}
        >
          <QueryView query={market}>
            {(data) => (
              <>
              <MarketSummary market={data} />
              <DataTable
                rows={data.instruments}
                rowKey={(q) => q.instrument}
                onRowClick={(q) => setSelected(q.instrument === selected ? undefined : q.instrument)}
                columns={[
                  { key: "instrument", header: "Instrument", cell: (q) => <span className={cx("font-medium", q.instrument === selected ? "text-accent" : "text-ink")}>{q.instrument}</span> },
                  { key: "symbol", header: "Broker symbol", cell: (q) => <span className="font-mono text-xs text-ink-3">{q.broker_symbol ?? "—"}</span>, hideBelow: "md" },
                  { key: "bid", header: "Bid", align: "right", cell: (q) => <span className="num text-ink">{formatPrice(q.bid, q.instrument)}</span> },
                  { key: "ask", header: "Ask", align: "right", cell: (q) => <span className="num text-ink">{formatPrice(q.ask, q.instrument)}</span> },
                  { key: "spread", header: "Spread", align: "right", cell: (q) => <span className="num">{formatPrice(q.spread, q.instrument)}</span> },
                  { key: "time", header: "Quote time", cell: (q) => <Timestamp iso={q.quote_time} relative={false} />, hideBelow: "lg" },
                  { key: "age", header: "Age", align: "right", cell: (q) => <span className="num">{formatDuration(q.age_seconds)}</span> },
                  { key: "limit", header: "Limit", align: "right", cell: (q) => <span className="num text-xs text-ink-3">{q.threshold_seconds === null ? DASH : `${q.threshold_seconds}s`}</span>, hideBelow: "lg" },
                  { key: "fresh", header: "Freshness", cell: (q) => <FreshnessBadge freshness={q.freshness} detail={q.freshness_detail ?? q.error} /> },
                  {
                    key: "why", header: "Detail", wrap: true, hideBelow: "md",
                    cell: (q) => (
                      <span className="text-xs text-ink-3">
                        {q.freshness === "fresh" ? DASH : q.freshness_detail ?? q.error ?? DASH}
                        {q.freshness === "market_closed" && q.next_open_at && <> · opens <Timestamp iso={q.next_open_at} /></>}
                      </span>
                    ),
                  },
                  { key: "origin", header: "Origin", cell: (q) => <OriginBadge origin={q.origin} /> },
                ]}
              />
              </>
            )}
          </QueryView>
        </Card>
        {selected ? <QuoteHistory instrument={selected} /> : <p className="text-[11px] text-ink-3">Select an instrument to chart its recorded quotes.</p>}
        <SpecsCard />
        <Grid className="xl:grid-cols-2">
          <PositionsCard />
          <DealsCard />
        </Grid>
        <SignalPaperCard />
        <PaperCard />
      </div>
    </>
  );
}

function MarketSummary({ market }: { market: MarketView }) {
  const counts = market.summary ?? {};
  const order = ["fresh", "stale", "market_closed", "unavailable"] as const;
  return (
    <div className="space-y-2 border-b border-line px-3 py-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {order.filter((k) => counts[k]).map((k) => (
          <span key={k} className="inline-flex items-center gap-1"><FreshnessBadge freshness={k} /> <span className="num">{counts[k]}</span></span>
        ))}
        {!order.some((k) => counts[k]) && <span>No instruments monitored.</span>}
      </div>
      <ServerTimeNotice serverTime={market.server_time} />
    </div>
  );
}

/** What the gateway reports about the trade server's clock (MT5 times are in the server's zone). */
export function ServerTimeNotice({ serverTime }: { serverTime: ServerTime | null | undefined }) {
  if (!serverTime) return null;
  if (serverTime.warning) {
    return <Notice tone="bad" title="Broker server time looks wrong">{serverTime.warning}. Quotes from the future are shown as UNAVAILABLE, never as prices.</Notice>;
  }
  if (serverTime.offset_source === "auto_unverified") {
    return (
      <Notice tone="warn" title="Broker server offset not verified">
        The gateway could not detect the trade server's UTC offset ({serverTime.detail ?? "no recent ticks"}) and uses {formatUtcOffset(serverTime.configured_offset_hours)}.
        Restart it with an explicit <code>--server-offset-hours</code> (MetaQuotes-Demo: 2 in winter, 3 in summer) or <code>auto</code> while the market is open.
      </Notice>
    );
  }
  return (
    <p className="text-[11px] text-ink-3">
      Broker server time: {formatUtcOffset(serverTime.configured_offset_hours)} ({serverTime.offset_source === "auto" ? "auto-detected" : "configured"}); converted to UTC by the gateway.
    </p>
  );
}

export function BrokerCard() {
  const broker = useBroker();
  return (
    <QueryView query={broker}>
      {(b) => (
        <Grid className="lg:grid-cols-3">
          <Card title="Broker connection" actions={<StatusPill state={b.state} />}>
            <KeyValue
              items={[
                ["Access", <Badge key="ro" tone="info">READ-ONLY</Badge>],
                ["Configured", b.configured ? "yes" : "no — set MAQ_GATEWAY_URL and MAQ_GATEWAY_TOKEN"],
                ["Transport", b.endpoint_transport ? titleCase(b.endpoint_transport) : DASH],
                ["Last success", <Timestamp key="l" iso={b.last_ok_at} />],
                ["Latency", formatLatency(b.latency_ms)],
                ["MT5 terminal", b.terminal_connected === null ? "unknown" : b.terminal_connected ? "connected to trade server" : "NOT connected to trade server"],
                ["Gateway", b.gateway_version ? `v${b.gateway_version} · ${b.gateway_platform ?? "OS ?"} · execution ${b.gateway_execution ?? "?"}` : DASH],
                ["Server time", b.server_time ? `${formatUtcOffset(b.server_time.configured_offset_hours)} (${b.server_time.offset_source.replace("_", " ")})` : DASH],
                ["Failures", b.consecutive_failures ? <span key="f" className="text-amber-500">{b.consecutive_failures} · retry <Timestamp iso={b.next_retry_at} /></span> : "0"],
                ["Detail", b.detail ?? DASH],
              ]}
            />
            {b.endpoint_warning && <div className="mt-2"><Notice tone="warn" title="Unencrypted link">{b.endpoint_warning}</Notice></div>}
          </Card>
          <Card title="Account" subtitle="Read from the broker; never edited here" actions={b.account ? <OriginBadge origin={b.account.origin} /> : <OriginBadge origin="unavailable" />} className="lg:col-span-2">
            {b.account ? (
              <>
                {b.account.kind !== "demo" && <div className="mb-3"><Notice tone="bad" title={`${b.account.kind.toUpperCase()} account`}>Shown read-only. Only DEMO accounts are ever eligible for execution.</Notice></div>}
                <Grid className="sm:grid-cols-2 xl:grid-cols-4">
                  <KeyValue items={[["Balance", <Money key="b" value={b.account.balance} currency={b.account.currency} origin={b.account.origin} />], ["Equity", <Money key="e" value={b.account.equity} currency={b.account.currency} origin={b.account.origin} />]]} />
                  <KeyValue items={[["Margin", <Money key="m" value={b.account.margin} origin={b.account.origin} />], ["Free margin", <Money key="f" value={b.account.margin_free} origin={b.account.origin} />]]} />
                  <KeyValue items={[["Margin level", b.account.margin_level === null ? DASH : `${formatNumber(b.account.margin_level, 0)}%`], ["Leverage", `1:${b.account.leverage}`]]} />
                  <KeyValue items={[["Login", <span key="l" className="font-mono">{b.account.login_masked ?? DASH}</span>], ["Server", b.account.server ?? DASH]]} />
                </Grid>
                <p className="mt-3 text-[11px] text-ink-3">As of <Timestamp iso={b.account.as_of} /> · broker allows trading: {b.account.trade_allowed_by_broker ? "yes" : "no"} · this platform: <strong>DISABLED</strong></p>
              </>
            ) : (
              <EmptyState title={b.state === "rejected" ? `${(b.rejected_account_kind ?? "non-demo").toUpperCase()} account rejected` : "No account data"}>
                {b.state === "rejected"
                  ? "Only DEMO accounts are monitored; nothing from this account is kept or shown."
                  : b.configured ? b.detail ?? "The gateway is not answering." : "No MT5 gateway is configured. The dashboard works without one."}
              </EmptyState>
            )}
          </Card>
        </Grid>
      )}
    </QueryView>
  );
}

export function SpecsCard() {
  const specs = useSpecs();
  const [diagnose, setDiagnose] = useState<string | null>(null);
  return (
    <Card title="Symbol specifications" subtitle="Read from the broker; shown only while a DEMO account is connected" padded={false}>
      <QueryView query={specs}>
        {(rows) => (
          <DataTable
            rows={rows}
            rowKey={(s) => s.instrument}
            dense
            columns={[
              { key: "instrument", header: "Instrument", cell: (s) => <span className="font-medium text-ink">{s.instrument}</span> },
              { key: "symbol", header: "Broker symbol", cell: (s) => <span className="font-mono text-xs">{s.broker_symbol ?? "—"}</span> },
              { key: "digits", header: "Digits", align: "right", cell: (s) => <span className="num">{s.digits ?? "—"}</span> },
              { key: "contract", header: "Contract", align: "right", cell: (s) => <span className="num">{formatNumber(s.contract_size, 0)}</span>, hideBelow: "sm" },
              { key: "volume", header: "Lots min / step / max", align: "right", cell: (s) => <span className="num text-xs">{s.available ? `${s.volume_min} / ${s.volume_step} / ${s.volume_max}` : "—"}</span>, hideBelow: "md" },
              { key: "ticksize", header: "Tick size", align: "right", cell: (s) => <span className="num">{s.tick_size ?? DASH}</span>, hideBelow: "lg" },
              { key: "tick", header: "Tick value", align: "right", hideBelow: "lg",
                cell: (s) => (
                  <span className="inline-flex items-center justify-end gap-1.5">
                    <span className="num">{formatNumber(s.tick_value, 4)}</span>
                    {s.tick_value_consistent === false && (
                      <Badge tone="bad" title={`tick size x contract = ${formatNumber(s.tick_value_contract ?? null, 4)}: sizing uses the larger of the two (the smaller volume)`}>
                        INCONSISTENT
                      </Badge>
                    )}
                  </span>
                ) },
              { key: "origin", header: "Origin", cell: (s) => <OriginBadge origin={s.origin} /> },
              { key: "diag", header: "", cell: (s) => s.available
                ? <Button onClick={() => setDiagnose(s.instrument)} title="Read-only: MT5's tick-value fields and order_calc_profit; no order">Diagnose</Button>
                : null },
            ]}
          />
        )}
      </QueryView>
      {diagnose && <DiagnosticsDialog instrument={diagnose} onClose={() => setDiagnose(null)} />}
    </Card>
  );
}

function DiagnosticsDialog({ instrument, onClose }: { instrument: string; onClose: () => void }) {
  const query = useQuery({ queryKey: ["symbol-diagnostics", instrument], queryFn: () => api.symbolDiagnostics(instrument), staleTime: 0 });
  return (
    <Modal title={`${instrument}: tick value diagnostics`} onClose={onClose} labelledBy="diag-title">
      <QueryView query={query}>
        {(d) => (
          <div className="space-y-3 text-xs">
            <p className={cx("rounded-md border p-2", d.matches.trade_tick_value === false ? "border-amber-500/40 text-amber-500" : "border-line text-ink-2")}>{d.verdict}</p>
            <KeyValue items={[
              ["trade_tick_value", String(d.fields.trade_tick_value ?? DASH)],
              ["trade_tick_value_profit / loss", `${d.fields.trade_tick_value_profit ?? DASH} / ${d.fields.trade_tick_value_loss ?? DASH}`],
              ["trade_tick_size · contract", `${d.fields.trade_tick_size ?? DASH} · ${d.fields.trade_contract_size ?? DASH}`],
              ["trade_calc_mode · currency_profit", `${d.fields.trade_calc_mode ?? DASH} · ${d.fields.currency_profit ?? DASH}`],
              ["tick size x contract", d.tick_value_contract === null ? DASH : formatNumber(d.tick_value_contract, 4)],
              ["MT5 order_calc_profit implies", d.tick_value_mt5_calc === null ? DASH : formatNumber(d.tick_value_mt5_calc, 4)],
            ]} />
            <table className="w-full text-right">
              <thead className="text-ink-3"><tr><th className="text-left">Side</th><th>Lots</th><th>Open → close</th><th>MT5 profit</th><th>Implied tick value</th></tr></thead>
              <tbody>
                {d.calc.map((r) => (
                  <tr key={`${r.side}-${r.volume}`} className="num">
                    <td className="text-left">{r.side}</td><td>{r.volume}</td>
                    <td>{formatPrice(r.price_open, instrument)} → {formatPrice(r.price_close, instrument)}</td>
                    <td>{r.profit === null ? (r.error ?? DASH) : formatNumber(r.profit, 2)}</td>
                    <td>{r.implied_tick_value === null ? DASH : formatNumber(r.implied_tick_value, 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-ink-3">The price moves {d.move} against each position. {d.note}.</p>
          </div>
        )}
      </QueryView>
    </Modal>
  );
}

function QuoteHistory({ instrument }: { instrument: string }) {
  const history = useMarketHistory(instrument);
  return (
    <Card title={`${instrument} · recorded quotes`} subtitle="Bid as read from the gateway (one point per poll)">
      <QueryView query={history}>
        {(rows) => (
          <LineChart
            label={`${instrument} bid`}
            digits={priceDigits(instrument)}
            series={[{ name: `${instrument} bid (${rows[0]?.data_origin ?? "unavailable"})`, className: "stroke-sky-400", points: rows.map((r) => ({ t: Date.parse(r.observed_at), v: r.bid })) }]}
          />
        )}
      </QueryView>
    </Card>
  );
}

export function PositionsCard() {
  const positions = usePositions();
  return (
    <Card title="Open positions" actions={positions.data && <OriginBadge origin={positions.data.origin} />} padded={false}>
      <QueryView query={positions}>
        {(p) =>
          p.available ? (
            <DataTable
              rows={p.items}
              rowKey={(r) => r.position_id}
              empty={<EmptyState title="No open positions" />}
              columns={[
                { key: "symbol", header: "Symbol", cell: (r) => <span className="font-medium text-ink">{r.symbol}</span> },
                { key: "side", header: "Side", cell: (r) => r.side },
                { key: "volume", header: "Lots", align: "right", cell: (r) => <span className="num">{formatNumber(r.volume)}</span> },
                { key: "open", header: "Open", align: "right", cell: (r) => <span className="num">{formatPrice(r.open_price, r.symbol)}</span> },
                { key: "sl", header: "SL", align: "right", cell: (r) => <span className="num">{formatPrice(r.sl, r.symbol)}</span> },
                { key: "tp", header: "TP", align: "right", cell: (r) => <span className="num">{formatPrice(r.tp, r.symbol)}</span> },
                { key: "pnl", header: "P&L", align: "right", cell: (r) => <Money value={r.profit} origin={p.origin} signed /> },
              ]}
            />
          ) : (
            <EmptyState title="Positions unknown">{p.detail} — an unknown portfolio is never shown as empty.</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

export function DealsCard() {
  const deals = useDeals();
  return (
    <Card title="Closed positions (7 days)" actions={deals.data && <OriginBadge origin={deals.data.origin} />} padded={false}>
      <QueryView query={deals}>
        {(d) =>
          d.available ? (
            <DataTable
              rows={d.items}
              rowKey={(r) => `${r.position_id}-${r.close_time}`}
              dense
              empty={<EmptyState title="No closed positions in the last 7 days" />}
              columns={[
                { key: "closed", header: "Closed", cell: (r) => <Timestamp iso={r.close_time} /> },
                { key: "symbol", header: "Symbol", cell: (r) => r.symbol },
                { key: "side", header: "Side", cell: (r) => r.side },
                { key: "volume", header: "Lots", align: "right", cell: (r) => <span className="num">{formatNumber(r.volume)}</span> },
                { key: "profit", header: "Profit", align: "right", cell: (r) => <Money value={r.profit} origin={d.origin} signed /> },
                { key: "reason", header: "Reason", cell: (r) => titleCase(r.reason), hideBelow: "md" },
              ]}
            />
          ) : (
            <EmptyState title="Deal history unavailable">{d.detail}</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

const REASONS: Record<string, string> = {
  take_profit: "Take profit", stop_loss: "Stop loss", expired: "Time limit", opposite_signal: "Opposite signal",
};

/** PAPER positions opened from approved real AI signals (plan step 3). Never broker orders. */
function SignalPaperCard() {
  const paper = useSignalPaper();
  return (
    <Card title="Signal paper trading" subtitle="Approved real AI signals, simulated on live DEMO quotes — never sent to a broker"
      actions={<OriginBadge origin="paper" />} padded={false}>
      <QueryView query={paper}>
        {(p) => p.open.length === 0 && p.closed_trades === 0 && !(p.excluded?.length) ? (
          <div className="p-4">
            <EmptyState title="No signal paper positions yet" compact>
              A real analysis whose final signal is BUY or SELL (two agreeing agents, approved by the risk layer) opens one here.
            </EmptyState>
          </div>
        ) : (
          <div>
            <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
              <KeyValue items={[["Balance", <Money key="b" value={p.balance} origin="paper" />]]} />
              <KeyValue items={[["Realized P&L", <Money key="r" value={p.realized_pnl} origin="paper" signed />]]} />
              <KeyValue items={[["Closed", p.closed_trades]]} />
              <KeyValue items={[["Win rate", p.win_rate === null ? DASH : formatPercent(p.win_rate)]]} />
              <KeyValue items={[["Open", p.open.length]]} />
            </div>
            {p.risk && (
              <p className="border-b border-line px-4 py-2 text-xs text-ink-3" title="F17-B1: the PAPER risk guards (daily loss, trades per day, open positions and risk, drawdown) read only this ledger; trades placed by hand on the DEMO account never count.">
                PAPER risk ({p.risk.day} UTC): P&L today <Money value={p.risk.pnl_today} origin="paper" signed />
                {p.risk.pnl_today_fraction !== null && <> ({formatPercent(p.risk.pnl_today_fraction, 2)})</>}
                {" · "}trades today {p.risk.trades_today}
                {" · "}open {p.risk.open_positions} at risk {formatNumber(p.risk.open_risk, 2)}
                {p.risk.open_risk_fraction !== null && <> ({formatPercent(p.risk.open_risk_fraction, 2)})</>}
                {" · "}drawdown {formatPercent(p.risk.drawdown, 2)}
              </p>
            )}
            {(p.equity_curve?.length ?? 0) >= 2 && (
              <div className="border-b border-line p-4">
                <EquityChart points={p.equity_curve!} marks={p.equity_marks ?? []} baseline={p.initial_balance} height={200} />
              </div>
            )}
            <DataTable
              rows={[...p.open, ...p.recent_closed]}
              rowKey={(t) => t.id}
              dense
              columns={[
                { key: "opened", header: "Opened", cell: (t) => <Timestamp iso={t.opened_at} /> },
                { key: "instrument", header: "Instrument", cell: (t) => <span className="font-medium text-ink">{t.instrument}</span> },
                { key: "side", header: "Side", cell: (t) => <ActionBadge action={t.side} /> },
                { key: "volume", header: "Lots", align: "right", cell: (t) => <span className="num">{t.volume}</span> },
                { key: "entry", header: "Entry", align: "right", cell: (t) => <span className="num">{formatPrice(t.entry_price, t.instrument)}</span> },
                { key: "sl", header: "SL / TP", align: "right", hideBelow: "md",
                  cell: (t) => <span className="num text-xs">{formatPrice(t.stop_loss, t.instrument)} / {t.take_profit === null ? DASH : formatPrice(t.take_profit, t.instrument)}</span> },
                { key: "status", header: "Status", cell: (t) => t.status === "open"
                  ? <span className="text-xs">open · until <Timestamp iso={t.expires_at} /></span>
                  : <span className="text-xs">{REASONS[t.close_reason ?? ""] ?? t.close_reason} at {t.exit_price === null ? DASH : formatPrice(t.exit_price, t.instrument)}
                      {t.sizing?.exit_slippage != null && Math.abs(t.sizing.exit_slippage) > 0 && (
                        <span className={t.sizing.exit_slippage > 0 ? "text-amber-500" : "text-ink-3"}> · slippage {formatPrice(t.sizing.exit_slippage, t.instrument)}</span>
                      )}
                    </span> },
                { key: "risk", header: "Risk at SL", align: "right", hideBelow: "lg",
                  cell: (t) => t.sizing?.loss_at_stop == null ? <span className="text-xs text-ink-3">{DASH}</span> : (
                    <span className="num text-xs" title={[
                      `contract ${t.sizing.contract_size ?? "?"} · tick ${t.sizing.tick_size ?? "?"} · tick value used ${t.sizing.tick_value_used ?? "?"} (reported ${t.sizing.tick_value_reported ?? "?"}; ${t.sizing.tick_value_source ?? "?"})`,
                      `SL distance ${t.sizing.proposed_sl_distance ?? "?"} (minimum ${t.sizing.minimum_sl_distance ?? "?"}) · spread ${t.sizing.spread_at_entry ?? "?"} · ATR(14) ${t.sizing.atr_at_entry ?? "?"}`,
                      ...(t.sizing.structure_stop ? [t.sizing.structure_stop.adjusted
                        ? `Structure stop: widened to ${t.sizing.used_sl_distance ?? "?"} beyond the swing at ${t.sizing.structure_stop.level?.price ?? "?"} (size reduced)`
                        : `Structure stop: kept (${t.sizing.structure_stop.level ? `swing at ${t.sizing.structure_stop.level.price}` : t.sizing.structure_stop.note ?? "no swing"})`] : []),
                    ].join("\n")}>
                      {formatNumber(t.sizing.loss_at_stop, 2)} ({t.sizing.risk_pct == null ? DASH : formatPercent(t.sizing.risk_pct, 2)})
                    </span>
                  ) },
                { key: "pnl", header: "P&L", align: "right", cell: (t) => <Money value={t.profit} origin="paper" signed /> },
              ]}
            />
            {(p.excluded?.length ?? 0) > 0 && (
              <p className="px-4 pt-2 text-[11px] text-amber-500">
                {p.excluded!.length} position(s) left out of every statistic (sized before the tick-value check): {p.excluded!.map((t) => `${t.side} ${t.volume} ${t.instrument}`).join(", ")}.
              </p>
            )}
            <p className="px-4 py-2 text-[11px] text-ink-3">{p.notice} Open positions show the unrealized result at the last fresh price.</p>
          </div>
        )}
      </QueryView>
    </Card>
  );
}

function PaperCard() {
  const paper = usePaper();
  return (
    <Card title="Paper-trading results" subtitle="Simulated by scripts/run_paper_cycle.py — not broker results" actions={<OriginBadge origin="paper" />} padded={false}>
      <QueryView query={paper}>
        {(p) =>
          p.available ? (
            <div>
              <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
                <KeyValue items={[["Initial", <Money key="i" value={p.initial_balance} origin="paper" />]]} />
                <KeyValue items={[["Balance", <Money key="b" value={p.balance} origin="paper" />]]} />
                <KeyValue items={[["Equity", <Money key="e" value={p.equity} origin="paper" />]]} />
                <KeyValue items={[["Realized P&L", <Money key="r" value={p.realized_pnl} origin="paper" signed />]]} />
                <KeyValue items={[["Updated", <Timestamp key="u" iso={p.updated_at} />]]} />
              </div>
              <DataTable
                rows={[...p.open_orders, ...p.recent_closed]}
                rowKey={(o) => o.id}
                dense
                columns={[
                  { key: "status", header: "Status", cell: (o) => <Badge tone={o.status === "open" ? "info" : "neutral"}>{o.status.toUpperCase()}</Badge> },
                  { key: "instrument", header: "Instrument", cell: (o) => o.instrument },
                  { key: "side", header: "Side", cell: (o) => o.side },
                  { key: "volume", header: "Lots", align: "right", cell: (o) => <span className="num">{formatNumber(o.volume)}</span> },
                  { key: "entry", header: "Entry", align: "right", cell: (o) => <span className="num">{formatPrice(o.entry_price, o.instrument)}</span> },
                  { key: "exit", header: "Exit", align: "right", cell: (o) => <span className="num">{formatPrice(o.exit_price, o.instrument)}</span> },
                  { key: "profit", header: "Profit", align: "right", cell: (o) => <Money value={o.profit} origin="paper" signed /> },
                  { key: "origin", header: "Origin", cell: (o) => <OriginBadge origin={o.data_origin} /> },
                ]}
              />
            </div>
          ) : (
            <EmptyState title="No paper-trading results yet">{p.note}</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}
