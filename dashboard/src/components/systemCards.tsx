// The cards of the System page (Figma V3.1): the two terminals and what each serves, the two source charts, services, host, backups, the PAPER
// fills of every book and the release. Read only; what the server does not report is a dash.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import type { ReactNode } from "react";
import { api } from "../api/client";
import { useTradeChart, type ChartPosition } from "../api/charts";
import { useBroker, useCryptoPaper, useLiveTicks, useMarketState, useRefresh, useStrategyRouter } from "../api/hooks";
import { useScalping } from "../api/scalping";
import type { BackupStatus, Health, SignalPaperView } from "../api/types";
import { closedAt } from "../pages/Overview";
import { DASH, formatLatency, formatNumber, formatPrice, titleCase } from "../lib/format";
import { useT } from "../lib/i18n";
import { useSamples } from "../lib/samples";
import { protocolNumber } from "../lib/scalpProtocols";
import { useServerText } from "../lib/serverText";
import { statusStyle } from "../lib/status";
import { accountType, terminalTitle } from "../lib/terminals";
import { LINK } from "./enginePanels";
import { Pairs, sourceState, StateWord } from "./kitV31";
import { Lines } from "./Lines";
import { SCALPING_TERMINAL } from "./scalpingOverview";
import { ToolTable } from "./ToolTable";
import { Card, cx, DataTable, EmptyState, Notice, NoRows, QueryView, StatusDot } from "./ui";

const XAUUSD = "XAUUSD";
const mono = "font-mono text-xs text-ink-3";

function useSources() {
  const market = useMarketState().data, broker = useBroker().data;
  const own = useLiveTicks(30_000, SCALPING_TERMINAL).data, first = useLiveTicks(30_000, "primary").data;
  const scalping = useScalping(15_000).data;
  const quote = market?.instruments.find((q) => q.instrument === XAUUSD);
  const tick = own?.ticks.find((q) => q.instrument === XAUUSD);
  const since = (iso: string | null | undefined) => (iso ? Math.max(0, (Date.now() - Date.parse(iso)) / 1000) : null);
  return { broker, own, first, scalping, quote, tick, quoteAge: since(first?.ticks.find((q) => q.instrument === XAUUSD)?.time), tickAge: scalping?.tick_stream?.connected ? since(scalping.last_tick_at ?? tick?.time) : since(tick?.time) };
}

export function TerminalsTable() {
  const t = useT();
  const query = useQuery({ queryKey: ["terminals"], queryFn: api.terminals, refetchInterval: useRefresh() });
  const { broker, own, first, scalping, quote, tick, quoteAge, tickAge } = useSources();
  const pricing = useTradeChart("scalping", 60_000).data?.source.terminal_id;
  const running = scalping?.status === "running";
  const active = protocolNumber(scalping?.experiment?.protocol_sha256) ?? DASH, offered = protocolNumber(scalping?.protocol.sha256) ?? DASH;
  const serves = (id: string) => (id === "primary"
    ? t(running && pricing === "primary" ? "Intraday prices; Scalping protocol {p} prices" : "Intraday prices", { p: active })
    : running && pricing === id ? t("Scalping protocol {p} prices", { p: active }) : t("Scalping terminal: would price protocol {p}", { p: offered }));
  const state = (id: string) => (id === "primary" ? sourceState(broker?.state, quote?.freshness) : sourceState(own?.state, tick?.freshness));
  const age = (id: string) => (id === "primary" ? quoteAge : tickAge);
  return (
    <Card title="Terminals and account assignments" subtitle="two terminals, two engines" padded={false} actions={<Link to="/terminals" className={LINK}>{t("Accounts and terminals")}</Link>}>
      <QueryView query={query}>{(data) => (
        <DataTable rows={data.terminals.filter((r) => r.installed)} rowKey={(r) => r.terminal_id} columns={[
          { key: "t", header: "Terminal", cell: (r) => `${terminalTitle(t, r.terminal_id, r.binding?.login_masked ?? r.monitor?.identity?.login_masked)} · ${r.terminal_id}` },
          { key: "acc", header: "Account", cell: (r) => {
            const login = r.binding?.login_masked ?? r.monitor?.identity?.login_masked;
            const type = accountType((r.terminal_id === "primary" ? first : own)?.source?.account_type);
            const wrong = r.identity.status !== "verified";
            return <span title={r.identity.detail}>{[login ? `•••${login.slice(-3)}` : DASH, type].filter(Boolean).join(" · ")}{wrong && <span className="text-amber-400"> · {t(titleCase(r.identity.status))}</span>}</span>;
          } },
          { key: "srv", header: "Serves", cell: (r) => serves(r.terminal_id) },
          { key: "st", header: "State", cell: (r) => <StateWord state={state(r.terminal_id)} /> },
          { key: "age", header: "Quote / tick age", align: "right", cell: (r) => <span className="num">{age(r.terminal_id) === null ? DASH : `${formatNumber(age(r.terminal_id), r.terminal_id === "primary" ? 0 : 1)} s`}</span> },
          { key: "img", header: "Gateway image", cell: (r) => <span className={mono}>{r.monitor?.gateway_version ? `v${r.monitor.gateway_version}` : DASH}</span> },
          { key: "dst", header: "Clock change fix", cell: () => <span className="text-ink-3" title={t("The server does not report it yet.")}>{DASH}</span> },
        ]} />
      )}</QueryView>
    </Card>
  );
}

