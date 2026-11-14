import { useState } from "react";
import { useBroker, useDeals, useMarket, useMarketHistory, usePaper, usePositions } from "../api/hooks";
import type { QuoteView } from "../api/types";
import { LineChart } from "../components/LineChart";
import {
  Badge,
  Card,
  cx,
  DataTable,
  EmptyState,
  Grid,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatDuration, formatLatency, formatMoney, formatNumber, formatPrice, formatSigned, priceDigits, titleCase } from "../lib/format";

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
        <Card title="Instruments" subtitle={market.data ? `Quotes older than ${market.data.stale_after_seconds}s are marked STALE` : undefined} padded={false}>
          <QueryView query={market}>
            {(data) => (
              <DataTable
                rows={data.instruments}
                rowKey={(q) => q.instrument}
                onRowClick={(q) => setSelected(q.instrument === selected ? undefined : q.instrument)}
                columns={[
                  { key: "instrument", header: "Instrument", cell: (q) => <span className={cx("font-medium", q.instrument === selected ? "text-accent" : "text-ink")}>{q.instrument}</span> },
                  { key: "bid", header: "Bid", align: "right", cell: (q) => <span className="num text-ink">{formatPrice(q.bid, q.instrument)}</span> },
                  { key: "ask", header: "Ask", align: "right", cell: (q) => <span className="num text-ink">{formatPrice(q.ask, q.instrument)}</span> },
                  { key: "spread", header: "Spread", align: "right", cell: (q) => <span className="num">{formatPrice(q.spread, q.instrument)}</span> },
                  { key: "time", header: "Quote time", cell: (q) => <Timestamp iso={q.quote_time} relative={false} /> },
                  { key: "age", header: "Age", align: "right", cell: (q) => <span className="num">{formatDuration(q.age_seconds)}</span> },
                  { key: "fresh", header: "Freshness", cell: (q) => <FreshnessBadge quote={q} /> },
                  { key: "origin", header: "Origin", cell: (q) => <OriginBadge origin={q.origin} /> },
                ]}
              />
            )}
          </QueryView>
        </Card>
        {selected && <QuoteHistory instrument={selected} />}
        <Grid className="xl:grid-cols-2">
          <PositionsCard />
          <DealsCard />
        </Grid>
        <PaperCard />
      </div>
    </>
  );
}

function FreshnessBadge({ quote }: { quote: QuoteView }) {
  if (quote.freshness === "fresh") return <Badge tone="ok">FRESH</Badge>;
  if (quote.freshness === "stale") return <Badge tone="warn" title="Older than the stale threshold or kept from before a disconnect">STALE</Badge>;
  return <Badge tone="neutral" title={quote.error ?? undefined}>UNAVAILABLE</Badge>;
}

function BrokerCard() {
  const broker = useBroker();
  return (
    <QueryView query={broker}>
      {(b) => (
        <Grid className="lg:grid-cols-3">
          <Card title="Broker connection" actions={<StatusPill state={b.state} />}>
            <KeyValue
              items={[
                ["Venue", b.venue],
                ["Configured", b.configured ? "yes" : "no — set MAQ_GATEWAY_URL and MAQ_GATEWAY_TOKEN"],
                ["Last success", <Timestamp key="l" iso={b.last_ok_at} />],
                ["Latency", formatLatency(b.latency_ms)],
                ["Gateway", b.gateway_version ? `v${b.gateway_version} · execution ${b.gateway_execution ?? "?"}` : DASH],
                ["Detail", b.detail ?? DASH],
              ]}
            />
          </Card>
          <Card title="Account" subtitle="Read from the broker; never edited here" actions={b.account ? <OriginBadge origin={b.account.origin} /> : <OriginBadge origin="unavailable" />} className="lg:col-span-2">
            {b.account ? (
              <>
                {b.account.kind !== "demo" && <div className="mb-3"><Notice tone="bad" title={`${b.account.kind.toUpperCase()} account`}>Shown read-only. Only DEMO accounts are ever eligible for execution.</Notice></div>}
                <Grid className="grid-cols-2 md:grid-cols-4">
                  <KeyValue items={[["Balance", <span key="b" className="num">{formatMoney(b.account.balance, b.account.currency)}</span>], ["Equity", <span key="e" className="num">{formatMoney(b.account.equity, b.account.currency)}</span>]]} />
                  <KeyValue items={[["Margin", <span key="m" className="num">{formatNumber(b.account.margin)}</span>], ["Free margin", <span key="f" className="num">{formatNumber(b.account.margin_free)}</span>]]} />
                  <KeyValue items={[["Margin level", b.account.margin_level === null ? DASH : `${formatNumber(b.account.margin_level, 0)}%`], ["Leverage", `1:${b.account.leverage}`]]} />
                  <KeyValue items={[["Login", <span key="l" className="font-mono">{b.account.login_masked ?? DASH}</span>], ["Server", b.account.server ?? DASH]]} />
                </Grid>
                <p className="mt-3 text-[11px] text-ink-3">As of <Timestamp iso={b.account.as_of} /> · broker allows trading: {b.account.trade_allowed_by_broker ? "yes" : "no"} · this platform: <strong>DISABLED</strong></p>
              </>
            ) : (
              <EmptyState title="No account data">{b.configured ? "The gateway is not answering." : "No MT5 gateway is configured. The dashboard works without one."}</EmptyState>
            )}
          </Card>
        </Grid>
      )}
    </QueryView>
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

function PositionsCard() {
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
                { key: "pnl", header: "P&L", align: "right", cell: (r) => <span className="num">{formatSigned(r.profit)}</span> },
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

function DealsCard() {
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
                { key: "profit", header: "Profit", align: "right", cell: (r) => <span className="num">{formatSigned(r.profit)}</span> },
                { key: "reason", header: "Reason", cell: (r) => titleCase(r.reason) },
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

function PaperCard() {
  const paper = usePaper();
  return (
    <Card title="Paper-trading results" subtitle="Simulated by scripts/run_paper_cycle.py — not broker results" actions={<OriginBadge origin="paper" />} padded={false}>
      <QueryView query={paper}>
        {(p) =>
          p.available ? (
            <div>
              <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
                <KeyValue items={[["Initial", <span key="i" className="num">{formatNumber(p.initial_balance)}</span>]]} />
                <KeyValue items={[["Balance", <span key="b" className="num">{formatNumber(p.balance)}</span>]]} />
                <KeyValue items={[["Equity", <span key="e" className="num">{formatNumber(p.equity)}</span>]]} />
                <KeyValue items={[["Realized P&L", <span key="r" className="num">{formatSigned(p.realized_pnl)}</span>]]} />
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
                  { key: "profit", header: "Profit", align: "right", cell: (o) => <span className="num">{formatSigned(o.profit)}</span> },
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
