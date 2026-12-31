// Scalping Experimental PAPER: fixed rules on a virtual account of its own. The figures are those of GET /scalping and its records; results of
// different evidence classes are never added up. The chart shows the terminal that prices the experiment, or the other one when the operator picks it.
import { useState } from "react";
import { Link } from "react-router";
import { useTradeChart, type ChartPosition } from "../api/charts";
import { useLiveTicks } from "../api/hooks";
import { useScalping, type ScalpingView, type ScalpPosition } from "../api/scalping";
import { closedAt } from "../pages/Overview";
import { DASH, formatNumber, formatPercent, formatPrice, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { protocolNumber } from "../lib/scalpProtocols";
import { useServerText } from "../lib/serverText";
import { accountType, shortName, terminalTitle } from "../lib/terminals";
import { ColumnChart } from "./Columns";
import { EvidenceMark, LINK } from "./enginePanels";
import { EquityChart } from "./EquityChart";
import { useSearchParam } from "./factory/Tabs";
import { Meter, TechDetails } from "./kit";
import { Code, Facts, Pairs, Seg, sourceState, StateWord, SumRow, TabCard } from "./kitV31";
import { MarketState } from "./marketState";
import { AccountCard, CLASSES, ClassBlock, CostsCard, ExperimentCard, Gates, NOTE, REASON, REFUSAL, ScalpingStops, STATUS, TickStreamCard, useCode } from "./scalping";
import { SCALPING_TERMINAL, useScalpingEquity } from "./scalpingOverview";
import { ToolTable } from "./ToolTable";
import { ChartCard, ChartNotices, EngineHead, OpenMini, useWorkspaceChart, XAUUSD } from "./workspace";
import { Card, cx, DataTable, EmptyState, Notice, NoRows, QueryView, Timestamp } from "./ui";

const TFS = ["M1", "M5", "M15"].map((x) => [x, x] as const);
const TF_KEY = "techi.charts.scalping.timeframe";
const usd = (v: number | null | undefined) => formatNumber(v, 2);
const tone = (v: number | null | undefined) => (v && v > 0 ? "text-emerald-400" : v && v < 0 ? "text-rose-400" : undefined);
const clock = (s: number | null | undefined) => (s == null ? DASH : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`);
const TABS = ["positions", "history", "performance", "refusals", "analytics", "protocol", "ticks"] as const;
type Tab = (typeof TABS)[number];
const px = (v: number | null) => <span className="num font-medium">{formatPrice(v, XAUUSD)}</span>;

export function ScalpingWorkspace() {
  const query = useScalping();
  return <QueryView query={query}>{(view) => <Workspace view={view} failed={query.isError} />}</QueryView>;
}

const known0 = (view: ScalpingView) => view.account.balance !== null;
function Workspace({ view, failed }: { view: ScalpingView; failed: boolean }) {
  const t = useT();
  const st = useServerText();
  const [timeframe, setTf] = useState(() => { try { const x = window.localStorage.getItem(TF_KEY); return TFS.some(([k]) => k === x) ? x! : "M1"; } catch { return "M1"; } });
  const setTimeframe = (x: string) => { setTf(x); try { window.localStorage.setItem(TF_KEY, x); } catch { /* private mode: this page only */ } };
  const [chosen, setChosen] = useState<string | null>(null);
  const [raw, setTab] = useSearchParam("tab");
  const tab: Tab = TABS.find((x) => x === raw) ?? "positions";
  const chart = useTradeChart("scalping");
  const pricing = chart.data?.source.terminal_id ?? null; // the terminal of the running or the last experiment, as the server says
  const shown = chosen ?? pricing;
  const c = useWorkspaceChart(chart, { portfolio: "scalping", instrument: XAUUSD, shown, timeframe, ema50: false, signals: true, levels: true });
  const own = useLiveTicks(60_000, SCALPING_TERMINAL).data; // its live ticks arrive on the event stream; this read is their base
  const { closes, read } = useScalpingEquity(view);
  const summed = known0(view) && read.data !== undefined && !read.isError;
  const working = view.status === "running" || view.closing_all || view.active.length > 0;
  // what applies now (the experiment's own, also while positions of a stopped run reach their exit), else the next activation's
  const cfg = view.config.active?.values ?? (working ? view.experiment?.config : null) ?? view.config.values;
  const r = view.risk;
  const known = known0(view);
  const running = view.status === "running";
  const number = protocolNumber(view.experiment?.protocol_sha256);
  const offered = protocolNumber(view.protocol.sha256);
  const open = view.active.filter((p) => p.status === "open");
  const today = new Date().toISOString().slice(0, 10);
  const booked = (reliable: boolean) => closes.filter((p) => p.closed_at!.slice(0, 10) === today && (p.evidence === "reliable") === reliable).reduce((a, p) => a + p.net!, 0);
  const login = (id: string) => [chart.data?.source, ...(chart.data?.positions ?? []).map((p) => p.source), id === SCALPING_TERMINAL ? own?.source : null].find((s) => s?.terminal_id === id)?.account_login_masked;
  const type = (id: string) => accountType([chart.data?.source, id === SCALPING_TERMINAL ? own?.source : null].find((s) => s?.terminal_id === id)?.account_type);
  const terminals = [...new Set([pricing, SCALPING_TERMINAL, ...(chart.data?.positions ?? []).map((p) => c.terminalOf(p))].filter((x): x is string => x !== null))].sort((a) => (a === "primary" ? -1 : 1));
  const last = [...(chart.data?.positions ?? [])].filter((p) => p.closed_at).sort((a, b) => b.closed_at!.localeCompare(a.closed_at!)).map((p) => c.terminalOf(p)).find((x) => x !== null) ?? null;
  const xau = own?.ticks.find((x) => x.instrument === XAUUSD);
  const tickAge = xau?.time ? Math.max(0.1, (Date.now() - Date.parse(xau.time)) / 1000) : null;
  const q = view.quote;
  const words = view.closing_all ? t("Closing all positions") : view.problem ? st(view.problem) : running ? (view.experiment?.activated_at ? t("Running since {d} · {n} trading days", { d: view.experiment.activated_at.slice(0, 10), n: view.experiment.trading_days }) : t("Running"))
    : `${t(STATUS[view.status]?.[1] ?? view.status)}${view.status_reason ? ` · ${st(view.status_reason)}` : ""}`;
  const agg = r.aggregate_limit, day = r.day_limit, baseline = r.day_baseline;
  const of = (limit: number | null, whole: number | null) => (limit === null || !whole ? undefined : t("limit {a} of {b} = {c} USD", { a: `${((limit / whole) * 100).toFixed(2)} %`, b: usd(whole), c: usd(limit) }));
  const risk = r.open_risk === null ? null : r.open_risk + (r.reserved_risk ?? 0);
  const met = view.gates.filter((g) => g.ok).length;
  const pricedHere = shown === pricing;
  const onOther = shown !== null && !pricedHere;
  return (
    <>
      {failed && <Notice tone="warn" title="The scalping account could not be read. These are the last known values." />}
      <EngineHead engine="scalping" title="Scalping Experimental PAPER" tags={<><Code scalping>EXPERIMENTAL</Code><Code>NOT AI</Code></>}
        state={<StateWord state={!running ? "idle" : sourceState("connected", q.freshness)} age={q.age_seconds !== null ? `${Math.round(q.age_seconds)} s` : null} />}
        words={<span className={view.closing_all || view.status === "halted" || view.problem ? "text-rose-400" : undefined}>{words}</span>}
        facts={<Facts items={[
          ...(running || view.closing_all ? [
            ["Active protocol", number === null ? DASH : `${number}${number === offered ? ` · ${view.protocol.key}` : ""}`],
            ["Prices from", pricing ? [terminalTitle(t, pricing, login(pricing)), type(pricing), view.transport === "ticks" ? t("live ticks") : t("polled ~2 s")].filter(Boolean).join(" · ") : DASH],
          ] as Array<[string, React.ReactNode]> : [
            ["Active protocol", t("none")], ["Next activation", `${offered ?? DASH} · ${view.protocol.key}`],
            ["Would price from", [terminalTitle(t, SCALPING_TERMINAL, login(SCALPING_TERMINAL)), type(SCALPING_TERMINAL)].filter(Boolean).join(" · ")],
            ["Activation gates", t("{a} of {b} met", { a: met, b: view.gates.length })],
          ] as Array<[string, React.ReactNode]>),
          ...(running && pricing === "primary" ? [["Validation", <>{terminalTitle(t, SCALPING_TERMINAL, login(SCALPING_TERMINAL))} · {t("ticks only")} {tickAge !== null && <span className="num">● {tickAge.toFixed(1)} s</span>}</>] as [string, React.ReactNode]] : []),
          ...(view.market ? [["Market", <MarketState key="m" m={view.market} />] as [string, React.ReactNode]] : []),
          ["Quote age", <span key="q" className="num">{q.age_seconds === null ? DASH : `${formatNumber(q.age_seconds, 1)} s`} <span className="text-ink-3">/ ≤ {q.max_age_seconds} s</span></span>],
          ...(working && number !== null && number < 4 && cfg.session_start_hour !== undefined ? [["Session", `${String(cfg.session_start_hour).padStart(2, "0")}:00–${String(cfg.session_end_hour).padStart(2, "0")}:00 UTC`] as [string, React.ReactNode]] : []),
          ["Virtual account", `USD ${usd(view.account.initial_balance)} · ${t("own ledger")}`],
        ]} />}
        controls={<ScalpingStops view={view} />}
        sum={<SumRow items={[
          { label: "Balance", value: usd(view.account.balance), unit: "USD", hint: t("start {v}", { v: usd(view.account.initial_balance) }) },
          { label: "Equity", value: usd(view.account.equity), unit: "USD", hint: view.account.unproven_gain ? t("{v} without evidence", { v: formatSigned(view.account.unproven_gain) }) : view.experiment?.activated_at ? t("since {d}", { d: view.experiment.activated_at.slice(0, 10) }) : undefined },
          { label: "Reliable P&L today", value: summed ? <span className={tone(booked(true))}>{formatSigned(booked(true))}</span> : DASH, unit: "USD", hint: summed ? t("{v} without evidence, not counted", { v: formatSigned(booked(false)) }) : read.isError ? t("the closes could not be read") : undefined },
          { label: "Open + reserved risk", value: known ? usd(risk) : DASH, unit: "USD", hint: of(agg, view.account.balance) },
          { label: "Open positions", value: known ? String(open.length) : DASH, hint: t("of {n} allowed", { n: r.max_positions }) },
          { label: "Daily drawdown", value: known ? <span className={r.breaker_at ? "text-rose-400" : undefined}>{usd(r.day_loss)}</span> : DASH, unit: "USD", hint: r.breaker_at ? t("daily breaker tripped") : of(day, baseline) },
        ]} />} />
      {view.closing_all && <Notice tone="bad" title="Closing all positions"><T>Every open virtual position is being closed at the next observed price. No new entry is made.</T></Notice>}
      {!running && !view.closing_all && view.gates.some((g) => !g.ok) && (
        <Notice tone="warn" title={t("Protocol {p} qualification pending", { p: offered ?? DASH })}>{t("{a} of {b} activation gates are open.", { a: view.gates.length - met, b: view.gates.length })} <button type="button" className="text-ink underline decoration-field underline-offset-2" onClick={() => setTab("protocol")}>{t("Show gates")}</button></Notice>
      )}
      <ChartNotices c={c} blockers={running ? view.blockers : []} />
      <div className="grid items-stretch gap-4 lg:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[minmax(0,1fr)_360px]">
        <ChartCard c={c} engine="scalping" ema50={false}
          title={<>{XAUUSD} · {timeframe} <span className="num ml-2">{shown ? shortName(shown, login(shown)) : ""} {formatPrice(c.tick?.available ? c.tick.bid : null, XAUUSD)}</span></>}
          meta={onOther && c.notDrawn > 0 ? <span className="text-amber-400" title={t("Positions not drawn on these candles")}>{t("{n} position(s) were priced by another terminal or account than these candles. They stay in the tables and are never drawn on these candles.", { n: c.notDrawn })}</span>
            : !running && !onOther && c.positions.length === 0 ? t("No experiment, no positions.") : shown ? `${t("{terminal} · the candles that price every position on this chart", { terminal: terminalTitle(t, shown, login(shown)) })}${c.notDrawn > 0 ? ` · ${t("{n} priced elsewhere are only in the table", { n: c.notDrawn })}` : ""}` : ""}
          choices={<><Seg label="Timeframe" options={TFS} value={timeframe} onChange={setTimeframe} />
            {terminals.length > 1 && shown && <Seg label="Chart terminal" options={terminals.map((id) => [id, `${shortName(id, login(id))} · ${t(running ? (id === pricing ? "pricing" : "validation") : id === last ? "priced the last experiment" : "next protocol")}`] as const)} value={shown} onChange={setChosen} />}</>} />
        <div className="flex min-w-0 flex-col gap-4">
          <OpenMini max={r.max_positions} rows={open.map((p) => ({ id: p.id, side: p.side, size: p.volume, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, net: p.net }))}
            left={(id) => { const p = open.find((x) => x.id === id); return p && p.held_seconds !== null && cfg.max_holding_seconds !== undefined ? t("{t} left", { t: `${Math.max(0, Math.floor((cfg.max_holding_seconds - p.held_seconds) / 60))}:${String(Math.max(0, Math.round((cfg.max_holding_seconds - p.held_seconds) % 60))).padStart(2, "0")}` }) : ""; }} />
          <Card title={running ? "Quote used for pricing" : "Latest quote of the engine"} subtitle={q.source?.terminal_id ? `${terminalTitle(t, q.source.terminal_id, q.source.account_login_masked)} · ${t(view.transport === "ticks" ? "live ticks" : "polled ~2 s")}` : undefined} actions={<StateWord state={sourceState("connected", q.freshness)} />}>
            <div className="grid grid-cols-2 gap-2">
              <Quote label="Bid" value={formatPrice(q.bid, XAUUSD)} /><Quote label="Ask" value={formatPrice(q.ask, XAUUSD)} />
              <Quote label="Spread" value={formatPrice(q.spread, XAUUSD)} hint={cfg.max_spread === undefined ? undefined : t("limit {v}", { v: formatNumber(cfg.max_spread, 2) })} />
              <Quote label="Quote age" value={q.age_seconds === null ? DASH : `${formatNumber(q.age_seconds, 1)} s`} hint={t("limit {v}", { v: `${q.max_age_seconds} s` })} />
            </div>
          </Card>
          <Card title="Risk" subtitle={running ? "limits from the experiment configuration" : "limits that apply from activation"}>
            <div className="grid gap-4">
              <Meter label="Daily drawdown" used={known ? r.day_loss : null} limit={day} format={(v) => `${usd(v)} USD`} />
              <Meter label="Open + reserved risk" used={known ? risk : null} limit={agg} format={(v) => `${usd(v)} USD`} />
              <Meter label="Open positions" used={known ? r.positions : null} limit={r.max_positions} format={(v) => String(v)} />
              <p className="text-xs leading-5 text-ink-3">{t("{a} per position: planned loss at the stop, costs included · hold ≤ {m} min · {c} s between entries · ≤ {n} entries per minute · no daily trade quota", { a: formatPercent(cfg.risk_per_position, 2), m: cfg.max_holding_seconds === undefined ? DASH : Math.round(cfg.max_holding_seconds / 60), c: cfg.entry_cooldown_seconds ?? DASH, n: cfg.max_entries_per_minute ?? DASH })}</p>
            </div>
          </Card>
        </div>
      </div>
      <TabCard title="Positions, evidence and protocol" meta="Scalping PAPER only · evidence classes unchanged" value={tab} onChange={(k) => setTab(k === "positions" ? null : k)} tabs={[
        { id: "positions", label: "Open positions", count: view.active.length }, { id: "history", label: "History and evidence", count: chart.data?.positions.filter((p) => p.status === "closed").length ?? null }, { id: "performance", label: "Performance" },
        { id: "refusals", label: "Refusals", count: Object.values(view.refusals_24h).reduce((a, b) => a + b, 0) }, { id: "analytics", label: "Analytics" }, { id: "protocol", label: "Protocol and qualification" }, { id: "ticks", label: "Tick validation" },
      ]}>
        {tab === "positions" && <OpenTable rows={view.active} maxHold={cfg.max_holding_seconds ?? null} spread={q.spread} maxSpread={cfg.max_spread} running={running} price={q} />}
        {tab === "history" && <History read={chart} rows={chart.data?.positions ?? []} current={chart.data?.account.experiment_id ?? null} selected={c.selectedId} older={c.older}
          onSelect={(p) => { c.setSelectedId(p.id === c.selectedId ? null : p.id); const id = c.terminalOf(p); if (p.id !== c.selectedId && id !== null && id !== shown) setChosen(id); /* the candles of the terminal that priced it, then the focus */ }} />}
        {tab === "performance" && <Performance view={view} />}
        {tab === "refusals" && <Refusals view={view} />}
        {tab === "analytics" && <Analytics closes={closes} view={view} />}
        {tab === "protocol" && <Protocol view={view} pricing={pricing} title={(id) => [terminalTitle(t, id, login(id)), type(id)].filter(Boolean).join(" · ")} running={running} number={number} offered={offered} />}
        {tab === "ticks" && <div className="p-4">{view.tick_stream ? <TickStreamCard stream={view.tick_stream} /> : <EmptyState compact title="This server does not follow the terminal's live ticks" />}</div>}
      </TabCard>
    </>
  );
}

const Quote = ({ label, value, hint }: { label: string; value: string; hint?: string }) => {
  const t = useT();
  return <div className="rounded-lg bg-surface-2 px-3 py-2"><div className="text-xs leading-4 text-ink-3">{t(label)}</div><div className="num text-base font-semibold leading-6 text-ink">{value}</div>{hint && <div className="text-xs leading-4 text-ink-3">{hint}</div>}</div>;
};

function OpenTable({ rows, maxHold, spread, maxSpread, running, price }: { rows: ScalpPosition[]; maxHold: number | null; spread: number | null; maxSpread: number | undefined; running: boolean; price: ScalpingView["quote"] }) {
  const t = useT();
  return <DataTable rows={rows} rowKey={(p) => p.id} empty={<EmptyState compact title={running ? "No open scalping position" : "Scalping is inactive"}>{running ? t("Spread {a} (limit {b}), quote {c} s (limit {d} s).", { a: formatNumber(spread, 2), b: formatNumber(maxSpread, 2), c: formatNumber(price.age_seconds, 1), d: price.max_age_seconds }) : undefined}</EmptyState>} columns={[
    { key: "n", header: "#", align: "right", cell: (p) => rows.indexOf(p) + 1 }, { key: "side", header: "Side", cell: (p) => <>{p.side}{p.status === "reserved" && <span className="ml-2 text-xs text-amber-400">{t("reserved")}</span>}</> },
    { key: "lots", header: "Lots", align: "right", cell: (p) => <span className="num font-medium">{p.volume.toFixed(2)}</span> }, { key: "entry", header: "Entry", align: "right", cell: (p) => px(p.entry_price) }, { key: "sl", header: "SL", align: "right", cell: (p) => px(p.stop_loss) }, { key: "tp", header: "TP", align: "right", cell: (p) => px(p.take_profit) },
    { key: "price", header: "Price", align: "right", cell: (p) => px(p.side === "BUY" ? price.bid : price.ask) }, { key: "risk", header: "Planned loss at stop USD (incl. costs)", align: "right", cell: (p) => <span className="num font-medium">{usd(p.risk_money)}</span> },
    { key: "pnl", header: "Open P&L USD", align: "right", cell: (p) => <span className={cx("num font-medium", tone(p.net))}>{formatSigned(p.net)}</span> }, { key: "held", header: "Held", cell: (p) => <span className="num">{clock(p.held_seconds)}</span> },
    { key: "left", header: maxHold === null ? "Time left" : t("Time left (≤ {n} min)", { n: Math.round(maxHold / 60) }), cell: (p) => <span className="num">{clock(maxHold !== null && p.held_seconds !== null ? Math.max(0, maxHold - p.held_seconds) : null)}</span> },
  ]} />;
}

function History({ read, rows, current, selected, older, onSelect }: { read: { data: unknown; isError: boolean }; rows: ChartPosition[]; current: string | null; selected: string | null; older: boolean; onSelect: (p: ChartPosition) => void }) {
  const t = useT();
  const code = useCode();
  const closed = rows.filter((p) => p.status === "closed").sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? ""));
  return <>
    {older && <div className="p-4 pb-0"><Notice tone="warn" title="Older than the loaded bars">{t("This position opened before the first loaded bar, so the chart is not moved. A longer timeframe loads more history.")}</Notice></div>}
    <ToolTable id="scalping-history" rows={closed} rowKey={(p) => p.id} pageSize={6} selected={selected} onRowClick={onSelect} search={(p) => `${p.side} ${p.strategy} ${p.close_reason ?? ""} ${p.evidence ?? ""} ${p.notes.join(" ")} ${p.closed_at ?? ""}`} empty={<NoRows reads={[read]} title="No closed position" />}
      chips={[{ id: "all", label: "All", match: () => true }, { id: "rel", label: "Reliable", match: (p) => p.evidence === "reliable" }, { id: "inc", label: "Inconclusive", match: (p) => p.evidence === "inconclusive" }, { id: "adm", label: "Administrative", match: (p) => p.evidence === "administrative" }]}
      expand={(p) => <span className="text-[13px]">{t(p.evidence === "reliable" ? "Observed without a gap and held long enough. Counts as evidence." : "Not counted as evidence and never counted as a gain for risk.")} · {t("Strategy")} {p.strategy} · SL {formatPrice(p.stop_loss, XAUUSD)} · TP {formatPrice(p.take_profit, XAUUSD)} · {formatSigned(p.net_r)} R · {t("Priced by")} {p.source.terminal_id ? terminalTitle(t, p.source.terminal_id, p.source.account_login_masked) : t("Terminal not recorded")}{p.experiment_id !== current && ` · ${t("Earlier experiment")}`}</span>}
      columns={[
        { key: "t", header: "Closed UTC", cell: (p) => <span className="num">{closedAt(p.closed_at)}</span> }, { key: "side", header: "Side", cell: (p) => p.side }, { key: "entry", header: "Entry", align: "right", cell: (p) => px(p.entry_price) }, { key: "exit", header: "Exit", align: "right", cell: (p) => px(p.exit_price) },
        { key: "held", header: "Held", cell: (p) => <span className="num">{clock(p.held_seconds)}</span> }, { key: "reason", header: "Reason", cell: (p) => code(p.close_reason, REASON) }, { key: "ev", header: "Evidence", cell: (p) => <EvidenceMark evidence={p.evidence} /> },
        { key: "note", header: "Note", cell: (p) => (p.notes.length ? <span className="text-xs" title={p.notes.join(", ")}>{p.notes.map((n) => code(n, NOTE)).join("; ")}</span> : DASH) },
        { key: "src", header: "Price source", hideBelow: "xl", cell: (p) => (p.source.terminal_id ? shortName(p.source.terminal_id, p.source.account_login_masked) : t("Terminal not recorded")) },
        { key: "pnl", header: "P&L USD", align: "right", cell: (p) => <span className={cx("num font-medium", p.evidence === "reliable" ? tone(p.net) : "text-ink-3")}>{formatSigned(p.net)}</span> },
      ]} /></>;
}

function Performance({ view }: { view: ScalpingView }) {
  const { points, marks } = useScalpingEquity(view);
  const results = view.results.filter((x) => view.experiment === null || x.experiment_id === view.experiment.id);
  return (
    <div className="space-y-4 p-4">
      {points.length >= 2 ? <EquityChart points={points} marks={marks} baseline={view.account.initial_balance} height={300} advanced /> : <EmptyState compact title="Not enough recorded points yet." />}
      <p className="text-xs text-ink-3"><T>The balance includes every recorded close. Filled marks are reliable closes; hollow amber marks are no evidence of performance.</T></p>
      <div className="grid gap-3 md:grid-cols-3">{CLASSES.map(([key, label, hint]) => <ClassBlock key={key} cls={key} label={label} hint={hint} rows={results.filter((x) => x.evidence === key)} />)}</div>
      {results.some((x) => x.evidence === null) && <p className="text-xs text-ink-3"><T>Some closed positions carry no evidence class; they are not counted above.</T></p>}
    </div>
  );
}

function Refusals({ view }: { view: ScalpingView }) {
  const t = useT();
  const code = useCode();
  const rows = Object.entries(view.refusals_24h).sort((a, b) => b[1] - a[1]).map(([key, n]) => ({ key, n, last: view.decisions.find((d) => d.code === key)?.at ?? null }));
  return (
    <div className="grid gap-4 p-4 2xl:grid-cols-12">
      <div className="2xl:col-span-5">{rows.length ? <ColumnChart whole height={200} label={t("Refusals in the last 24 hours")} bars={rows.slice(0, 8).map((x) => ({ label: code(x.key, REFUSAL), parts: [{ value: x.n, fill: "scalping" }] }))} /> : <EmptyState compact title="No refusal in the last 24 hours." />}</div>
      <div className="space-y-4 2xl:col-span-7">
        <DataTable rows={rows} rowKey={(x) => x.key} empty={<span />} columns={[
          { key: "r", header: "Reason", cell: (x) => <span className="font-mono text-xs">{x.key}</span> }, { key: "n", header: "24 h", align: "right", cell: (x) => <span className="num font-medium">{x.n}</span> },
          { key: "last", header: "Last UTC", cell: (x) => <span className="num">{x.last ? closedAt(x.last) : DASH}</span> }, { key: "m", header: "Meaning", wrap: true, cell: (x) => code(x.key, REFUSAL) },
        ]} />
        <TechDetails summary={t("Latest decisions ({n})", { n: view.decisions.length })}>
          <DataTable rows={view.decisions} rowKey={(d) => `${d.at}-${d.code ?? d.event}-${d.strategy ?? ""}-${d.side ?? ""}`} dense empty={<p className="text-sm text-ink-3"><T>No decision recorded yet.</T></p>} columns={[
            { key: "at", header: "Time", cell: (d) => <Timestamp iso={d.at} /> }, { key: "event", header: "Decision", cell: (d) => t(d.event === "accepted" ? "accepted" : "refused") }, { key: "side", header: "Side", cell: (d) => d.side ?? DASH },
            { key: "strategy", header: "Strategy", cell: (d) => d.strategy ?? DASH }, { key: "code", header: "Reason", wrap: true, cell: (d) => (d.code ? code(d.code, REFUSAL) : DASH) },
          ]} />
        </TechDetails>
        <p className="text-xs text-ink-3">{t("Last duplicate rejection")} · {view.last_duplicate_at ? <Timestamp iso={view.last_duplicate_at} /> : t("None recorded")}</p>
      </div>
    </div>
  );
}

const Block = ({ title, note, children, className }: { title: string; note: string; children: React.ReactNode; className?: string }) => {
  const t = useT();
  return <div className={className}><b className="text-[13px] font-semibold text-ink">{t(title)}</b><p className="mb-2 text-xs text-ink-3">{t(note)}</p>{children}</div>;
};

function Analytics({ closes, view }: { closes: ChartPosition[]; view: ScalpingView }) {
  const t = useT();
  const hours = new Map<string, number>();
  for (const p of closes) if (p.evidence === "reliable" && p.experiment_id === (view.experiment?.id ?? p.experiment_id)) { const h = p.closed_at!.slice(11, 13); hours.set(h, (hours.get(h) ?? 0) + p.net!); }
  const bars = [...hours.entries()].sort(([a], [b]) => a.localeCompare(b));
  const g = view.tick_stream?.hour.gateway_to_decision_ms, b = view.tick_stream?.hour.broker_to_api_ms;
  const ms = (v: number | null | undefined) => (v == null ? DASH : `${Math.round(v)} ms`);
  return (
    <div className="grid gap-4 p-4 2xl:grid-cols-12">
      <Block className="2xl:col-span-4" title="Tick latency" note="the running hour; the distribution per band is not recorded yet">
        <Pairs items={[["Gateway to decision, median", ms(g?.p50)], ["Gateway to decision, p95", ms(g?.p95)], ["Gateway to decision, p99", ms(g?.p99)], ["Broker's time to here, median", ms(b?.p50)], ["Broker's time to here, p95", ms(b?.p95)]]} />
      </Block>
      <Block className="2xl:col-span-5" title="Refusals by UTC hour" note="the server counts refusals over 24 hours only; the hours are not recorded yet"><EmptyState compact title="Not recorded by the server yet" /></Block>
      <Block className="2xl:col-span-3" title="Reliable P&L by hour" note="USD, since activation">{bars.length ? <ColumnChart signed label={t("Reliable P&L by hour")} bars={bars.map(([label, v]) => ({ label, parts: [{ value: v, fill: v >= 0 ? "ok" : "bad" }] }))} /> : <EmptyState compact title="No reliable close yet" />}</Block>
    </div>
  );
}

function Protocol({ view, pricing, title, running, number, offered }: { view: ScalpingView; pricing: string | null; title: (id: string) => string; running: boolean; number: number | null; offered: number | null }) {
  const t = useT();
  const cfg = view.experiment?.config ?? view.config.values;
  const box = "flex h-9 items-center gap-2 whitespace-nowrap rounded-lg border bg-surface-2 px-3 text-[13px]";
  const arrow = (text: string, dash: boolean) => <span className={cx("relative mt-5 hidden h-px sm:block", dash ? "bg-[repeating-linear-gradient(90deg,var(--field)_0_4px,transparent_4px_8px)]" : "bg-field")}><span className="absolute -top-5 left-1/2 -translate-x-1/2 whitespace-nowrap text-[11px] text-ink-3">{t(text)}</span></span>;
  return (
    <div className="grid gap-6 p-4 2xl:grid-cols-12">
      <div className="space-y-4 2xl:col-span-5">
        <div className="grid items-center gap-x-3 gap-y-2 sm:grid-cols-[auto_minmax(80px,1fr)_auto]">
          {running && pricing ? <><span className={cx(box, "border-scalping/60")}>{title(pricing)}</span>{arrow(view.transport === "ticks" ? "every tick" : "prices every ~2 s", false)}<span className={cx(box, "border-scalping/60 font-semibold")}>{t("Protocol {p} · Scalping PAPER", { p: number ?? DASH })}</span></>
            : <><span className={cx(box, "border-line")}>{title("primary")}</span>{arrow("Intraday only", true)}<span className={cx(box, "border-line")}>{t("No active protocol")}</span></>}
          {pricing !== SCALPING_TERMINAL || !running ? <><span className={cx(box, "border-line")}>{title(SCALPING_TERMINAL)}</span>{arrow(running ? "ticks · validation only" : "would price the next protocol", true)}<span className={cx(box, "border-line text-ink-3")}>{running ? t("Tick store · not used for pricing") : t("Protocol {p} · after activation", { p: offered ?? DASH })}</span></> : null}
        </div>
        <Pairs items={[
          ["Running protocol", running ? `${number ?? DASH}` : t("none")], ["After any stop", t("the experiment ends; it cannot be resumed")], ["A new activation would start", `${offered ?? DASH} · ${view.protocol.key}`], ["Configuration", t(running ? "the experiment keeps its own; the next one is editable in Settings" : "editable in Settings")],
        ]} />
        <CostsCard view={view} cfg={cfg} /><AccountCard view={view} cfg={cfg} /><ExperimentCard view={view} />
      </div>
      <div className="space-y-4 2xl:col-span-7">
        <Notice tone="info" title={view.transport === "ticks" ? "Every tick is judged, and nothing is sent to a broker" : "Quotes are read about every 2 seconds, and nothing is sent to a broker"}>{t(view.transport === "ticks"
          ? "Stops, targets and time limits are checked on every tick of the scalping terminal, in order. Commission and slippage are assumptions, and what the broker never sent to the terminal is unknown. Every position is virtual, on a separate USD 10,000 account."
          : "Results of positions held for seconds are not reliable evidence: the engine sees a price only at each poll, so a stop, a target or a fill inside a poll is never observed. Every position is virtual, on a separate USD 10,000 account. Intraday PAPER is a different engine with a different account.")}</Notice>
        <Gates gates={view.gates} eligible={view.eligible} />
        <p className="text-xs text-ink-3"><T>A stop is final for this activation: only a new activation with your password and a code starts the engine again. Both stops affect this virtual engine only.</T></p>
        <Link to="/settings/scalping" className={LINK}><T>Scalping configuration in Settings</T></Link>
      </div>
    </div>
  );
}
