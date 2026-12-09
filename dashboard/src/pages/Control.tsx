// Trading Control Center (v03.5.0; work/specs/TECHI_EA_PROTOCOL_V1.md, TECHI_UI_STANDARD.md).
//
// TECHI Strategy EA portfolios in the EA's VIRTUAL ledger. A control action writes a signed manifest or
// command file for the EA through the gateway; nothing here can send a broker order. Modes are always
// labelled: AI Fusion PAPER (signal_paper, another ledger), Experimental Strategy PAPER (not
// qualification), Qualified Strategy PAPER, DEMO (locked while BROKER_WRITES_LOCKED), REAL (unavailable).
// start/resume and configuration changes need the admin reauth; pause/stop/emergency stop only a
// confirmation, so an emergency is never delayed by a code. The server enforces every rule again.

import { Lock, OctagonX, Pause, Play, Plus, Square, StepForward } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, eaApi } from "../api/client";
import { useQuery } from "@tanstack/react-query";
import { useEaEquity, useEaOverview, useEaPortfolio, useEaTrades } from "../api/hooks";
import type { EaAction, EaControlState, EaKind, EaOverview, EaPortfolio, EaPortfolioDetail, EaTradingMode, PaperDemoLedgerView, LedgerMode, LedgerRow, LedgerTotal } from "../api/types";
import { LineChart } from "../components/LineChart";
import { errorText, FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, cx, DataTable, EmptyState, KeyValue, Loading, Modal, Notice, PageHeader, QueryView, StatusDot, StatusPill, Timestamp } from "../components/ui";
import { DASH, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";

/** The four strategy modes and their unmistakable labels (REAL does not exist). */
/** Operator decision 2026-11-26 (mirrors maq_api.ea.compile.EXPERIMENTAL_DEFAULT_RISK_PER_TRADE; the server enforces it). */
const EXPERIMENTAL_DEFAULT_RISK = 0.0025;
const KIND: Record<EaKind, { label: string; short: string; tone: Tone; hint: string }> = {
  experimental_paper: { label: "EXPERIMENTAL STRATEGY PAPER", short: "EXP. PAPER", tone: "warn", hint: "Virtual ledger; any registered version; never counts as qualification" },
  qualified_paper: { label: "QUALIFIED STRATEGY PAPER", short: "QUAL. PAPER", tone: "accent", hint: "Virtual ledger; only versions eligible for qualified PAPER" },
  demo: { label: "DEMO · LOCKED", short: "DEMO · LOCKED", tone: "neutral", hint: "Refused while BROKER_WRITES_LOCKED" },
};
const CONTROL: Record<EaControlState, { label: string; tone: Tone }> = {
  not_started: { label: "NOT STARTED", tone: "neutral" },
  running: { label: "RUNNING", tone: "ok" },
  paused: { label: "PAUSED", tone: "warn" },
  stopped: { label: "STOPPED", tone: "neutral" },
  emergency_stopped: { label: "EMERGENCY STOPPED", tone: "bad" },
  revoked: { label: "REVOKED", tone: "neutral" },
  expired: { label: "EXPIRED", tone: "warn" },
};
const HEALTH: Record<string, { label: string; tone: Tone }> = {
  ok: { label: "HEARTBEAT OK", tone: "ok" },
  stale: { label: "HEARTBEAT STALE", tone: "warn" },
  unreadable: { label: "STATUS UNREADABLE", tone: "bad" },
  no_telemetry: { label: "NO TELEMETRY", tone: "neutral" },
};
const ACTIONS: Record<EaAction, { label: string; effect: string; reauth: boolean; tone: "neutral" | "primary" | "danger" }> = {
  start: { label: "Start", effect: "Delivers a new manifest: new entries allowed, positions managed", reauth: true, tone: "primary" },
  pause: { label: "Pause", effect: "No new entries; open positions stay managed (SL / TP / time exit)", reauth: false, tone: "neutral" },
  resume: { label: "Resume", effect: "New entries allowed again while the manifest is valid", reauth: true, tone: "neutral" },
  stop: { label: "Stop", effect: "No new entries; open positions are managed until they close", reauth: false, tone: "neutral" },
  emergency_stop: { label: "Emergency stop", effect: "No new entries and every virtual position is closed now", reauth: false, tone: "danger" },
};
const ICONS: Record<EaAction, ReactNode> = {
  start: <Play className="size-3.5" aria-hidden />, pause: <Pause className="size-3.5" aria-hidden />,
  resume: <StepForward className="size-3.5" aria-hidden />, stop: <Square className="size-3.5" aria-hidden />,
  emergency_stop: <OctagonX className="size-3.5" aria-hidden />,
};
const ENTRY_EFFECT: Record<string, { label: string }> = {
  allowed: { label: "allowed" }, blocked: { label: "blocked" },
  managed: { label: "managed" }, managed_until_closed: { label: "managed until closed" }, closed_now: { label: "closed now" },
};

const num = (v: number | null | undefined, digits = 2) => <span className="tabular-nums">{formatNumber(v, digits)}</span>;
const pnl = (v: number | null | undefined) => (
  <span className={cx("tabular-nums", v != null && v > 0 && "text-emerald-600 dark:text-emerald-400", v != null && v < 0 && "text-rose-600 dark:text-rose-400")}>
    {v == null ? DASH : `${v > 0 ? "+" : ""}${formatNumber(v, 2)}`}
  </span>
);

/** C3 (OD-45): the exploratory research PAPER (research-engine replay on closed candles, the same execution semantics as
 * the backtest evidence; never a qualification, never an order), shown next to the EA PAPER portfolios. */
function ExploratoryPaperCard() {
  const t = useT();
  const xp = useQuery({ queryKey: ["exploratory-paper"], queryFn: api.exploratoryPaper });
  return (
    <QueryView query={xp}>{(d) => (
      <Card title="Exploratory research PAPER" subtitle={t("Research-engine replay of an eligible research candidate on closed candles: the same execution semantics as its backtest evidence. Not financially qualified, never a broker order; formal PAPER runs in the EA portfolios above.")}>
        {!d.released && <Notice tone="info" title={t("Exploratory PAPER is not released")}>{t("No enrollment can be created and nothing is replayed until the operator releases it.")}</Notice>}
        <DataTable rows={d.enrollments} rowKey={(e) => e.key} dense empty={<EmptyState compact title="No exploratory PAPER enrollment" />} columns={[
          { key: "v", header: "Strategy version", cell: (e) => <code>{e.strategy_version.slice(0, 12)}…</code> },
          { key: "s", header: "Status", cell: (e) => t(e.status) },
          { key: "r", header: "Reason", wrap: true, cell: (e) => e.reason || DASH },
        ]} />
        <p className="mt-2 text-xs text-ink-3">{d.label}</p>
      </Card>
    )}</QueryView>
  );
}

// --------------------------------------------------------------------------- unified PAPER / DEMO ledger (F10)
/** Every mode of GET /paper-demo/ledger with its label; simulated PAPER and broker-executed DEMO are never summed. */
const LEDGER_MODE: Record<LedgerMode, { label: string; tone: Tone }> = {
  exploratory_paper: { label: "EXPLORATORY PAPER", tone: "info" },
  ea_experimental_paper: { label: "EXPERIMENTAL STRATEGY PAPER", tone: "warn" },
  ea_qualified_paper: { label: "QUALIFIED STRATEGY PAPER", tone: "accent" },
  ai_signal_paper: { label: "AI FUSION PAPER", tone: "info" },
  demo: { label: "DEMO · BROKER", tone: "neutral" },
};
const LEDGER_MODES = Object.keys(LEDGER_MODE) as LedgerMode[];
const LEDGER_BASIS: Record<string, { label: string; tone: Tone }> = {
  simulated: { label: "SIMULATED", tone: "info" },
  broker: { label: "BROKER-EXECUTED", tone: "neutral" },
};
const LEDGER_PAGE = 50;

function LedgerTotals({ totals }: { totals: PaperDemoLedgerView["totals"] }) {
  const t = useT();
  const entries = LEDGER_MODES.map((m) => totals[m]).filter((x): x is LedgerTotal => Boolean(x));
  return (
    <ul className="grid gap-2 p-3 sm:grid-cols-2 xl:grid-cols-5" aria-label={t("Totals per mode")}>
      {entries.map((total) => (
        <li key={total.mode} className="rounded-lg border border-line px-2.5 py-2 text-xs" aria-label={t(LEDGER_MODE[total.mode].label)}>
          <div className="flex flex-wrap items-center gap-1">
            <Badge tone={LEDGER_MODE[total.mode].tone}>{t(LEDGER_MODE[total.mode].label)}</Badge>
            <Badge tone={LEDGER_BASIS[total.basis]?.tone ?? "neutral"}>{t(LEDGER_BASIS[total.basis]?.label ?? total.basis)}</Badge>
          </div>
          <div className="mt-1 text-ink-3">{t("{rows} rows · {closed} closed · {open} open", { rows: total.rows, closed: total.closed, open: total.open })}</div>
          {total.unknown > 0 && <div className="mt-0.5 text-ink-3">{t("{n} closed without a recorded result", { n: total.unknown })}</div>}
          {total.amounts.length === 0 ? <div className="mt-0.5 text-ink-3">{t("No closed result")}</div> : total.amounts.map((a) => (
            <div key={a.currency ?? "-"} className="mt-0.5 flex flex-wrap items-baseline gap-x-2">
              <span className="text-ink-3"><T>Net</T></span>{pnl(a.net)}
              {a.gross != null && <><span className="text-ink-3"><T>Gross</T></span>{pnl(a.gross)}</>}
              <span className="text-ink-3">{a.currency ?? t("currency not recorded")}</span>
            </div>
          ))}
        </li>
      ))}
    </ul>
  );
}

/** F10: one table of every PAPER and DEMO row (GET /paper-demo/ledger), newest first, with a mode filter. */
function LedgerCard() {
  const t = useT();
  const st = useServerText();
  const [mode, setMode] = useState<LedgerMode | "">("");
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors[cursors.length - 1];
  const ledger = useQuery({
    queryKey: ["paper-demo-ledger", mode, cursor ?? null],
    queryFn: () => api.paperDemoLedger({ mode: mode || undefined, cursor, limit: LEDGER_PAGE }),
  });
  const filter = (
    <label className="flex items-center gap-1.5 text-xs">
      <span className="text-ink-3"><T>Mode</T></span>
      <select aria-label={t("Ledger mode")} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink" value={mode}
        onChange={(e) => { setMode(e.target.value as LedgerMode | ""); setCursors([]); }}>
        <option value="">{t("All modes")}</option>
        {LEDGER_MODES.map((m) => <option key={m} value={m}>{t(LEDGER_MODE[m].label)}</option>)}
      </select>
    </label>
  );
  return (
    <Card title="PAPER & DEMO ledger" padded={false} actions={filter}
      subtitle="Every PAPER and DEMO result in one table, tagged with its mode and source table. Missing values stay empty, never estimated. Totals are per mode only.">
      <QueryView query={ledger}>{(d) => (
        <div>
          <LedgerTotals totals={d.totals} />
          <DataTable dense rows={d.rows} rowKey={(r: LedgerRow) => r.id} empty={<EmptyState compact title="No PAPER or DEMO row yet" />} columns={[
            { key: "mode", header: "Mode", cell: (r) => <Badge tone={LEDGER_MODE[r.mode].tone} title={r.source}>{t(LEDGER_MODE[r.mode].label)}</Badge> },
            { key: "source", header: "Source", hideBelow: "lg", cell: (r) => <code className="text-xs">{r.source}</code> },
            { key: "strategy", header: "Strategy version", cell: (r) => r.strategy_version ? <code className="text-xs" title={r.strategy_version}>{r.strategy_version.length > 16 ? `${r.strategy_version.slice(0, 12)}…` : r.strategy_version}</code> : DASH },
            { key: "terminal", header: "Terminal", hideBelow: "md", cell: (r) => r.terminal ?? DASH },
            { key: "side", header: "Side", cell: (r) => r.side ?? DASH },
            { key: "volume", header: "Volume", align: "right", cell: (r) => num(r.volume) },
            { key: "opened", header: "Opened", hideBelow: "lg", cell: (r) => r.opened_at ? <Timestamp iso={r.opened_at} /> : DASH },
            { key: "closed", header: "Closed", cell: (r) => r.closed_at ? <Timestamp iso={r.closed_at} /> : r.status === "open" ? t("open") : DASH },
            { key: "net", header: "Net", align: "right", cell: (r) => pnl(r.net) },
            { key: "gross", header: "Gross", align: "right", hideBelow: "md", cell: (r) => pnl(r.gross) },
          ]} />
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-3 py-2">
            <Button disabled={cursors.length === 0} onClick={() => setCursors([])}><T>Newest</T></Button>
            <Button disabled={!d.next_cursor} onClick={() => d.next_cursor && setCursors([...cursors, d.next_cursor])}><T>Older</T></Button>
          </div>
          <div className="space-y-2 border-t border-line p-3 text-xs">
            <Notice tone="info" title={st(d.notice, d.notice_msg)} />
            <div>
              <div className="font-medium text-ink-2"><T>Not included</T></div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-ink-3" aria-label={t("Sources not included")}>
                {d.excluded_sources.map((e) => <li key={e.source}><code>{e.source}</code>: {st(e.label, e.label_msg)}</li>)}
              </ul>
            </div>
          </div>
        </div>
      )}</QueryView>
    </Card>
  );
}

export function ControlPage() {
  const overview = useEaOverview();
  const windowOpen = useWindowOpen(overview.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, [["ea"]]);
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  return (
    <>
      <PageHeader title="Trading Control Center" description="Strategy PAPER in one place: TECHI Strategy EA portfolios in the EA's virtual ledger (experimental and formally qualified PAPER) and the exploratory research PAPER replays. No broker order is sent from this page." />
      <QueryView query={overview}>
        {(data) => {
          const current = selected && data.portfolios.some((p) => p.id === selected) ? selected : data.portfolios[0]?.id ?? null;
          return (
            <div className="space-y-3">
              {overview.isError && <Notice tone="warn" title="The API did not answer: showing the last loaded state" />}
              <StatusBar data={data} />
              <div className="grid gap-3 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
                <PortfoliosCard data={data} selected={current} onSelect={setSelected} onCreate={() => setCreating(true)} />
                {current ? <PortfolioPanel key={current} id={current} data={data} ask={reauth.ask} />
                  : <Card title="Portfolio"><EmptyState compact title="No EA portfolio yet" /></Card>}
              </div>
            </div>
          );
        }}
      </QueryView>
      <ExploratoryPaperCard />
      <LedgerCard />
      {creating && overview.data && <CreateDialog data={overview.data} ask={reauth.ask} onClose={() => setCreating(false)} />}
      {reauth.dialog}
    </>
  );
}

// --------------------------------------------------------------------------- status bar
function Segment({ label, tone, children, title }: { label: string; tone: Tone; children: ReactNode; title?: string }) {
  const t = useT();
  return (
    <div className="flex min-w-0 items-center gap-1.5 whitespace-nowrap" title={title}>
      <StatusDot tone={tone} />
      <span className="text-ink-3">{t(label)}</span>
      <span className="font-medium text-ink">{children}</span>
    </div>
  );
}

function StatusBar({ data }: { data: EaOverview }) {
  const t = useT();
  const st = useServerText();
  const g = data.gateway;
  const bridge = g.ea_bridge.bridge;
  const account = g.account;
  const connTone: Tone = g.connection === "connected" ? "ok" : g.connection === "stale" ? "warn" : g.connection === "not_configured" ? "neutral" : "bad";
  const keyTone: Tone = bridge?.writes === "available" ? "ok" : bridge ? "bad" : "neutral";
  const lastOk = g.ea_bridge.last_ok_at;
  return (
    <section aria-label={t("Trading status")} className="rounded-lg border border-line bg-surface px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
        <Segment label="Environment" tone={data.environment === "production" ? "info" : "neutral"}>{data.environment.toUpperCase()}</Segment>
        <Segment label="Broker" tone={connTone} title={g.detail ? st(g.detail) : undefined}>
          <StatusPill state={g.connection} />
        </Segment>
        <Segment label="Account" tone={g.terminal_live ? "ok" : "warn"} title={g.terminal_problem ? st(g.terminal_problem) : undefined}>
          {account?.broker_server ? `${account.broker_server} · ${account.account_login_masked ?? DASH} · ${account.broker_company ?? DASH}` : t("unknown")}
          {account?.account_kind && <span className="ml-1 text-ink-3">{account.account_kind.toUpperCase()}</span>}
        </Segment>
        <Segment label="EA bridge" tone={keyTone} title={bridge?.refusal ?? g.ea_bridge.last_error ?? undefined}>
          {bridge ? t(bridge.writes === "available" ? "signing ready" : "writes refused") : t(g.ea_bridge.configured ? "no answer yet" : "not configured")}
        </Segment>
        <Segment label="Telemetry" tone={lastOk ? "ok" : "neutral"} title={g.ea_bridge.last_error ?? undefined}>
          {lastOk ? <Timestamp iso={lastOk} /> : t("not imported yet")}
        </Segment>
        <Segment label="Execution" tone={data.locks.broker_writes_locked ? "bad" : "warn"}>
          <span className="inline-flex items-center gap-1"><Lock className="size-3" aria-hidden />{t(data.locks.broker_writes_locked ? "BROKER WRITES LOCKED" : "BROKER WRITES LIFTED")}</span>
        </Segment>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 border-t border-line pt-1.5" aria-label={t("Trading modes")}>
        <Badge tone="info" title={t("The AI analysis ledger (signal_paper); separate from every EA portfolio")}>{t("AI FUSION PAPER")}</Badge>
        <Badge tone={KIND.experimental_paper.tone} title={t(KIND.experimental_paper.hint)}>{t(KIND.experimental_paper.label)}</Badge>
        <Badge tone={KIND.qualified_paper.tone} title={t(KIND.qualified_paper.hint)}>{t(KIND.qualified_paper.label)}</Badge>
        <Badge tone="neutral" title={t(data.locks.demo_blocked_reason ?? "")}><Lock className="size-3" aria-hidden />{t("DEMO · LOCKED")}</Badge>
        <Badge tone="neutral" title={t("No REAL mode exists in this build")}>{t("REAL · UNAVAILABLE")}</Badge>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------------- portfolios
/** "SF-XAU-M15-MOM-001-C07-01" -> "C07-01 · M15" style short name for narrow tables (full id in the title). */
function shortStrategy(id: string | null): string {
  if (!id) return "?";
  const m = /^SF-[A-Z]+-(M\d+|H\d+)-[A-Z]+-\d+(?:-(C\d+-\d+))?$/.exec(id);
  return m?.[2] ? `${m[2]} · ${m[1]}` : id;
}

function KindTag({ kind, compact }: { kind: EaKind; compact?: boolean }) {
  const t = useT();
  // compact (portfolio table): a short label, the full name stays in the title
  return <Badge tone={KIND[kind].tone} title={`${t(KIND[kind].label)}: ${t(KIND[kind].hint)}`}>{t(compact ? KIND[kind].short : KIND[kind].label)}</Badge>;
}

function ControlTag({ state }: { state: EaControlState }) {
  const t = useT();
  return <Badge tone={CONTROL[state].tone}>{t(CONTROL[state].label)}</Badge>;
}

function HealthTag({ p }: { p: EaPortfolio }) {
  const t = useT();
  const h = HEALTH[p.ea.health] ?? HEALTH.no_telemetry!;
  const age = p.ea.heartbeat_age_seconds;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs" title={p.ea.status_error ?? undefined}>
      <StatusDot tone={h.tone} />
      <span>{t(h.label)}</span>
      {age != null && <span className="tabular-nums text-ink-3">{t("{s}s", { s: Math.round(age) })}</span>}
    </span>
  );
}

function PortfoliosCard({ data, selected, onSelect, onCreate }: { data: EaOverview; selected: string | null; onSelect: (id: string) => void; onCreate: () => void }) {
  return (
    <Card title="Portfolios" subtitle="Virtual capital; telemetry from the EA" padded={false}
      actions={<Button onClick={onCreate}><Plus className="size-3.5" aria-hidden /><T>New portfolio</T></Button>}>
      <DataTable
        dense
        rows={data.portfolios}
        rowKey={(p) => p.id}
        selected={selected}
        onRowClick={(p) => onSelect(p.id)}
        empty={<EmptyState compact title="No EA portfolio yet" />}
        columns={[
          { key: "id", header: "Portfolio", cell: (p) => <span><span className="font-mono text-xs text-ink">{p.id}</span>{p.archived_at && <span className="ml-1 text-ink-3">✕</span>}</span> },
          { key: "kind", header: "Mode", cell: (p) => <KindTag kind={p.kind} compact /> },
          { key: "strategy", header: "Strategy", hideBelow: "lg", cell: (p) => p.assignment ? <span className="block max-w-[13rem] truncate" title={`${p.assignment.strategy_id ?? "?"} v${p.assignment.version_label ?? "?"}`}>{`${shortStrategy(p.assignment.strategy_id)} v${p.assignment.version_label ?? "?"}`}</span> : DASH },
          { key: "state", header: "State · EA", cell: (p) => <div className="flex flex-col items-start gap-0.5"><ControlTag state={p.control.state} /><HealthTag p={p} /></div> },
          { key: "equity", header: "Equity", align: "right", cell: (p) => num(p.ea.status?.ledger?.equity ?? null) },
          { key: "pnl", header: "Realized", align: "right", cell: (p) => pnl(p.ledger.realized_pnl) },
        ]}
      />
    </Card>
  );
}

// --------------------------------------------------------------------------- one portfolio
function PortfolioPanel({ id, data, ask }: { id: string; data: EaOverview; ask: Ask }) {
  const t = useT();
  const detail = useEaPortfolio(id);
  const [confirm, setConfirm] = useState<EaAction | null>(null);
  const inert = bridgeInertReason(data);
  return (
    <QueryView query={detail} loading={<Card title="Portfolio"><Loading /></Card>}>
      {(p) => (
        <div className="space-y-3" role="region" aria-label={t("Portfolio {id}", { id: p.id })}>
          <Card title={p.name} subtitle={`${p.id} · ${t("virtual capital")} ${formatNumber(p.initial_capital, 2)} ${p.currency}`}
            actions={<><KindTag kind={p.kind} /><ControlTag state={p.control.state} /></>}>
            <div className="mb-2 flex flex-wrap items-center gap-1.5">
              {p.control.manifest
                ? <ManifestExpiry until={p.control.manifest.valid_until} />
                : <ManifestExpiry until={p.assignment?.valid_until} source="assignment" />}
              {inert && <Badge tone="neutral" title={inert}>{t("INERT")}</Badge>}
            </div>
            <Controls p={p} onAction={setConfirm} inert={inert} />
            <div className="mt-3 grid gap-4 lg:grid-cols-2">
              <AssignmentBlock p={p} />
              <LiveBlock p={p} />
            </div>
          </Card>
          <PositionsBlock p={p} />
          <EquityBlock id={p.id} currency={p.currency} />
          <TradesBlock id={p.id} />
          <AssignmentForm p={p} data={data} ask={ask} />
          {confirm && <ConfirmAction p={p} action={confirm} ask={ask} onClose={() => setConfirm(null)} />}
        </div>
      )}
    </QueryView>
  );
}

/** UI-1 (A7-10): why the bridge cannot deliver a start/resume, from the server's own state; null when it can. */
export function bridgeInertReason(data: EaOverview): string | null {
  const b = data.gateway.ea_bridge;
  // The gateway's own refusal (files dir, state dir or HMAC key missing) is the most specific reason.
  if (b.bridge?.writes === "refused") return b.bridge.refusal ?? "The EA bridge refuses writes";
  if (!b.configured) return "The EA bridge is not configured";
  // configured but not writable: the API side lacks the gateway admin access.
  if (!b.writable) return "The EA bridge has no write access";
  return null;
}

function allowed(p: EaPortfolioDetail, action: EaAction, inert: string | null = null): string | null {
  const s = p.control.state;
  if (p.archived_at && (action === "start" || action === "resume")) return "The portfolio is archived";
  // Risk-reducing actions (pause, stop, emergency stop) stay available while the bridge is inert.
  if (inert && (action === "start" || action === "resume")) return `INERT: ${inert}`;
  if (action === "start") return p.assignment?.status === "active" ? null : "Assign a strategy version first";
  if (s === "not_started") return "Nothing was started on this portfolio";
  if (action === "resume") return s === "paused" ? null : "Resume needs a paused portfolio";
  if (action === "pause") return s === "running" ? null : "Pause needs a running portfolio";
  return null;
}

/** UI-1 (A7-08): the delivered manifest's expiry with a countdown; amber below 4 hours, red once expired. */
export function ManifestExpiry({ until, source = "manifest" }: { until: string | null | undefined; source?: "manifest" | "assignment" }) {
  const t = useT();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);
  const assignment = source === "assignment";
  if (!until || Number.isNaN(Date.parse(until))) return <Badge tone="neutral">{t(assignment ? "No assignment expiry" : "No manifest expiry")}</Badge>;
  const left = Date.parse(until) - now;
  if (left <= 0) return <Badge tone="bad">{t(assignment ? "Assignment expired" : "Manifest expired")}</Badge>;
  const hours = Math.floor(left / 3_600_000);
  const minutes = Math.floor((left % 3_600_000) / 60_000);
  return (
    <Badge tone={left < 4 * 3_600_000 ? "warn" : "neutral"} title={until}>
      {t(assignment ? "Assignment expires in {h} h {m} min" : "Manifest expires in {h} h {m} min", { h: hours, m: minutes })}
    </Badge>
  );
}

function Controls({ p, onAction, inert }: { p: EaPortfolioDetail; onAction: (a: EaAction) => void; inert: string | null }) {
  const t = useT();
  const last = p.control.effects;
  const order: EaAction[] = ["start", "pause", "resume", "stop"];
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label={t("Control actions")}>
        {order.map((a) => {
          const why = allowed(p, a, inert);
          return (
            <Button key={a} tone={ACTIONS[a].tone === "primary" ? "primary" : "neutral"} disabled={why !== null} title={t(why ?? ACTIONS[a].effect)} onClick={() => onAction(a)}>
              {ICONS[a]}{t(ACTIONS[a].label)}
            </Button>
          );
        })}
        <span className="text-xs text-ink-3" data-testid="last-effect">
          {last ? t("New entries: {e} · Positions: {p}", { e: t(ENTRY_EFFECT[last.new_entries]?.label ?? last.new_entries), p: t(ENTRY_EFFECT[last.positions]?.label ?? last.positions) }) : t("No action delivered yet")}
        </span>
      </div>
      <Button tone="danger" disabled={allowed(p, "emergency_stop") !== null} title={t(ACTIONS.emergency_stop.effect)} onClick={() => onAction("emergency_stop")}>
        {ICONS.emergency_stop}{t(ACTIONS.emergency_stop.label)}
      </Button>
    </div>
  );
}

