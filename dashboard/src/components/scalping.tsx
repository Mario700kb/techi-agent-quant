// Scalping Experimental PAPER (v03.26.0, AQ #34): the operator's panel for the virtual XAUUSD engine.
// It shows what the server's GET /scalping says and sends the four operator writes. It never computes a result of its own, never
// adds results of different evidence classes together and never turns an unknown value into zero. Nothing here can reach a broker,
// and nothing here touches the Intraday PAPER engine.
import { useQueryClient } from "@tanstack/react-query";
import { Icon } from "./icons";
import { StopScope } from "./StopScope";
import { FieldRow } from "./kitV31";
import { protocolNumber } from "../lib/scalpProtocols";
import { useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api/client";
import { type Evidence, type ScalpBound, type ScalpGate, type ScalpingView, type TickStreamView } from "../api/scalping";
import { DASH, formatDuration, formatNumber, formatPercent, formatPrice, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";
import { Meter, TechDetails } from "./kit";
import { errorText, FIELD, useReauth, useWindowOpen } from "./reauth";
import { Badge, Button, Card, cx, KeyValue, Modal, Money, Notice, Stat, Timestamp } from "./ui";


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
  instrument_not_tradable: "The terminal does not let XAUUSD be traded", market_status_unknown: "The terminal has not confirmed in the last 3 minutes that XAUUSD can be traded",
  early_close_unknown: "Holiday without published hours: no entry around a possible early close",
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
  level_lost: "Price is back at the signal's level", entry_chased: "Price has already run too far", price_moved: "Price moved before the entry",
  stop_too_tight: "Stop too tight", reward_risk_below_minimum: "Reward/risk below the minimum after costs", no_eligible_equity: "No eligible equity", daily_risk_exhausted: "The day's risk is used up",
  aggregate_risk_cap: "Aggregate risk cap reached", volume_below_minimum: "Volume below the minimum lot", sizing_check_failed: "Sizing check failed", duplicate_signal: "Duplicate signal",
  conflicting_signals: "Conflicting signals", tick_value_unavailable: "Tick value unavailable", equity_unavailable: "Equity unavailable", margin_insufficient: "Margin insufficient",
};
// protocol 4: a signal of a blocked minute is recorded with its first blocker
for (const [key, text] of Object.entries(BLOCKER)) REFUSAL[key] ??= text;
/** From version 4 on the engine follows the broker's session in New York time; the configured UTC hours are not used. Judged by the
 *  protocol that runs, else by the one an activation would start. */
export const followsSessions = (view: Pick<ScalpingView, "experiment" | "protocol">) =>
  (protocolNumber(view.experiment?.protocol_sha256 ?? view.protocol.sha256) ?? 0) >= 4;
export const REASON: Record<string, string> = {
  stop_loss: "Stop loss", take_profit: "Take profit", expired: "Time limit", daily_breaker: "Daily breaker", emergency_stop: "Emergency stop", kill_switch: "Kill switch", stopped: "Stopped",
  gap_unresolved: "Unresolved after a gap (may be better than reality)",
};
export const NOTE: Record<string, string> = {
  held_shorter_than_five_polls: "Held for less than five polls", fewer_than_five_ticks: "Fewer than five ticks or one second between entry and exit", polled_after_ticks: "The tick protocol lost its permission; protected with polled quotes", unobserved_gap: "A gap without observations", beyond_the_target_after_a_gap: "First price after the gap was beyond the target; whether the stop came first is unknown",
  quote_source_changed: "The quote source changed", quote_clock_changed: "The quote's clock changed", late_quote: "Priced by a late quote",
};
export const CLASSES: Array<[Evidence, string, string]> = [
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

/** MT-4: whether the terminal's ticks arrive completely and in time. A measurement, also while the engine uses polled quotes. */
export function TickStreamCard({ stream }: { stream: TickStreamView }) {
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

/** Activate, stop new entries, emergency stop: the engine's own controls, wherever they are shown. */
export function ScalpingStops({ view, named = false }: { view: ScalpingView; /** On a page with the stops of another engine: say whose they are. */ named?: boolean }) {
  const t = useT();
  const [dialog, setDialog] = useState<Dialog>(null);
  const running = view.status === "running";
  const open = view.gates.filter((g) => !g.ok);
  const offered = protocolNumber(view.protocol.sha256);
  const canActivate = view.server_allowed && open.length === 0 && !running && !view.closing_all && view.problem === null;
  const canEmergency = (running || view.active.some((p) => p.status === "open")) && !view.closing_all;
  return (
    <>
      <div data-keep="stop" className="flex flex-wrap items-center gap-2 max-sm:grid max-sm:w-full max-sm:grid-cols-2 [&>button:last-child]:max-sm:col-span-2">
        {named && <span className="text-sm font-medium text-ink max-sm:col-span-2">{t("Scalping")}</span>}
        {/* neutral on purpose: a filled coral button never stands next to the emergency stop */}
        <Button size="lg" disabled={!canActivate} onClick={() => setDialog("activate")}
          title={canActivate ? undefined : t("Activation needs every condition met and the engine not running.")}>{offered ? t("Activate protocol {p}…", { p: offered }) : t("Activate")}</Button>
        <Button size="lg" disabled={!running} onClick={() => setDialog("stop")} label={named ? t("Stop new entries: {engine}", { engine: "Scalping" }) : undefined}><Icon name="pause" size={16} /><T>Stop new entries</T></Button>
        <i className="mx-2 hidden h-10 w-px bg-line sm:block" aria-hidden />
        <Button size="lg" tone="danger" disabled={!canEmergency} onClick={() => setDialog("emergency")} label={named ? t("Emergency stop: {engine}", { engine: "Scalping" }) : undefined}><Icon name="stop" size={16} /><T>Emergency stop</T></Button>
      </div>
      {dialog === "activate" && <ActivateDialog view={view} onClose={() => setDialog(null)} />}
      {dialog === "stop" && <StopDialog view={view} emergency={false} onClose={() => setDialog(null)} />}
      {dialog === "emergency" && <StopDialog view={view} emergency onClose={() => setDialog(null)} />}
    </>
  );
}

export function Gates({ gates, eligible }: { gates: ScalpGate[]; eligible: boolean }) {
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

function StopDialog({ view, emergency, onClose }: { view: ScalpingView; emergency: boolean; onClose: () => void }) {
  const open = view.active.filter((p) => p.status === "open").length;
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
        <StopScope items={[
          ["Stops", "Scalping Experimental PAPER"], ["Keeps running", `${t("Intraday PAPER")}, ${t("Crypto PAPER")}`],
          ["Open positions", open === 0 ? "none open" : t(emergency ? "{n} closed at the next observed price" : "{n} kept with their stop, target and time limit", { n: open })],
          ["After the stop", t("Final for this activation: it cannot be resumed. A later activation starts the protocol the server offers ({p}) and needs all its gates.", { p: view.protocol.key })],
        ]} />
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

export function AccountCard({ view, cfg }: { view: ScalpingView; cfg: Record<string, number> }) {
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

export function CostsCard({ view, cfg }: { view: ScalpingView; cfg: Record<string, number> }) {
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
        followsSessions(view)
          ? ["Entry session", t("The broker's session in New York time: Sunday 18:00 to Friday 17:00, without the daily break, the first hour after a reopening, and the last 30 minutes before a close. A holiday is traded when the broker's market is really open")]
          : ["Entry session (UTC hours)", cfg.session_start_hour === undefined ? DASH : t("{a}:00 to {b}:00", { a: cfg.session_start_hour, b: cfg.session_end_hour ?? "?" })],
      ]} />
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ positions and results
function EvidenceBadge({ evidence }: { evidence: Evidence | null }) {
  const t = useT();
  if (!evidence) return <span className="text-ink-3">{DASH}</span>;
  return <Badge tone={evidence === "reliable" ? "ok" : evidence === "inconclusive" ? "warn" : "neutral"}>{t(evidence)}</Badge>;
}

export function ClassBlock({ cls, label, hint, rows }: { cls: Evidence; label: string; hint: string; rows: ScalpingView["results"] }) {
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
export function ExperimentCard({ view }: { view: ScalpingView }) {
  const t = useT();
  const e = view.experiment;
  return (
    <Card title="Experiment and protocol" subtitle="The protocol and the configuration are fixed by their hashes for the whole experiment.">
      <KeyValue items={[
        ["Experiment", e ? <span key="e" className="font-mono text-xs">{e.id}</span> : "Not started"],
        ["Activated", e?.activated_at ? <Timestamp key="a" iso={e.activated_at} /> : DASH],
        ...(view.market_policy ? [["Market status rule", <span key="mp"><span className="mr-2 text-xs text-ink-3">{view.market_policy.key} · {t("replaces the protocol's holiday clause")}</span><Hash sha={view.market_policy.sha256} /></span>] as [string, React.ReactNode]] : []),
        ["Protocol", <span key="p"><span className="mr-2 text-xs text-ink-3">{view.protocol.key}</span><Hash sha={e?.protocol_sha256 ?? view.protocol.sha256} /></span>],
        ["Configuration", <Hash key="c" sha={e?.config_sha256 ?? view.config.sha256} />],
        ["Trading days", e ? e.trading_days : DASH],
        ["Engine heartbeat", view.last_tick_at ? <Timestamp key="h" iso={view.last_tick_at} /> : DASH],
      ]} />
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ configuration
type Kind = "percent" | "int" | "number";
interface FieldMeta { label: string; kind: Kind; unit?: string; note?: { above: number; text: string } }
const FIELDS: Record<string, FieldMeta> = {
  risk_per_position: { label: "Risk per position", kind: "percent", unit: "% of equity", note: { above: 0.02, text: "Large positions need margin: from about 2 % some signals are refused for it, above about 5 % nearly all." } },
  max_positions: { label: "Maximum open positions", kind: "int" },
  max_aggregate_risk: { label: "Aggregate stop risk", kind: "percent", unit: "% of equity" },
  daily_drawdown_limit: { label: "Daily equity drawdown limit", kind: "percent", unit: "% of the day's baseline" },
  max_holding_seconds: { label: "Maximum holding time", kind: "int", unit: "seconds", note: { above: 3600, text: "Entries end this long before the daily close: a longer holding time leaves fewer hours for entries." } },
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
const MODELLED = ["commission_per_lot", "slippage_per_side"];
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

/** Settings › Scalping: the configuration of the NEXT activation (operator 2026-12-21: it may be prepared while an experiment
 *  runs). A running experiment keeps the configuration stored with it; saving here never changes it or its positions. */
export function ConfigForm({ view }: { view: ScalpingView }) {
  const t = useT();
  const running = view.config.active ?? null;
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
  const ready = changed && problems.length === 0 && relation === null;
  const save = () => reauth.ask({
    title: running ? "Save the configuration of the next activation?" : "Save the configuration?", confirmLabel: "Save", fresh: false,
    detail: <p><T>The new configuration applies to the next activation. A running experiment never changes its configuration.</T></p>,
    run: (credentials) => api.scalpingConfig(credentials, values, view.config.version),
  });
  return (
    <Card title={running ? "Configuration of the next activation" : "Scalping configuration"} subtitle="your own values for the virtual account · saving asks for your password and code"
      actions={<Badge tone="neutral">{t("version {n}", { n: view.config.version })}</Badge>}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (ready) save(); }} aria-label={t("Configuration of Scalping Experimental PAPER")}>
        {running && (
          <Notice tone="info" title={t("Experiment {id} runs with its own configuration", { id: running.experiment })}>
            {t("What you save here is the configuration of the next activation. The running experiment, its positions and its limits keep sha256 {sha}; the activation conditions shown elsewhere are measured for the next activation.", { sha: running.sha256.slice(0, 12) })}
          </Notice>
        )}
        {([["Limits", keys.filter((k) => !MODELLED.includes(k))], ["Modelled costs (assumptions every reliable result depends on)", keys.filter((k) => MODELLED.includes(k))]] as const).map(([group, list]) => (
          <div key={group}>
            <h3 className="text-xs font-normal text-ink-3">{t(group)}</h3>
            {list.map((k) => {
              const meta = FIELDS[k];
              const bound = bounds[k] as ScalpBound;
              const check = checks[k];
              const bad = check && "problem" in check ? check : null;
              const scale = meta?.kind === "percent" ? 100 : 1;
              const now = running?.values[k];
              const differs = running !== null && now !== undefined && now !== values[k];
              return (
                <FieldRow key={k} htmlFor={`scalp-${k}`} label={<>{t(meta?.label ?? k)}{meta?.unit && <span className="ml-1">({t(meta.unit)})</span>}</>}>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                    <input id={`scalp-${k}`} type="number" inputMode="decimal" step="any" className={cx("num h-9 w-full max-w-[200px] rounded-lg border bg-canvas px-3 text-[13px] text-ink focus:border-action focus:outline-none disabled:opacity-60", bad ? "border-rose-500" : "border-field")} value={text[k] ?? ""}
                      aria-invalid={bad ? true : undefined} aria-describedby={`scalp-${k}-hint`} onChange={(e) => setText({ ...text, [k]: e.target.value })} />
                    <span id={`scalp-${k}-hint`} className={cx("text-xs", bad ? "text-rose-500" : "text-ink-3")} role={bad ? "alert" : undefined}>
                      {bad ? t(bad.problem, bad.vars) : t("Limit {min} to {max}; approved {value}", { min: tidy((bound.min ?? 0) * scale), max: tidy(bound.max * scale), value: tidy(bound.default * scale) })}
                    </span>
                    {meta?.note && (values[k] ?? 0) > meta.note.above && <span className="text-xs text-amber-500">{t(meta.note.text)}</span>}
                    {differs && <span className="text-xs text-amber-500">{t("running experiment: {value}", { value: tidy(Number(now) * scale) })}</span>}
                  </div>
                </FieldRow>
              );
            })}
          </div>
        ))}
        {relation && <p role="alert" className="text-xs text-rose-500">{t(relation)}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button disabled={!changed} onClick={() => setText(Object.fromEntries(keys.map((k) => [k, toText(k, initial[k] ?? 0)])))}><T>Discard changes</T></Button>
          <Button type="submit" tone="primary" disabled={!ready}><T>Save configuration</T></Button>
        </div>
      </form>
      <ConfigHistory history={view.config.history ?? []} />
      {reauth.dialog}
    </Card>
  );
}

function ConfigHistory({ history }: { history: NonNullable<ScalpingView["config"]["history"]> }) {
  const t = useT();
  if (history.length === 0) return null;
  const shown = (field: string, v: unknown) =>
    typeof v === "number" ? tidy(FIELDS[field]?.kind === "percent" ? v * 100 : v) : v === null || v === undefined ? DASH : String(v);
  return (
    <TechDetails summary={t("History of the configuration ({n} versions)", { n: history.length })}>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[36rem] text-xs" aria-label={t("History of the configuration")}>
          <thead className="text-ink-3"><tr>
            <th className="py-1 text-left font-medium"><T>Version</T></th><th className="text-left font-medium"><T>Saved</T></th>
            <th className="text-left font-medium"><T>Changes</T></th><th className="text-left font-medium"><T>Experiments</T></th><th className="text-left font-medium"><T>Fingerprint (sha256)</T></th>
          </tr></thead>
          <tbody>
            {history.map((h) => (
              <tr key={h.version} className="border-t border-line align-top">
                <td className="num py-1">{h.version}{h.status === "active" && <Badge tone="info" className="ml-1">{t("next activation")}</Badge>}</td>
                <td>{h.created_at ? <Timestamp iso={h.created_at} /> : DASH}</td>
                <td>{h.changes.length === 0 ? t("approved defaults") : h.changes.map((c) => <div key={c.field} className="num">{FIELDS[c.field]?.label ? t(FIELDS[c.field]!.label) : c.field}: {shown(c.field, c.old)} → {shown(c.field, c.new)}</div>)}</td>
                <td className="num">{h.experiments.length ? h.experiments.join(", ") : DASH}</td>
                <td className="num text-ink-3">{h.sha256.slice(0, 12)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </TechDetails>
  );
}