/** The two source charts. The server keeps no history of either: the lines hold what this tab has read since it was opened, and say so. */
export function SourceCharts() {
  const t = useT();
  const { broker, first, own, scalping } = useSources();
  // the age of the quote at the moment it was read, not the time since the last read
  const read = first?.observed_at, quoted = first?.ticks.find((q) => q.instrument === XAUUSD)?.time;
  const ages = useSamples("quote-age:primary", read && quoted ? Math.max(0, (Date.parse(read) - Date.parse(quoted)) / 1000) : null, read);
  const stream = scalping?.tick_stream;
  const p50 = stream?.hour.gateway_to_decision_ms.p50;
  const latency = useSamples("tick-latency:ea-scalping", p50, stream?.connected ? scalping?.last_tick_at : null);
  const seen = (points: Array<{ t: number }>) => (points[0] ? t("since {t} UTC, as this page read it", { t: new Date(points[0].t).toISOString().slice(11, 16) }) : t("from the moment this page was opened"));
  const { audit } = stream?.hour ?? { audit: undefined };
  return (
    <div className="grid gap-4 2xl:grid-cols-2">
      <Card title={`${terminalTitle(t, "primary", first?.source?.account_login_masked ?? broker?.account?.login_masked)} · ${t("quote age")}`} subtitle={`${t("seconds")} · ${seen(ages)}`}>
        <Lines label={t("quote age")} height={150} unit=" s" legend={false} limit={{ v: 5, label: t("limit {v} s", { v: 5 }) }} series={[{ name: t("Quote age"), color: "var(--engine-intraday)", points: ages, area: true }]} />
      </Card>
      <Card title={`${terminalTitle(t, SCALPING_TERMINAL, own?.source?.account_login_masked)} · ${t("tick latency")}`} subtitle={`${t("p50 ms of the running hour")} · ${seen(latency)}`}>
        <Lines label={t("tick latency")} height={150} unit=" ms" legend={false} series={[{ name: "p50", color: "var(--engine-scalping)", points: latency, area: true }]} />
        {stream && <p className="mt-2 text-xs text-ink-3">{t("this hour: {n} ticks · p50 {a} · p95 {b} · p99 {c} · broker to here p50 {d}", {
          n: stream.hour.ticks.toLocaleString("en-US"), a: formatLatency(p50 ?? null), b: formatLatency(stream.hour.gateway_to_decision_ms.p95 ?? null), c: formatLatency(stream.hour.gateway_to_decision_ms.p99 ?? null), d: formatLatency(stream.hour.broker_to_api_ms.p50 ?? null) })}
          {audit?.expected ? ` · ${t("{m} of {n} ticks missing", { m: audit.missing ?? 0, n: audit.expected.toLocaleString("en-US") })}` : ""}{stream.problem ? ` · ${t("Not live")}` : ""}</p>}
      </Card>
    </div>
  );
}