function AssignmentBlock({ p }: { p: EaPortfolioDetail }) {
  const t = useT();
  const a = p.assignment;
  if (!a) return <section aria-label={t("Assignment")}><EmptyState compact title="No strategy version assigned" /></section>;
  const r = a.risk;
  const loosened = a.details?.risk_loosened_vs_version?.risk_per_trade;
  return (
    <section aria-label={t("Assignment")}>
      <h3 className="mb-1.5 text-xs font-semibold text-ink-3"><T>Assignment and risk</T></h3>
      <KeyValue items={[
        ["Strategy", <span key="s">{a.strategy_id} v{a.version_label} <span className="font-mono text-xs text-ink-3">{a.version_id.slice(0, 10)}</span></span>],
        ["Status", t(a.status === "active" ? "active" : "withdrawn")],
        ["Trading mode", a.trading_mode],
        ["Qualification", a.counts_as_qualification ? t("counts as qualified PAPER") : t("not qualification")],
        ["Symbol", `${a.symbol} ${a.timeframe ?? ""}`],
        ["Risk per trade", <span key="r" className="tabular-nums">{formatPercent(r.risk_per_trade, 2)}{loosened ? <span className="ml-2 text-amber-500">{t("above the version's {v} (experimental only)", { v: formatPercent(loosened.version, 2) })}</span> : null}</span>],
        ["Max positions · trades/day", <span key="m" className="tabular-nums">{r.max_positions} · {r.max_trades_per_day}</span>],
        ["Daily loss · drawdown limit", <span key="d" className="tabular-nums">{formatPercent(r.max_daily_loss, 1)} · {formatPercent(r.max_drawdown, 1)}</span>],
        ["Cooldown · margin · leverage cap", <span key="c" className="tabular-nums">{r.cooldown_bars} · {formatPercent(r.max_margin_usage, 0)} · 1:{r.leverage_cap}</span>],
        ["Sessions", a.sessions.rule === "none" ? t("no session filter") : t("break −{b} min · open +{o} min · weekend −{w} min", { b: a.sessions.before_break_minutes, o: a.sessions.after_open_minutes, w: a.sessions.weekend_close_buffer_minutes })],
        ["Costs", t("commission {c}/lot · slippage {s} pts", { c: a.costs.commission_per_lot_round_turn, s: a.costs.slippage_points })],
        ["Manifest validity", t("{h} h per start", { h: a.manifest_hours })],
      ]} />
    </section>
  );
}

