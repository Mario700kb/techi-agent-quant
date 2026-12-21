// Scalping Experimental PAPER (v03.26.0, AQ #34): the operator's panel for the virtual XAUUSD engine.
// It shows what the server's GET /scalping says and sends the four operator writes. It never computes a result of its own, never
// adds results of different evidence classes together and never turns an unknown value into zero. Nothing here can reach a broker,
// and nothing here touches the Intraday PAPER engine.
import { useQueryClient } from "@tanstack/react-query";
import { OctagonMinus, Pause } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api/client";
import { useScalping, type Evidence, type ScalpBound, type ScalpGate, type ScalpPosition, type ScalpingView, type TickStreamView } from "../api/scalping";
import { DASH, formatDuration, formatNumber, formatPercent, formatPrice, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";
import { Meter, TechDetails } from "./kit";
import { errorText, FIELD, useReauth, useWindowOpen } from "./reauth";
import { ActionBadge, Badge, Button, Card, cx, DataTable, FreshnessBadge, Grid, KeyValue, Modal, Money, Notice, OriginBadge, QueryView, Stat, Timestamp } from "./ui";

const NAME = "Scalping Experimental PAPER";

// ------------------------------------------------------------------------------------------------ vocabulary (codes -> English)
export const STATUS: Record<string, [Tone, string]> = {
  off: ["neutral", "Off"], running: ["ok", "Running"], stopped: ["warn", "Stopped"], halted: ["bad", "Halted"],
};
export const BLOCKER: Record<string, string> = {
  not_activated: "Never activated", off: "Off", stopped: "Stopped", halted: "Halted by the engine", not_running: "The engine is not running",
  source_unavailable: "This server does not read prices from the scalping terminal",
  quote_source_changed: "The terminal is not on the account, server and account type of the activation",
  kill_switch: "The global kill switch is engaged", risk_config_unavailable: "The risk configuration cannot be read", quote_unavailable: "No usable XAUUSD quote",
  quote_too_old: "The quote is older than its limit", equity_unavailable: "The virtual equity cannot be computed", daily_loss_breaker: "The daily loss breaker is tripped",
  market_closed: "The broker's market is closed", holiday_session: "A holiday session: no entry", reopen_guard: "Within the first hour after the market reopened",
  close_guard: "The market closes before the holding time and its margin end", stream_unsettled: "The tick stream changed or was interrupted in the last 5 minutes",
  ticks_too_sparse: "Too few ticks in the last minute",
  outside_session: "Outside the entry session (UTC hours, weekdays, no holidays)", quote_clock_ahead: "The quote's time is ahead of the server", server_clock_unknown: "The trade server's clock is unknown", session_closing: "The market closes within the holding time", overload: "Paused after an overload", repeated_errors: "Paused after repeated errors", low_disk: "Not enough free disk",
};
const GATE: Record<string, string> = {
  server: "Allowed by the server configuration", no_broker_route: "No broker route", configuration: "Valid configuration with costs", risk_configuration: "Global risk limits readable",
  ledger: "Virtual ledger consistent", settled: "No position left from an earlier run", kill_switch: "Global kill switch released", quote_coverage: "Measured quote coverage",
  source: "Own terminal on its declared Raw Spread account", tick_stream: "Live tick stream of its own terminal", instrument: "XAUUSD specification known", resources: "Enough server resources",
};
export const REFUSAL: Record<string, string> = {
  daily_baseline_missing: "No baseline for the day yet", daily_loss_breaker: "Daily loss breaker", max_drawdown: "Maximum drawdown reached", spread_too_wide: "Spread too wide",
  max_positions: "Maximum positions reached", entry_rate: "Too many entries in the last minute", entry_cooldown: "Cooldown after the last entry", strategy_loss_cooldown: "Cooldown after a loss of the strategy",
  opposite_exposure: "An opposite position is open", same_price_entry: "Too close to an open entry", averaging_down: "Would average down", invalid_stop_or_target: "Invalid stop or target",
  stop_too_tight: "Stop too tight", reward_risk_below_minimum: "Reward/risk below the minimum after costs", no_eligible_equity: "No eligible equity", daily_risk_exhausted: "The day's risk is used up",
  aggregate_risk_cap: "Aggregate risk cap reached", volume_below_minimum: "Volume below the minimum lot", sizing_check_failed: "Sizing check failed", duplicate_signal: "Duplicate signal",
  conflicting_signals: "Conflicting signals", tick_value_unavailable: "Tick value unavailable", equity_unavailable: "Equity unavailable", margin_insufficient: "Margin insufficient",
};
// protocol 4: a signal of a blocked minute is recorded with its first blocker
for (const [key, text] of Object.entries(BLOCKER)) REFUSAL[key] ??= text;
/** Version 4 follows the broker's session in New York time; the configured UTC hours are not used by it. */
export const P4_KEY = "SQ-XAU-SCALP-PAPER-04";
export const REASON: Record<string, string> = {
  stop_loss: "Stop loss", take_profit: "Take profit", expired: "Time limit", daily_breaker: "Daily breaker", emergency_stop: "Emergency stop", kill_switch: "Kill switch", stopped: "Stopped",
  gap_unresolved: "Unresolved after a gap (may be better than reality)",
};
export const NOTE: Record<string, string> = {
  held_shorter_than_five_polls: "Held for less than five polls", fewer_than_five_ticks: "Fewer than five ticks or one second between entry and exit", polled_after_ticks: "The tick protocol lost its permission; protected with polled quotes", unobserved_gap: "A gap without observations", beyond_the_target_after_a_gap: "First price after the gap was beyond the target; whether the stop came first is unknown",
  quote_source_changed: "The quote source changed", quote_clock_changed: "The quote's clock changed", late_quote: "Priced by a late quote",
};
const CLASSES: Array<[Evidence, string, string]> = [
  ["reliable", "Reliable", "Observed without a gap, held long enough, no administrative close."],
  ["inconclusive", "Inconclusive", "A gap, a late quote, a changed quote source or clock, or a holding time of under ten seconds."],
  ["administrative", "Administrative", "Closed by the daily breaker, an emergency stop or the kill switch."],
];

// ------------------------------------------------------------------------------------------------ small helpers
const usd = (value: number | null | undefined, digits = 2) => formatNumber(value, digits);
const short = (sha: string | null | undefined) => (sha ? sha.slice(0, 12) : DASH);
/** A config fraction shown as a percentage (0.0025 -> "0.25%"). Unknown stays a dash. */
const pct = (value: number | null | undefined) => formatPercent(value, 2);

export function useCode() {
  const t = useT();
  return (code: string | null | undefined, table: Record<string, string>) => (code ? (table[code] ? t(table[code]) : code) : DASH);
}

function Hash({ sha, full = false }: { sha: string | null | undefined; full?: boolean }) {
  return <span className={cx("font-mono text-xs", full && "break-all")} title={sha ?? undefined}>{full ? sha ?? DASH : short(sha)}</span>;
}

// ------------------------------------------------------------------------------------------------ the panel
export function ScalpingPanel() {
  const t = useT();
  const query = useScalping();
  return (
    <section aria-label={t(NAME)} className="space-y-4">
      <QueryView query={query}>{(view) => <Panel view={view} />}</QueryView>
    </section>
  );
}

function Panel({ view }: { view: ScalpingView }) {
  const t = useT();
  const running = view.status === "running";
  const active = view.active;
  const shown = view.experiment?.config ?? view.config.values; // a running experiment keeps its own configuration
  const results = view.results.filter((r) => view.experiment === null || r.experiment_id === view.experiment.id);
  return (
    <>
      <Controls view={view} />
      {view.transport === "ticks" ? (
        <Notice tone="info" title="Every tick is judged, and nothing is sent to a broker">
          {t("Stops, targets and time limits are checked on every tick of the scalping terminal, in order. Commission and slippage are assumptions, and what the broker never sent to the terminal is unknown. Every position is virtual, on a separate USD 10,000 account.")}
        </Notice>
      ) : <Notice tone="info" title="Quotes are read about every 2 seconds, and nothing is sent to a broker">
        {t("Results of positions held for seconds are not reliable evidence: the engine sees a price only at each poll, so a stop, a target or a fill inside a poll is never observed. Every position is virtual, on a separate USD 10,000 account. Intraday PAPER is a different engine with a different account.")}
      </Notice>}
      {view.tick_stream && <TickStreamCard stream={view.tick_stream} />}
      <Grid className="xl:grid-cols-2">
        <QuoteCard view={view} />
        <AccountCard view={view} cfg={shown} />
      </Grid>
      <Card title="Active positions" subtitle={t("At most {n} at the same time; each is virtual.", { n: view.risk.max_positions })} padded={false}
        actions={<Badge tone={active.length ? "info" : "neutral"}>{t("{n} of {max}", { n: active.length, max: view.risk.max_positions })}</Badge>}>
        <PositionsTable rows={active} maxHold={shown.max_holding_seconds ?? null} live empty={<p className="p-4 text-sm text-ink-3"><T>No active position.</T></p>} />
      </Card>
      <Grid className="xl:grid-cols-2">
        <CostsCard view={view} cfg={shown} />
        <RefusalsCard view={view} />
      </Grid>
      <Card title="Closed positions and results" subtitle="Results are kept apart by evidence class and are never added together. They are not a performance claim." padded={false}>
        <div className="space-y-4 p-3 sm:p-4">
          <div className="grid gap-3 md:grid-cols-3">
            {CLASSES.map(([key, label, hint]) => <ClassBlock key={key} cls={key} label={label} hint={hint} rows={results.filter((r) => r.evidence === key)} />)}
          </div>
          {results.some((r) => r.evidence === null) && <p className="text-xs text-ink-3"><T>Some closed positions carry no evidence class; they are not counted above.</T></p>}
        </div>
        <PositionsTable rows={view.recent.slice(0, 15)} maxHold={shown.max_holding_seconds ?? null} empty={<p className="border-t border-line p-4 text-sm text-ink-3"><T>No closed position yet.</T></p>} />
      </Card>
      <ExperimentCard view={view} />
      <ConfigForm key={view.config.version} view={view} locked={running || active.length > 0 || view.closing_all} />
    </>
  );
}

/** MT-4: whether the terminal's ticks arrive completely and in time. A measurement, also while the engine uses polled quotes. */
function TickStreamCard({ stream }: { stream: TickStreamView }) {
  const t = useT();
  const st = useServerText();
  const ms = (value: number | null | undefined) => (value === null || value === undefined ? DASH : `${formatNumber(value, 0)} ms`);
  const three = (q: { p50?: number | null; p95?: number | null; p99?: number | null }) => `${ms(q.p50)} / ${ms(q.p95)} / ${ms(q.p99)}`;
  const { audit } = stream.hour;
  const lost = Object.values(stream.losses).reduce((a, b) => a + b, 0);
  return (
    <Card title="Live tick stream" subtitle="Read only, from the scalping terminal. The numbers belong to the running hour."
      actions={<Badge tone={stream.problem === null ? "ok" : "warn"}>{t(stream.problem === null ? "Live" : "Not live")}</Badge>}>
      {stream.problem !== null && <p className="mb-3 text-xs text-ink-2">{st(stream.problem)}</p>}
      <KeyValue items={[
        ["Ticks this hour", formatNumber(stream.hour.ticks, 0)],
        ["Gateway to decision (p50 / p95 / p99)", <span key="d" className="num">{three(stream.hour.gateway_to_decision_ms)}</span>],
        ["Broker's time to here (p50 / p95 / p99)", <span key="b" className="num">{three(stream.hour.broker_to_api_ms)}</span>],
        ["Reading interval (p50 / p95 / p99)", <span key="i" className="num">{three(stream.hour.collection_interval_ms)}</span>],
        ["Checked against the terminal's history", audit.expected ? t("{missing} missing of {expected} ticks", { missing: audit.missing ?? 0, expected: audit.expected }) : DASH],
        ["Reconnections, interruptions with a loss", `${stream.reconnections}, ${lost}`],
      ]} />
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ status, gates, controls
type Dialog = "activate" | "stop" | "emergency" | null;

function Controls({ view }: { view: ScalpingView }) {
  const t = useT();
  const st = useServerText();
  const code = useCode();
  const running = view.status === "running";
  const [tone, label] = STATUS[view.status] ?? ["neutral", view.status];
  const open = view.gates.filter((g) => !g.ok);
  return (
    <Card className="border-t-[3px] border-t-scalping" title={NAME} subtitle="A virtual XAUUSD engine on its own USD 10,000 account. Off until the operator activates it. After a server restart an activated engine checks its ledger and goes on."
      actions={<><OriginBadge origin="paper" /><Badge tone="accent">{t("EXPERIMENTAL")}</Badge></>}>
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <div>
            <div className="text-xs font-medium text-ink-3"><T>Status</T></div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <Badge tone={view.closing_all ? "warn" : tone}>{view.closing_all ? t("Closing all positions") : t(label)}</Badge>
              {view.status_reason && <span className="text-xs text-ink-2">{st(view.status_reason)}</span>}
              {view.status_at && <span className="text-xs text-ink-3"><Timestamp iso={view.status_at} /></span>}
            </div>
          </div>
          <Stat label="Server permission" value={<Badge tone={view.server_allowed ? "ok" : "bad"}>{t(view.server_allowed ? "Allowed" : "Not allowed")}</Badge>} />
          <Stat label="Engine heartbeat" value={<span className="text-sm"><Timestamp iso={view.last_tick_at} /></span>} />
          <div className="ml-auto"><ScalpingStops view={view} /></div>
        </div>
        {view.closing_all && <Notice tone="warn" title="Closing all positions"><T>Every open virtual position is being closed at the next observed price. No new entry is made.</T></Notice>}
        {view.problem && <Notice tone="bad" title="Configuration problem">{st(view.problem)}</Notice>}
        {!running && open.length > 0 && (
          <Notice tone="warn" title={t("Activation is disabled: {n} condition(s) open", { n: open.length })}>
            {open.map((g) => t(GATE[g.key] ?? g.label)).join("; ")}
          </Notice>
        )}
        {view.blockers.length > 0 && (
          <div>
            <h3 className="mb-1.5 text-sm font-semibold text-ink-2"><T>Why no entry is possible now</T></h3>
            <ul className="flex flex-wrap gap-1.5" aria-label={t("Current blockers")}>
              {view.blockers.map((b) => <li key={b}><Badge tone="warn" title={b}>{code(b, BLOCKER)}</Badge></li>)}
            </ul>
          </div>
        )}
        <Gates gates={view.gates} eligible={view.eligible} />
        <p className="text-xs text-ink-3"><T>A stop is final for this activation: only a new activation with your password and a code starts the engine again. Both stops affect this virtual engine only.</T></p>
      </div>
    </Card>
  );
}

/** Activate, stop new entries, emergency stop: the engine's own controls, wherever they are shown. */
export function ScalpingStops({ view }: { view: ScalpingView }) {
  const t = useT();
  const [dialog, setDialog] = useState<Dialog>(null);
  const running = view.status === "running";
  const open = view.gates.filter((g) => !g.ok);
  const canActivate = view.server_allowed && open.length === 0 && !running && !view.closing_all && view.problem === null;
  const canEmergency = (running || view.active.some((p) => p.status === "open")) && !view.closing_all;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        {/* neutral on purpose: a filled coral button never stands next to the emergency stop */}
        <Button disabled={!canActivate} onClick={() => setDialog("activate")}
          title={canActivate ? undefined : t("Activation needs every condition met and the engine not running.")}><T>Activate</T></Button>
        <Button disabled={!running} onClick={() => setDialog("stop")}><Pause className="size-4" aria-hidden /><T>Stop new entries</T></Button>
        <span className="mx-1 hidden h-8 border-l border-line sm:block" aria-hidden />
        <Button tone="danger" disabled={!canEmergency} onClick={() => setDialog("emergency")}><OctagonMinus className="size-4" aria-hidden /><T>Emergency stop</T></Button>
      </div>
      {dialog === "activate" && <ActivateDialog view={view} onClose={() => setDialog(null)} />}
      {dialog === "stop" && <StopDialog emergency={false} onClose={() => setDialog(null)} />}
      {dialog === "emergency" && <StopDialog emergency onClose={() => setDialog(null)} />}
    </>
  );
}

function Gates({ gates, eligible }: { gates: ScalpGate[]; eligible: boolean }) {
  const t = useT();
  const st = useServerText();
  return (
    <TechDetails summary={t("Conditions for activation: {state}", { state: t(eligible ? "all met" : "some open") })} defaultOpen={!eligible}>
      <KeyValue items={gates.map((g): [ReactNode, ReactNode] => [
        t(GATE[g.key] ?? g.label),
        <span key={g.key}><Badge tone={g.ok ? "ok" : "warn"}>{t(g.ok ? "met" : "open")}</Badge>{!g.ok && g.note && <span className="ml-2 text-xs text-ink-3">{st(g.note)}</span>}</span>,
      ])} />
      <p className="mt-2 text-xs text-ink-3"><T>Meeting every condition means technical readiness for a virtual experiment. It says nothing about a trading edge.</T></p>
    </TechDetails>
  );
}

function ActivateDialog({ view, onClose }: { view: ScalpingView; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const [reference, setReference] = useState("");
  const [data, setData] = useState(false);
  const [virtual, setVirtual] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const text = reference.trim();
  const valid = text.length >= 8 && text.length <= 255 && data && virtual && password !== "" && code.trim() !== "";
  const c = view.config.values;
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      await api.scalpingActivate({ password, code: code.trim(), protocol_sha256: view.protocol.sha256, config_sha256: view.config.sha256, data_use_reference: text, data_use_confirmed: true, virtual_only_confirmed: true });
      setPassword("");
      await client.invalidateQueries({ queryKey: ["scalping"] });
      onClose();
    } catch (failure) {
      setError(errorText(failure, t, st));
      setCode("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Activate Scalping Experimental PAPER?" onClose={onClose} labelledBy="scalping-activate-title">
      <form onSubmit={submit} aria-label={t("Activate Scalping Experimental PAPER")} className="space-y-3">
        <p className="text-sm text-ink-2"><T>You start a virtual experiment on a separate USD 10,000 account, with these limits fixed for the whole experiment. Nothing is sent to a broker.</T></p>
        <KeyValue items={[
          ["Risk per position", pct(c.risk_per_position)], ["Maximum open positions", c.max_positions ?? DASH], ["Aggregate stop risk", pct(c.max_aggregate_risk)],
          ["Daily equity drawdown limit", pct(c.daily_drawdown_limit)], ["Maximum holding time", c.max_holding_seconds === undefined ? DASH : formatDuration(c.max_holding_seconds)],
          ["Minimum reward/risk after costs", formatNumber(c.min_reward_risk, 2)],
          ["Protocol", <Hash key="p" sha={view.protocol.sha256} full />], ["Configuration", <Hash key="c" sha={view.config.sha256} full />],
        ]} />
        <label className="block text-xs text-ink-3"><T>Data-use reference</T>
          <input className={FIELD} value={reference} maxLength={255} onChange={(e) => setReference(e.target.value)} aria-describedby="scalping-reference-hint" />
        </label>
        <p id="scalping-reference-hint" className="-mt-2 text-[11px] text-ink-3"><T>Where the use of new quotes is recorded (8 to 255 characters).</T></p>
        <label className="flex items-start gap-2 text-sm text-ink-2">
          <input type="checkbox" className="mt-1" checked={data} onChange={(e) => setData(e.target.checked)} />
          <span><T>I confirm that only new XAUUSD quotes after this moment are used, as the protocol states.</T></span>
        </label>
        <label className="flex items-start gap-2 text-sm text-ink-2">
          <input type="checkbox" className="mt-1" checked={virtual} onChange={(e) => setVirtual(e.target.checked)} />
          <span><T>I confirm that every position is virtual and that nothing is sent to a broker.</T></span>
        </label>
        <p className="text-xs text-ink-3"><T>An approval decision always needs your password and a new code from your authenticator app.</T></p>
        <label className="block text-xs text-ink-3"><T>Password</T>
          <input type="password" autoComplete="current-password" required className={FIELD} value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <label className="block text-xs text-ink-3"><T>Authenticator code</T>
          <input inputMode="numeric" autoComplete="one-time-code" required maxLength={16} className={FIELD} value={code} onChange={(e) => setCode(e.target.value)} />
        </label>
        {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone="primary" disabled={busy || !valid}>{busy ? "Working…" : "Activate"}</Button>
        </div>
      </form>
    </Modal>
  );
}

function StopDialog({ emergency, onClose }: { emergency: boolean; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const text = reason.trim();
  const valid = text.length >= 3 && text.length <= 200;
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      await (emergency ? api.scalpingEmergencyStop(text) : api.scalpingStop(text));
      await client.invalidateQueries({ queryKey: ["scalping"] });
      onClose();
    } catch (failure) {
      setError(errorText(failure, t, st));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={emergency ? "Emergency stop of Scalping Experimental PAPER?" : "Stop new entries of Scalping Experimental PAPER?"} onClose={onClose} labelledBy="scalping-stop-title">
      <form onSubmit={submit} aria-label={t(emergency ? "Emergency stop" : "Stop new entries")} className="space-y-3">
        <p className="text-sm text-ink-2">
          {emergency
            ? <T>This closes every open virtual scalping position at the next observed price and stops new entries. Intraday PAPER is not affected, and nothing is sent to a broker.</T>
            : <T>No new virtual entry is made. Open virtual positions run to their stop, target or time limit.</T>}
        </p>
        <label className="block text-xs text-ink-3"><T>Reason (3 to 200 characters)</T>
          <input className={FIELD} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />
        </label>
        {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone={emergency ? "danger" : "primary"} disabled={busy || !valid}>{busy ? "Working…" : emergency ? "Close all and stop" : "Stop new entries"}</Button>
        </div>
      </form>
    </Modal>
  );
}

// ------------------------------------------------------------------------------------------------ market and account
function QuoteCard({ view }: { view: ScalpingView }) {
  const t = useT();
  const q = view.quote;
  const stale = q.age_seconds !== null && q.age_seconds > q.max_age_seconds;
  return (
    <Card title="XAUUSD quote" subtitle={view.transport === "ticks" ? "The latest tick of the scalping terminal." : "The monitor's poll, about every 2 seconds. Not a tick stream."} actions={<FreshnessBadge freshness={q.freshness} />}>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat label="Bid" value={<span className="num">{formatPrice(q.bid, "XAUUSD")}</span>} />
        <Stat label="Ask" value={<span className="num">{formatPrice(q.ask, "XAUUSD")}</span>} />
        <Stat label="Spread" value={<span className="num">{formatPrice(q.spread, "XAUUSD")}</span>} hint={view.config.values.max_spread === undefined ? undefined : t("limit {n}", { n: formatPrice(view.config.values.max_spread, "XAUUSD") })} />
        <Stat label="Quote age" value={<span className={cx("num", stale && "text-amber-500")}>{q.age_seconds === null ? DASH : `${formatNumber(q.age_seconds, 1)} s`}</span>} hint={t("limit {n} s", { n: formatNumber(q.max_age_seconds, 1) })} />
      </div>
      <p className="mt-3 text-xs text-ink-3">{t(q.usable ? "The quote is usable for the engine." : "No usable quote: the engine makes no entry and prices no position.")}</p>
    </Card>
  );
}

function AccountCard({ view, cfg }: { view: ScalpingView; cfg: Record<string, number> }) {
  const r = view.risk;
  const a = view.account;
  const breaker = r.day_baseline === null ? DASH : r.breaker_at ? "tripped" : "not tripped";
  const t = useT();
  return (
    <Card title="Virtual account and risk" subtitle={`USD · ${t("virtual, separate from Intraday PAPER")}`}>
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Stat label="Balance" value={<Money value={a.balance} origin="paper" />} />
          <Stat label="Equity" value={<Money value={a.equity} origin="paper" />} />
          <Stat label="Initial balance" value={<span className="num">{usd(a.initial_balance)}</span>} />
          <Stat label="Margin used" value={<span className="num">{usd(a.margin_used)}</span>} />
        </div>
        <div>
          <Meter label="Open and reserved risk" used={r.open_risk} limit={r.aggregate_limit} format={usd} note={r.reserved_risk === null ? undefined : t("(reserved {n})", { n: usd(r.reserved_risk) })} />
          <Meter label="Loss today (UTC)" used={r.day_loss} limit={r.day_limit} format={usd} />
        </div>
        <KeyValue items={[
          [t("Baseline of the day ({day})", { day: r.day }), <span key="b" className="num">{usd(r.day_baseline)}</span>],
          ["Loss today", <span key="l" className="num">{usd(r.day_loss)}</span>],
          ["Remaining capacity today", <span key="c" className="num">{usd(r.day_remaining)}</span>],
          ["Daily breaker", breaker === DASH ? DASH : <Badge key="d" tone={r.breaker_at ? "bad" : "ok"}>{t(breaker)}</Badge>],
          ["Positions", t("{n} of {max}", { n: r.positions, max: r.max_positions })],
          ["Opened today (a counter, not a quota)", <span key="o" className="num" title={t("Closed today: {n}", { n: view.today.closed })}>{view.today.opened}</span>],
          ["Daily drawdown limit", pct(cfg.daily_drawdown_limit)],
          ["Gains without reliable evidence (not counted for risk)", <span key="u" className="num">{usd(view.account.unproven_gain)}</span>],
        ]} />
      </div>
    </Card>
  );
}

function CostsCard({ view, cfg }: { view: ScalpingView; cfg: Record<string, number> }) {
  const t = useT();
  return (
    <Card title="Modelled costs and entry limits" subtitle="Assumptions of the experiment, not broker statements.">
      <KeyValue items={[
        ["Modelled commission per lot", <span key="c" className="num">{`${usd(cfg.commission_per_lot)} USD`}</span>],
        ["Modelled slippage per side", <span key="s" className="num">{formatPrice(cfg.slippage_per_side, "XAUUSD")}</span>],
        ["Spread now", <span key="p" className="num">{formatPrice(view.quote.spread, "XAUUSD")}</span>],
        ["Maximum spread", <span key="m" className="num">{formatPrice(cfg.max_spread, "XAUUSD")}</span>],
        ["Entries per minute (limit)", cfg.max_entries_per_minute ?? DASH],
        ["Cooldown between entries", cfg.entry_cooldown_seconds === undefined ? DASH : formatDuration(cfg.entry_cooldown_seconds)],
        ["Maximum holding time", cfg.max_holding_seconds === undefined ? DASH : formatDuration(cfg.max_holding_seconds)],
        view.protocol.key === P4_KEY && (view.experiment === null || view.experiment.protocol_sha256 === view.protocol.sha256)
          ? ["Entry session", t("The broker's session in New York time (protocol 4): Sunday 18:00 to Friday 17:00, without the daily break, the first hour after a reopening, the last 30 minutes before a close and holiday sessions")]
          : ["Entry session (UTC hours)", cfg.session_start_hour === undefined ? DASH : t("{a}:00 to {b}:00", { a: cfg.session_start_hour, b: cfg.session_end_hour ?? "?" })],
      ]} />
    </Card>
  );
}

function RefusalsCard({ view }: { view: ScalpingView }) {
  const t = useT();
  const code = useCode();
  const counts = Object.entries(view.refusals_24h).sort((a, b) => b[1] - a[1]);
  return (
    <Card title="Refusals and decisions" subtitle="Why entries were not made.">
      <div className="space-y-3">
        {counts.length === 0 ? <p className="text-sm text-ink-3"><T>No refusal in the last 24 hours.</T></p> : (
          <ul className="divide-y divide-line text-sm" aria-label={t("Refusals in the last 24 hours")}>
            {counts.map(([key, n]) => <li key={key} className="flex justify-between gap-3 py-1.5"><span className="text-ink-2" title={key}>{code(key, REFUSAL)}</span><span className="num text-ink">{n}</span></li>)}
          </ul>
        )}
        <KeyValue items={[["Last duplicate rejection", view.last_duplicate_at ? <Timestamp key="d" iso={view.last_duplicate_at} /> : t("None recorded")]]} />
        <TechDetails summary={t("Latest decisions ({n})", { n: view.decisions.length })}>
          <DataTable rows={view.decisions.slice(0, 10)} rowKey={(d) => `${d.at}-${d.code ?? d.event}-${d.strategy ?? ""}-${d.side ?? ""}`} dense
            empty={<p className="text-sm text-ink-3"><T>No decision recorded yet.</T></p>}
            columns={[
              { key: "at", header: "Time", cell: (d) => <Timestamp iso={d.at} /> },
              { key: "event", header: "Decision", cell: (d) => <Badge tone={d.event === "accepted" ? "ok" : "neutral"}>{t(d.event === "accepted" ? "accepted" : "refused")}</Badge> },
              { key: "side", header: "Side", cell: (d) => <ActionBadge action={d.side} /> },
              { key: "strategy", header: "Strategy", hideBelow: "sm", cell: (d) => <span className="text-xs">{d.strategy ?? DASH}</span> },
              { key: "code", header: "Reason", wrap: true, cell: (d) => <span className="text-xs">{d.code ? code(d.code, REFUSAL) : DASH}</span> },
            ]} />
        </TechDetails>
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ positions and results
export function PositionsTable({ rows, maxHold, live = false, empty }: { rows: ScalpPosition[]; maxHold: number | null; live?: boolean; empty: ReactNode }) {
  const t = useT();
  const code = useCode();
  const notes = (p: ScalpPosition) => (p.notes.length ? p.notes.map((n) => code(n, NOTE)).join("; ") : DASH);
  return (
    <DataTable rows={rows} rowKey={(p) => p.id} dense empty={empty}
      columns={[
        { key: "side", header: "Side", cell: (p) => <span className="inline-flex items-center gap-2"><ActionBadge action={p.side} /><span className="num text-xs">{p.volume}</span></span> },
        { key: "status", header: "Status", cell: (p) => <Badge tone={p.status === "open" ? "info" : p.status === "reserved" ? "warn" : "neutral"}>{t(p.status === "open" ? "open" : p.status === "reserved" ? "reserved" : p.status)}</Badge> },
        { key: "entry", header: "Entry", align: "right", cell: (p) => <span className="num">{formatPrice(p.entry_price, "XAUUSD")}</span> },
        { key: "sl", header: "Stop", align: "right", hideBelow: "sm", cell: (p) => <span className="num">{formatPrice(p.stop_loss, "XAUUSD")}</span> },
        { key: "tp", header: "Target", align: "right", hideBelow: "sm", cell: (p) => <span className="num">{formatPrice(p.take_profit, "XAUUSD")}</span> },
        { key: "risk", header: "Risk at stop", align: "right", cell: (p) => <span className="num">{usd(p.risk_money)}</span> },
        { key: "net", header: live ? "Net now" : "Net", align: "right", cell: (p) => <span className={cx("num", p.net !== null && p.net > 0 && "text-emerald-400", p.net !== null && p.net < 0 && "text-rose-400")}>{formatSigned(p.net)}</span> },
        { key: "held", header: live ? "Held / maximum" : "Held", align: "right", hideBelow: "md",
          cell: (p) => <span className="num text-xs">{p.held_seconds === null ? DASH : live ? `${p.held_seconds}s / ${maxHold ?? "?"}s` : `${p.held_seconds}s`}</span> },
        ...(live ? [] : [
          { key: "reason", header: "Closed by", hideBelow: "sm" as const, cell: (p: ScalpPosition) => <span className="text-xs">{code(p.close_reason, REASON)}</span> },
          { key: "evidence", header: "Evidence", cell: (p: ScalpPosition) => <EvidenceBadge evidence={p.evidence} /> },
        ]),
        { key: "notes", header: "Notes", wrap: true, hideBelow: "lg", cell: (p) => <span className="text-xs text-ink-3">{notes(p)}</span> },
      ]} />
  );
}

function EvidenceBadge({ evidence }: { evidence: Evidence | null }) {
  const t = useT();
  if (!evidence) return <span className="text-ink-3">{DASH}</span>;
  return <Badge tone={evidence === "reliable" ? "ok" : evidence === "inconclusive" ? "warn" : "neutral"}>{t(evidence)}</Badge>;
}

function ClassBlock({ cls, label, hint, rows }: { cls: Evidence; label: string; hint: string; rows: ScalpingView["results"] }) {
  const t = useT();
  const code = useCode();
  const n = rows.reduce((sum, r) => sum + r.n, 0);
  const net = rows.length === 0 ? null : rows.reduce((sum, r) => sum + (r.net ?? 0), 0);
  const unknown = rows.some((r) => r.net === null);
  return (
    <section aria-label={t("{evidence} results", { evidence: t(label) })} data-evidence={cls} className="rounded-lg border border-line bg-surface-2/50 p-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink"><EvidenceBadge evidence={cls} /></h3>
        <span className="num text-sm text-ink">{t("{n} closed", { n })}</span>
      </div>
      <p className="mt-1 text-xs text-ink-3">{t(hint)}</p>
      <p className="mt-2 text-xs text-ink-2">{t("Booked net, modelled costs included:")} <span className="num">{n === 0 ? DASH : unknown ? DASH : formatSigned(net)}</span></p>
      {rows.length > 0 && (
        <ul className="mt-2 space-y-0.5 text-xs text-ink-3">
          {rows.map((r) => <li key={r.reason ?? "?"} className="flex justify-between gap-2"><span>{code(r.reason, REASON)}</span><span className="num">{r.n}</span></li>)}
        </ul>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ experiment
function ExperimentCard({ view }: { view: ScalpingView }) {
  const e = view.experiment;
  return (
    <Card title="Experiment and protocol" subtitle="The protocol and the configuration are fixed by their hashes for the whole experiment.">
      <KeyValue items={[
        ["Experiment", e ? <span key="e" className="font-mono text-xs">{e.id}</span> : "Not started"],
        ["Activated", e?.activated_at ? <Timestamp key="a" iso={e.activated_at} /> : DASH],
        ["Protocol", <span key="p"><span className="mr-2 text-xs text-ink-3">{view.protocol.key}</span><Hash sha={e?.protocol_sha256 ?? view.protocol.sha256} /></span>],
        ["Configuration", <Hash key="c" sha={e?.config_sha256 ?? view.config.sha256} />],
        ["Trading days", e ? e.trading_days : DASH],
      ]} />
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ configuration
type Kind = "percent" | "int" | "number";
interface FieldMeta { label: string; kind: Kind; unit?: string }
const FIELDS: Record<string, FieldMeta> = {
  risk_per_position: { label: "Risk per position", kind: "percent", unit: "% of equity" },
  max_positions: { label: "Maximum open positions", kind: "int" },
  max_aggregate_risk: { label: "Aggregate stop risk", kind: "percent", unit: "% of equity" },
  daily_drawdown_limit: { label: "Daily equity drawdown limit", kind: "percent", unit: "% of the day's baseline" },
  max_holding_seconds: { label: "Maximum holding time", kind: "int", unit: "seconds" },
  min_reward_risk: { label: "Minimum reward/risk after costs", kind: "number" },
  entry_cooldown_seconds: { label: "Cooldown between entries", kind: "int", unit: "seconds" },
  max_entries_per_minute: { label: "Entries per minute (limit)", kind: "int" },
  strategy_loss_cooldown_seconds: { label: "Cooldown after a loss of the strategy", kind: "int", unit: "seconds" },
  entry_spacing_atr: { label: "Spacing between entries", kind: "number", unit: "ATR" },
  max_quote_age_seconds: { label: "Maximum quote age", kind: "number", unit: "seconds" },
  max_spread: { label: "Maximum spread", kind: "number", unit: "price units" },
  intent_validity_seconds: { label: "Validity of an entry intent", kind: "int", unit: "seconds" },
  commission_per_lot: { label: "Modelled commission per lot", kind: "number", unit: "USD" },
  slippage_per_side: { label: "Modelled slippage per side", kind: "number", unit: "price units" },
  session_start_hour: { label: "Entry session starts", kind: "int", unit: "UTC hour" },
  session_end_hour: { label: "Entry session ends", kind: "int", unit: "UTC hour" },
};
const EPS = 1e-9;
const tidy = (n: number) => String(Number(n.toPrecision(10)));
const toText = (key: string, raw: number) => (FIELDS[key]?.kind === "percent" ? tidy(raw * 100) : tidy(raw));

/** The value the API would receive for this text, or the reason it is refused. Pure; never sends anything outside the bounds. */
export function checkField(key: string, text: string, bound: ScalpBound): { raw: number } | { problem: string; vars?: Record<string, string | number> } {
  const meta = FIELDS[key];
  const shown = Number(text);
  if (text.trim() === "" || !Number.isFinite(shown)) return { problem: "Enter a number." };
  if (meta?.kind === "int" && !Number.isInteger(shown)) return { problem: "A whole number is required." };
  const scale = meta?.kind === "percent" ? 100 : 1;
  const raw = meta?.kind === "percent" ? Number((shown / 100).toPrecision(12)) : shown;
  const exclusive = bound.min === 0; // every field with a minimum of 0 is "greater than 0"
  const low = bound.min === null ? -Infinity : bound.min;
  const outside = raw > bound.max + EPS || (exclusive ? raw <= EPS : raw < low - EPS);
  if (outside) {
    return { problem: exclusive ? "Allowed: more than {min} and at most {max}." : "Allowed: from {min} to {max}.", vars: { min: tidy(low * scale), max: tidy(bound.max * scale) } };
  }
  return { raw };
}

function ConfigForm({ view, locked }: { view: ScalpingView; locked: boolean }) {
  const t = useT();
  const bounds = view.config.bounds;
  const keys = Object.keys(bounds);
  const initial = Object.fromEntries(keys.map((k) => [k, view.config.values[k] ?? bounds[k]?.default ?? 0])) as Record<string, number>;
  const [text, setText] = useState<Record<string, string>>(() => Object.fromEntries(keys.map((k) => [k, toText(k, initial[k] ?? 0)])));
  const reauth = useReauth(useWindowOpen(view.reauth_expires_at), [["scalping"]]);
  const checks = Object.fromEntries(keys.map((k) => [k, checkField(k, text[k] ?? "", bounds[k] as ScalpBound)]));
  // untouched fields keep their stored value exactly; edited ones are converted from what the operator typed
  const values: Record<string, number> = {};
  for (const k of keys) {
    const c = checks[k];
    values[k] = text[k] === toText(k, initial[k] ?? 0) ? initial[k] ?? 0 : c && "raw" in c ? c.raw : NaN;
  }
  const problems = keys.filter((k) => !(checks[k] && "raw" in checks[k]!));
  const relation = values.session_end_hour !== undefined && values.session_start_hour !== undefined && values.session_end_hour <= values.session_start_hour
    ? "The session must end after it starts."
    : values.max_aggregate_risk !== undefined && values.risk_per_position !== undefined && values.max_aggregate_risk < values.risk_per_position
      ? "The aggregate risk cap cannot be below the risk of one position." : null;
  const changed = keys.some((k) => text[k] !== toText(k, initial[k] ?? 0));
  const ready = !locked && changed && problems.length === 0 && relation === null;
  const save = () => reauth.ask({
    title: "Save the configuration?", confirmLabel: "Save", fresh: false,
    detail: <p><T>The new configuration applies to the next activation. A running experiment never changes its configuration.</T></p>,
    run: (credentials) => api.scalpingConfig(credentials, values, view.config.version),
  });
  return (
    <Card title="Configuration" subtitle="Every value stays inside the hard limits of the approved profile. The server checks them again."
      actions={<Badge tone="neutral">{t("version {n}", { n: view.config.version })}</Badge>}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (ready) save(); }} aria-label={t("Configuration of Scalping Experimental PAPER")}>
        {locked && <Notice tone="warn" title="The configuration cannot be changed now"><T>Stop the engine and wait until no position is left: a running experiment keeps its configuration.</T></Notice>}
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {keys.map((k) => {
            const meta = FIELDS[k];
            const bound = bounds[k] as ScalpBound;
            const check = checks[k];
            const bad = check && "problem" in check ? check : null;
            const scale = meta?.kind === "percent" ? 100 : 1;
            return (
              <div key={k}>
                <label className="block text-xs text-ink-3" htmlFor={`scalp-${k}`}>{t(meta?.label ?? k)}{meta?.unit && <span className="ml-1">({t(meta.unit)})</span>}</label>
                <input id={`scalp-${k}`} type="number" inputMode="decimal" step="any" className={cx(FIELD, bad && "border-rose-500")} value={text[k] ?? ""} disabled={locked}
                  aria-invalid={bad ? true : undefined} aria-describedby={`scalp-${k}-hint`} onChange={(e) => setText({ ...text, [k]: e.target.value })} />
                <p id={`scalp-${k}-hint`} className={cx("mt-0.5 text-[11px]", bad ? "text-rose-500" : "text-ink-3")} role={bad ? "alert" : undefined}>
                  {bad ? t(bad.problem, bad.vars) : t("Limit {min} to {max}; approved {value}", { min: tidy((bound.min ?? 0) * scale), max: tidy(bound.max * scale), value: tidy(bound.default * scale) })}
                </p>
              </div>
            );
          })}
        </div>
        {relation && <p role="alert" className="text-xs text-rose-500">{t(relation)}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button disabled={!changed || locked} onClick={() => setText(Object.fromEntries(keys.map((k) => [k, toText(k, initial[k] ?? 0)])))}><T>Discard changes</T></Button>
          <Button type="submit" tone="primary" disabled={!ready}><T>Save configuration</T></Button>
        </div>
      </form>
      {reauth.dialog}
    </Card>
  );
}