export function ServicesCard({ health: h, className }: { health: Health; className?: string }) {
  const t = useT();
  const st = useServerText();
  return (
    <Card title="Services" padded={false} className={className}>
      <ul className="divide-y divide-line">
        {h.components.map((c) => (
          <li key={c.name} className="grid min-h-11 grid-cols-[auto_auto_minmax(0,1fr)] items-center gap-3 px-4 py-2.5 text-[13px]" title={c.detail ? st(c.detail, c.detail_msg) : undefined}>
            <StatusDot tone={statusStyle(c.state).tone} />
            <span className="font-medium text-ink">{t(titleCase(c.name).replace("Mt5 Gateway", "MT5 gateway"))}<span className="sr-only"> · {t(statusStyle(c.state).label)}</span></span>
            <span className={cx(mono, "truncate text-right", statusStyle(c.state).tone === "bad" && "text-rose-400")}>{c.detail ? st(c.detail, c.detail_msg) : t(statusStyle(c.state).label)}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

const SQUARE: Partial<Record<BackupStatus, string>> = { SUCCESS: "bg-emerald-500/50", FAILED: "bg-rose-500/80" };
export function BackupsCard({ className }: { className?: string }) {
  const t = useT();
  const query = useQuery({ queryKey: ["backup-status"], queryFn: api.backupStatus, refetchInterval: useRefresh() });
  const data = query.isError ? undefined : query.data;
  const last = [...(data?.history ?? [])].slice(0, 10).reverse();
  const good = data?.backup.integrity;
  return (
    <Card title="Verified local backups" subtitle="off-VM copies are out of scope" className={className}>
      {data ? <>
        {last.length > 0 && <div className="mb-3 grid grid-cols-10 gap-1" role="img" aria-label={t("The last {n} backups: {ok} succeeded", { n: last.length, ok: last.filter((r) => r.status === "SUCCESS").length })}>
          {last.map((r, i) => <span key={r.attempted_at ?? i} title={`${closedAt(r.attempted_at)} UTC · ${t(titleCase(r.status))}`} className={cx("h-8 rounded", SQUARE[r.status] ?? "bg-field")} />)}
        </div>}
        <Pairs items={[
          ["Last backup", data.backup.succeeded_at ? `${closedAt(data.backup.succeeded_at)} UTC` : DASH],
          ["Integrity", good ? <span className={good === "VERIFIED" ? "text-emerald-400" : "text-rose-400"}>{t(good === "VERIFIED" ? "Verified" : "Failed")}</span> : DASH],
          ["Restore test", <span title={t("The server does not report it yet.")}>{DASH}</span>],
          ["Size", data.backup.size_bytes ? `${formatNumber(data.backup.size_bytes / 1e9, 2)} GB` : DASH],
          ["Next scheduled backup", data.next_at ? `${closedAt(data.next_at)} UTC` : DASH],
        ]} />
      </> : <EmptyState compact title={query.isError ? "Backup state could not be read" : "Loading"} />}
    </Card>
  );
}

interface Fill { key: string; at: string; book: string; symbol: string; side: string; size: number | null; price: number | null; source: string; kind: string }
const cryptoFills = (view: SignalPaperView | undefined, book: string): Fill[] => (view ? [...view.open, ...view.recent_closed] : []).flatMap((p) => [
  { key: `${p.id}-in`, at: p.opened_at, book, symbol: p.instrument, side: p.side, size: p.volume, price: p.entry_price, source: "Binance Spot", kind: "entry" },
  ...(p.closed_at ? [{ key: `${p.id}-out`, at: p.closed_at, book, symbol: p.instrument, side: p.side === "BUY" ? "SELL" : "BUY", size: p.volume, price: p.exit_price, source: "Binance Spot", kind: "exit" }] : []),
]);
/** The Execution Monitor and how much it runs now. */
function ExecutionsLink() {
  const t = useT();
  const n = useQuery({ queryKey: ["executions-active"], queryFn: api.executionsActive, refetchInterval: 60_000 }).data?.active;
  return <Link to="/executions" className={LINK} data-testid="active-executions">{t("Research and AI executions")}{n ? ` · ${t("{n} executing", { n })}` : ""}</Link>;
}
/** Every recorded virtual fill the ledgers still list, newest first: the entry and the exit of a position are two rows. */
export function PaperExecutions() {
  const t = useT();
  const reads = [useTradeChart("intraday", 30_000), useTradeChart("scalping", 30_000)] as const;
  const books = [useCryptoPaper("binance_rule", 60_000), useCryptoPaper("binance_veto", 60_000), useCryptoPaper("binance_spot", 60_000)] as const;
  const intraday = reads[0].data, scalping = reads[1].data, rule = books[0].data, veto = books[1].data, ai = books[2].data;
  const all = [...reads, ...books];
  const from = (p: ChartPosition, book: string, symbol: string): Fill[] => {
    const source = p.source.terminal_id ? terminalTitle(t, p.source.terminal_id, p.source.account_login_masked) : DASH;
    const base = { book, symbol, size: p.volume, source };
    return [
      ...(p.opened_at && p.status !== "reserved" ? [{ ...base, key: `${p.id}-in`, at: p.opened_at, side: p.side, price: p.entry_price, kind: "entry" }] : []),
      ...(p.closed_at ? [{ ...base, key: `${p.id}-out`, at: p.closed_at, side: p.side === "BUY" ? "SELL" : "BUY", price: p.exit_price, kind: "exit" }] : []),
    ];
  };
  const crypto = t("Crypto PAPER");
  const rows = [
    ...(intraday?.positions ?? []).flatMap((p) => from(p, t("Intraday PAPER"), intraday!.instrument)), ...(scalping?.positions ?? []).flatMap((p) => from(p, t("Scalping Experimental PAPER"), scalping!.instrument)),
    ...cryptoFills(rule, `${crypto} · ${t("Trend rule")}`), ...cryptoFills(veto, `${crypto} · ${t("Rule + AI veto")}`), ...cryptoFills(ai, `${crypto} · ${t("AI-first")}`),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return (
    <Card title="PAPER executions" subtitle="all books · virtual fills only, nothing reaches a broker" padded={false} actions={<ExecutionsLink />}>
      {rows.length > 0 && all.some((q) => q.isError) && <div className="p-4 pb-0"><Notice tone="warn" title="A PAPER ledger could not be read: its fills may be missing or old here" /></div>}
      <ToolTable id="paper-executions" rows={rows} rowKey={(r) => r.key} pageSize={6} search={(r) => `${r.book} ${r.symbol} ${r.side} ${r.source}`} empty={<NoRows reads={all} title="No PAPER execution recorded" />} columns={[
        { key: "t", header: "UTC", cell: (r) => <span className="num">{closedAt(r.at)}</span> },
        { key: "b", header: "Book", cell: (r) => r.book },
        { key: "sym", header: "Symbol", cell: (r) => r.symbol },
        { key: "side", header: "Side", cell: (r) => <>{r.side} <span className="text-ink-3">· {t(r.kind)}</span></> },
        { key: "size", header: "Size", align: "right", cell: (r) => <span className="num font-medium">{r.size ?? DASH}</span> },
        { key: "px", header: "Price", align: "right", cell: (r) => <span className="num font-medium">{formatPrice(r.price, r.symbol)}</span> },
        { key: "src", header: "Price source", cell: (r) => r.source },
      ]} />
    </Card>
  );
}

export function ReleaseCard({ health: h, className }: { health: Health; className?: string }) {
  const t = useT();
  const locks = useStrategyRouter().data?.locks;
  const word = (v: boolean) => (v ? "True" : "False");
  const image = (name: string): [ReactNode, ReactNode] => [<span key={name}>{t("Image")} <span className="font-mono text-xs">{name}</span></span>, <span key="v" title={t("The server does not report it yet.")}>{DASH}</span>];
  return (
    <Card title="Release identity" className={className}>
      <Pairs items={[
        ["Release", h.build?.build ?? h.version],
        ["Commit", <span key="c" className="font-mono text-xs">{h.build?.short_commit ?? DASH}</span>],
        image("api"), image("worker"), image("sandbox"),
        ["Schema", <span key="s" className="font-mono text-xs">{h.schema_revision ?? DASH}</span>],
        ["Execution locks", <span key="l" className="font-mono text-xs">{locks ? `${word(locks.broker_writes_locked)} / ${word(locks.manual_demo_writes_enabled)} / ${word(locks.auto_demo_writes_enabled)}` : DASH}</span>],
      ]} />
    </Card>
  );
}