function LiveBlock({ p }: { p: EaPortfolioDetail }) {
  const t = useT();
  const s = p.ea.status;
  const l = s?.ledger;
  const decision = s?.last_risk_decision;
  return (
    <section aria-label={t("Live monitoring")}>
      <h3 className="mb-1.5 flex items-center gap-2 text-xs font-semibold text-ink-3"><T>Live monitoring</T><HealthTag p={p} /></h3>
      {!s ? (
        <p className="py-6 text-center text-xs text-ink-3">{t(p.ea.health === "unreadable" ? "The EA status file could not be read ({e})" : "No EA telemetry for this portfolio yet", { e: p.ea.status_error ?? "?" })}</p>
      ) : (
        <KeyValue items={[
          ["EA state", <span key="st" className="font-mono text-xs">{s.state}</span>],
          ["Heartbeat", <Timestamp key="h" iso={s.heartbeat_at} />],
          ["Last bar", s.last_bar?.open_time ? `${s.last_bar.timeframe ?? ""} ${s.last_bar.open_time}` : DASH],
          ["Last signal", s.last_signal ? `${(s.last_signal.side ?? "none").toUpperCase()}${s.last_signal.reasons?.length ? ` · ${s.last_signal.reasons.join(", ")}` : ""}` : DASH],
          ["Last risk decision", decision ? (
            <span key="d" className={cx(decision.decision === "rejected" && "text-amber-700 dark:text-amber-300")}>
              {(decision.decision ?? "").toUpperCase()}{decision.code ? ` · ${decision.code}` : ""}{decision.detail ? ` · ${decision.detail}` : ""}
            </span>) : DASH],
          ["Balance · equity", <span key="b" className="tabular-nums">{formatNumber(l?.balance, 2)} · {formatNumber(l?.equity, 2)}</span>],
          ["Realized · unrealized", <span key="u">{pnl(l?.realized_pnl)} · {pnl(l?.unrealized_pnl)}</span>],
          ["Daily P&L", pnl(l?.daily_pnl)],
          ["Max drawdown", <span key="dd" className="tabular-nums">{formatPercent(l?.max_drawdown ?? null, 2)}</span>],
          ["Manifest", s.manifest?.refusal ? <span key="mr" className="text-rose-600 dark:text-rose-400">{t("refused: {r}", { r: s.manifest.refusal })}</span> : s.manifest?.seq != null ? t("seq {n} accepted", { n: s.manifest.seq }) : DASH],
          ...(s.errors?.length ? [["Errors", s.errors.join(" · ")] as [string, ReactNode]] : []),
        ]} />
      )}
    </section>
  );
}

function PositionsBlock({ p }: { p: EaPortfolioDetail }) {
  const rows = p.ea.status?.ledger?.open_positions ?? [];
  return (
    <Card title="Open virtual positions" subtitle="EA virtual ledger: no broker position" padded={false}>
      <DataTable dense rows={rows} rowKey={(r) => r.ticket} empty={<EmptyState compact title="No open virtual position" />} columns={[
        { key: "ticket", header: "Ticket", cell: (r) => <span className="font-mono text-xs">{r.ticket}</span> },
        { key: "side", header: "Side", cell: (r) => r.side.toUpperCase() },
        { key: "volume", header: "Volume", align: "right", cell: (r) => num(r.volume) },
        { key: "entry", header: "Entry", align: "right", cell: (r) => num(r.entry_price) },
        { key: "sl", header: "SL", align: "right", cell: (r) => num(r.sl) },
        { key: "tp", header: "TP", align: "right", cell: (r) => num(r.tp) },
        { key: "bars", header: "Bars", align: "right", hideBelow: "md", cell: (r) => num(r.bars_held, 0) },
        { key: "unrealized", header: "Unrealized", align: "right", cell: (r) => pnl(r.unrealized) },
        { key: "opened", header: "Opened", hideBelow: "lg", cell: (r) => <Timestamp iso={r.opened_at} /> },
      ]} />
    </Card>
  );
}

function EquityBlock({ id, currency }: { id: string; currency: string }) {
  const t = useT();
  const equity = useEaEquity(id);
  return (
    <Card title="Equity and drawdown" subtitle="Realized balance after each closed virtual trade (EA ledger); the live equity includes open positions">
      <QueryView query={equity}>
        {(e) => (
          <div className="grid gap-3 lg:grid-cols-[minmax(0,3fr)_minmax(0,1fr)]">
            <LineChart label="Balance" height={160} series={[{ name: t("Balance ({c})", { c: currency }), className: "stroke-sky-500",
              points: e.points.map((pt) => ({ t: Date.parse(pt.t), v: pt.balance })) }]} />
            <KeyValue items={[
              ["Max drawdown", <span key="m" className="tabular-nums">{formatPercent(e.max_drawdown, 2)}</span>],
              ["Current drawdown", <span key="c" className="tabular-nums">{formatPercent(e.current_drawdown, 2)}</span>],
              ["Live equity", e.live ? <span key="l" className="tabular-nums">{formatNumber(e.live.equity, 2)}</span> : DASH],
              ["Closed trades", <span key="n" className="tabular-nums">{e.points.length - 1}</span>],
            ]} />
          </div>
        )}
      </QueryView>
    </Card>
  );
}

function TradesBlock({ id }: { id: string }) {
  const trades = useEaTrades(id);
  return (
    <Card title="Trade history" subtitle="Closed virtual trades imported from the EA ledger" padded={false}>
      <QueryView query={trades}>
        {(d) => (
          <DataTable dense rows={d.trades} rowKey={(r) => String(r.trade_seq)} empty={<EmptyState compact title="No closed virtual trade yet" />} columns={[
            { key: "seq", header: "#", align: "right", cell: (r) => num(r.trade_seq, 0) },
            { key: "side", header: "Side", cell: (r) => r.side.toUpperCase() },
            { key: "volume", header: "Volume", align: "right", cell: (r) => num(r.volume) },
            { key: "entry", header: "Entry", align: "right", cell: (r) => num(r.entry_price) },
            { key: "exit", header: "Exit", align: "right", cell: (r) => num(r.exit_price) },
            { key: "reason", header: "Exit reason", cell: (r) => r.exit_reason.toUpperCase() },
            { key: "net", header: "Net", align: "right", cell: (r) => pnl(r.net) },
            { key: "balance", header: "Balance", align: "right", hideBelow: "md", cell: (r) => num(r.balance_after) },
            { key: "closed", header: "Closed", hideBelow: "lg", cell: (r) => <Timestamp iso={r.exit_time} /> },
          ]} />
        )}
      </QueryView>
    </Card>
  );
}

// --------------------------------------------------------------------------- forms
function AssignmentForm({ p, data, ask }: { p: EaPortfolioDetail; data: EaOverview; ask: Ask }) {
  const t = useT();
  const versions = data.versions.filter((v) => v.allowed[p.kind]);
  const [version, setVersion] = useState(p.assignment?.version_id ?? versions[0]?.version_id ?? "");
  const [mode, setMode] = useState<EaTradingMode>(p.assignment?.trading_mode ?? "STRATEGY_ONLY");
  const [risk, setRisk] = useState("");
  const [reason, setReason] = useState("");
  const [confirmIncrease, setConfirmIncrease] = useState(false);
  const riskValue = risk.trim() ? Number(risk) / 100 : undefined;
  // operator decision 2026-11-26: experimental default 0.25 %; above it (up to 1 %) only with an explicit confirmation
  const increase = p.kind === "experimental_paper" && riskValue !== undefined && riskValue > EXPERIMENTAL_DEFAULT_RISK;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    ask({
      title: "Record EA assignment",
      detail: `${p.id} · ${versions.find((v) => v.version_id === version)?.strategy_id ?? version.slice(0, 12)} · ${mode}`,
      confirmLabel: "Record assignment",
      run: (reauth) => eaApi.assign(reauth, p.id, { version_id: version, trading_mode: mode, reason: reason.trim(),
        ...(riskValue !== undefined ? { risk: { risk_per_trade: riskValue } } : {}),
        ...(increase ? { confirm_risk_increase: true } : {}) }),
      done: () => { setReason(""); setConfirmIncrease(false); },
    });
  };
  const active = p.assignment?.status === "active";
  return (
    <Card title="Assignment" subtitle="Append-only record; a running EA keeps its manifest until the next start">
      {p.kind === "qualified_paper" && versions.length === 0 && (
        <div className="mb-3"><Notice tone="warn" title="No version is eligible for qualified PAPER (lifecycle state qualified_paper_eligible)" /></div>
      )}
      <form onSubmit={submit} aria-label={t("Assign a strategy version to {id}", { id: p.id })} className="grid gap-3 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <label className="block text-xs text-ink-3"><T>Strategy version</T>
          <select className={FIELD} value={version} onChange={(e) => setVersion(e.target.value)} disabled={Boolean(p.archived_at)}>
            {versions.map((v) => <option key={v.version_id} value={v.version_id}>{`${v.strategy_id} v${v.version_label} · ${v.instrument} ${v.timeframe} · ${v.lifecycle_state}`}</option>)}
          </select>
        </label>
        <label className="block text-xs text-ink-3"><T>Trading mode</T>
          <select className={FIELD} value={mode} onChange={(e) => setMode(e.target.value as EaTradingMode)}>
            <option value="STRATEGY_ONLY">{"STRATEGY_ONLY"}</option>
            <option value="HYBRID">{"HYBRID"}</option>
          </select>
        </label>
        <label className="block text-xs text-ink-3"><T>{p.kind === "experimental_paper" ? "Risk per trade % (experimental: default 0.25, up to 1)" : "Risk per trade % (only lower)"}</T>
          <input className={cx(FIELD, "tabular-nums")} inputMode="decimal" value={risk} onChange={(e) => setRisk(e.target.value)} placeholder={t(p.kind === "experimental_paper" ? "0.25 (default)" : "version default")} />
        </label>
        {increase && (
          <label className="flex items-start gap-2 text-xs text-amber-500 md:col-span-3">
            <input type="checkbox" required checked={confirmIncrease} onChange={(e) => setConfirmIncrease(e.target.checked)} />
            <span>{t("I confirm the risk increase above the experimental default of 0.25 % (recorded in the audit log under my name)")}</span>
          </label>
        )}
        <label className="block text-xs text-ink-3 md:col-span-3"><T>Reason</T>
          <input className={FIELD} required minLength={3} maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} placeholder={t("Why (kept in the audit log)")} />
        </label>
        <div className="flex flex-wrap items-center gap-2 md:col-span-3">
          <Button type="submit" tone="primary" disabled={!version || reason.trim().length < 3 || Boolean(p.archived_at)}>{t(active ? "Replace assignment" : "Assign")}</Button>
          <Button disabled={!active || reason.trim().length < 3} title={t("Withdraws the assignment and revokes the EA manifest")}
            onClick={() => ask({ title: "Withdraw assignment", detail: p.id, confirmLabel: "Withdraw", danger: true,
              run: (reauth) => eaApi.withdraw(reauth, p.id, reason.trim()), done: () => setReason("") })}><T>Withdraw</T></Button>
          <Button disabled={active || Boolean(p.archived_at) || reason.trim().length < 3}
            onClick={() => ask({ title: "Archive portfolio", detail: p.id, confirmLabel: "Archive", danger: true,
              run: (reauth) => eaApi.archive(reauth, p.id, reason.trim()), done: () => setReason("") })}><T>Archive</T></Button>
          {mode === "HYBRID" && <span className="text-xs text-ink-3"><T>HYBRID entries need a valid AI context; results never count as STRATEGY_ONLY</T></span>}
        </div>
      </form>
    </Card>
  );
}

function ConfirmAction({ p, action, ask, onClose }: { p: EaPortfolioDetail; action: EaAction; ask: Ask; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const spec = ACTIONS[action];
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const text = reason.trim();
    if (spec.reauth) {
      onClose();
      ask({ title: spec.label, detail: `${p.id} · ${t(spec.effect)}`, confirmLabel: spec.label,
        run: (reauth) => eaApi.control(reauth, p.id, action, text) });
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await eaApi.control({}, p.id, action, text);
      onClose();
    } catch (failure) {
      setError(errorText(failure, t, st));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={t("{action}: {id}", { action: t(spec.label), id: p.id })} onClose={onClose} labelledBy="ea-confirm-title">
      <form onSubmit={submit} className="space-y-3" aria-label={t("Confirm {action}", { action: t(spec.label) })}>
        <p className="text-sm text-ink-2">{t(spec.effect)}</p>
        <p className="text-xs text-ink-3"><T>The EA applies it to its virtual ledger; no broker order is sent.</T></p>
        <label className="block text-xs text-ink-3"><T>Reason</T>
          <input className={FIELD} required minLength={3} maxLength={200} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone={spec.tone === "danger" ? "danger" : "primary"} disabled={busy || reason.trim().length < 3}>{t(spec.label)}</Button>
        </div>
      </form>
    </Modal>
  );
}

function CreateDialog({ data, ask, onClose }: { data: EaOverview; ask: Ask; onClose: () => void }) {
  const t = useT();
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<EaKind>("experimental_paper");
  const [capital, setCapital] = useState("10000");
  const [reason, setReason] = useState("");
  const valid = /^[a-z0-9][a-z0-9-]{2,47}$/.test(id) && name.trim() && Number(capital) >= 100 && reason.trim().length >= 3;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onClose();
    ask({ title: "Create EA portfolio", detail: `${id} · ${t(KIND[kind].label)} · ${capital} USD`, confirmLabel: "Create",
      run: (reauth) => eaApi.create(reauth, { portfolio_id: id, name: name.trim(), kind, initial_capital: Number(capital), currency: "USD", reason: reason.trim() }) });
  };
  return (
    <Modal title="New EA portfolio" onClose={onClose} labelledBy="ea-create-title">
      <form onSubmit={submit} className="space-y-3" aria-label={t("New EA portfolio")}>
        <label className="block text-xs text-ink-3"><T>Portfolio id (a-z, 0-9, -)</T>
          <input className={cx(FIELD, "font-mono")} required value={id} onChange={(e) => setId(e.target.value.toLowerCase())} placeholder="exp-c07-06" />
        </label>
        <label className="block text-xs text-ink-3"><T>Name</T>
          <input className={FIELD} required maxLength={64} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block text-xs text-ink-3"><T>Mode</T>
          <select className={FIELD} value={kind} onChange={(e) => setKind(e.target.value as EaKind)}>
            {data.kinds.map((k) => <option key={k} value={k} disabled={k === "demo" && !data.locks.demo_available}>{t(KIND[k].label)}</option>)}
          </select>
        </label>
        <label className="block text-xs text-ink-3"><T>Virtual capital (USD)</T>
          <input className={cx(FIELD, "tabular-nums")} inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} />
        </label>
        <label className="block text-xs text-ink-3"><T>Reason</T>
          <input className={FIELD} required minLength={3} maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <p className="text-xs text-ink-3">{t(KIND[kind].hint)}</p>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone="primary" disabled={!valid}><T>Create</T></Button>
        </div>
      </form>
    </Modal>
  );
}
