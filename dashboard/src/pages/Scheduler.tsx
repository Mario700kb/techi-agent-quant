// AI Scheduler (v03.5.0): the scheduler mode and its controls, quotas, the deterministic scanner's
// events, the AI market context (ACTIONABLE / WATCH / HOLD with expiry) and the HOLD analytics.
//
// Nothing here can trade or turn the schedule on. The one write (PUT /scheduler/settings) changes the
// mode and its controls and needs the admin confirmation (password + code, or the 5-minute window).
// FIXED_INTERVAL is the default and keeps today's behaviour; new modes start in dry run.

import { CalendarClock } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { aiConfig, schedulerApi } from "../api/client";
import { useControlState, useHoldAnalytics, useScheduler } from "../api/hooks";
import type { ContextState, ControlState, HoldAnalytics, RiskStatus, SchedulerChanges, SchedulerEvent, SchedulerMode, SchedulerSettings, SchedulerView } from "../api/types";
import { ControlStateRibbon, MODE_LABEL, SchedulerBanner } from "../components/ControlState";
import { SchedulerCards } from "../components/aiViews";
import { TechDetails } from "../components/kit";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, KeyValue, Loading, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";

const MODE_HINT: Record<SchedulerMode, string> = {
  FIXED_INTERVAL: "One analysis every interval (today's behaviour).",
  EVENT_DRIVEN: "An analysis only on a selected scanner event.",
  ADAPTIVE_HYBRID: "A periodic context analysis plus event-driven analyses.",
};
const STATE_TONE: Record<ContextState, Tone> = { ACTIONABLE: "ok", WATCH: "warn", HOLD: "neutral" };
const RISK_LABEL: Record<RiskStatus, string> = {
  risk_not_evaluated: "Risk not evaluated",
  risk_passed: "Risk passed",
  risk_rejected: "Risk rejected",
};
const RISK_TONE: Record<RiskStatus, Tone> = { risk_not_evaluated: "neutral", risk_passed: "ok", risk_rejected: "bad" };
export const EVENT_LABEL: Record<string, string> = {
  strategy_setup: "Strategy setup",
  context_expired: "AI context expired",
  breakout: "Breakout",
  trend_change: "Trend change (EMA20/50)",
  volatility_expansion: "Volatility expansion",
  momentum_change: "Momentum zone change (RSI)",
  spread_normalized: "Spread normalized",
  session_transition: "Session transition",
  candle_closed: "Candle closed",
  spread_widened: "Spread widened",
};
export const DECISION_LABEL: Record<string, string> = {
  no_trigger: "No trigger",
  start: "Started",
  busy: "Skipped: analysis running",
  max_runs_per_day: "Skipped: daily maximum",
  duplicate: "Skipped: duplicate",
  cooldown: "Skipped: cooldown",
  max_cycles_per_hour: "Skipped: hourly maximum",
  account_limit: "Skipped: account limit",
  dry_run: "Dry run: no AI call",
  "start:started": "Started",
  "start:market_closed": "Market closed",
  "start:skipped": "Start refused",
  "start:refused": "Start refused",
};
export const HOLD_REASON_LABEL: Record<string, string> = {
  analysis_failed: "Analysis produced no decision",
  data_not_live: "Data not live DEMO",
  data_not_fresh: "Quote not fresh",
  bars_not_current: "Bars not current",
  candle_incomplete: "Candle not closed",
  provenance_unverified: "Broker account unknown",
  fusion_unanimous_hold: "Every agent said HOLD",
  fusion_single_vote: "Only one directional vote",
  fusion_below_threshold: "Score inside the thresholds",
  fusion_conflicting_votes: "Conflicting BUY and SELL votes",
  fusion_regime_disagreement: "Regime agreement not reached",
  fusion_quorum_not_met: "Quorum not met",
  risk_rejected: "Risk layer rejected",
  no_decision: "No Fusion decision",
  directional_buy: "Directional: BUY",
  directional_sell: "Directional: SELL",
};
export const THEME_LABEL: Record<string, string> = {
  no_edge: "No edge / range / waiting for confirmation",
  poor_risk_reward: "Poor reward/risk or stop too far",
  price_at_level: "Price at a support/resistance level",
  counter_trend: "Counter-trend or pullback",
  volatility_news: "Volatility / news",
  forming_candle: "Candle not closed yet",
  existing_position: "A PAPER position is already open",
  overextended: "Overextended (RSI)",
  session_liquidity: "Session / liquidity",
  spread: "Spread",
  momentum_fading: "Momentum fading",
  other: "Other",
};
const ACTION_LABEL: Record<string, string> = {
  schedule_off: "The schedule is off (Settings → AI analysis schedule)",
  halted: "Intraday analysis stopped",
  worker_off: "Scheduler worker off",
  paid_off: "Paid AI analysis off",
  fixed_next_run: "Next fixed-interval run",
  dry_run_only: "Dry run: decisions are logged, no AI call",
  cooldown_until: "Cooldown until",
  periodic_due: "Next periodic context analysis due",
  waiting_for_events: "Waiting for trigger events",
  retry_pending: "Retry pending",
};

export function SchedulerPage() {
  const query = useScheduler();
  const control = useControlState();
  const windowOpen = useWindowOpen(query.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, [["scheduler"], ["control-state"], ["analysis-schedule"]]);
  return (
    <>
      <PageHeader title="Scheduler" description="When the AI analysis runs, what the market scanner sees, and the AI market context. Nothing on this page can trade." />
      <div className="space-y-4">
        <SchedulerCards />
        {control.isError && <Notice tone="warn" title="Control state unavailable" />}
        {!control.isError && control.data && <SchedulerBanner state={control.data.scheduler} />}
        <QueryView query={query}>{(data) => (
          <TechDetails summary="Switch, mode, quotas, market context and scanner events"><div className="space-y-4"><ControlStateRibbon /><Body data={data} state={control.isError ? undefined : control.data?.scheduler} ask={reauth.ask} /></div></TechDetails>
        )}</QueryView>
      </div>
      {reauth.dialog}
    </>
  );
}

function Body({ data, state, ask }: { data: SchedulerView; state?: ControlState["scheduler"]; ask: Ask }) {
  return (
    <div className="space-y-4">
      <StatusBar data={data} state={state} ask={ask} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <ModeCard data={data} ask={ask} />
        <div className="space-y-4">
          <NextActionsCard data={data} />
          <QuotaCard data={data} />
        </div>
      </div>
      <ContextCard data={data} />
      <div className="grid gap-4 2xl:grid-cols-2">
        <EventsCard data={data} />
        <HoldAnalyticsCard />
      </div>
    </div>
  );
}

/** UI-1 (A7-01): mirrors the AI Providers master switch through the same audited, reauth-gated route. */
function MasterSwitch({ on, ask }: { on: boolean; ask: Ask }) {
  const t = useT();
  const flip = () => ask(on ? {
    title: t("Turn scheduled analysis OFF"),
    detail: <T>Stops scheduled paid AI analysis. Manual runs are unaffected.</T>,
    confirmLabel: t("Turn OFF"),
    run: (reauth) => aiConfig.setSchedule(reauth, { enabled: false }),
  } : {
    title: t("Turn scheduled analysis ON"),
    detail: <T>Starts scheduled real (paid) AI analysis under the current mode, limits and dry-run setting. Turning it on is your cost confirmation.</T>,
    confirmLabel: t("Turn ON"),
    danger: true,
    run: (reauth) => aiConfig.setSchedule(reauth, { enabled: true }),
  });
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <Badge tone={on ? "ok" : "neutral"}>{t(on ? "ON" : "OFF")}</Badge>
      <Button onClick={flip}>{t(on ? "Turn OFF" : "Turn ON")}</Button>
    </span>
  );
}

function StateBadge({ state }: { state: ContextState }) {
  return <Badge tone={STATE_TONE[state]}>{state}</Badge>;
}

function StatusBar({ data, state, ask }: { data: SchedulerView; state?: ControlState["scheduler"]; ask: Ask }) {
  const t = useT();
  const latest = data.contexts.latest[0];
  const items: Array<{ label: string; value: ReactNode }> = [
    // Mode falls back to the scheduler's own settings when /control-state is unavailable.
    { label: "Mode", value: <span className="inline-flex flex-wrap items-center gap-1.5"><span className="font-semibold text-ink">{t(MODE_LABEL[state?.mode ?? data.settings.mode])}</span>{(state?.dry_run ?? (data.settings.mode !== "FIXED_INTERVAL" && data.settings.dry_run)) && <Badge tone="warn">{t("DRY RUN")}</Badge>}</span> },
    { label: "Master switch", value: state ? <MasterSwitch on={state.master_switch} ask={ask} /> : DASH },
    { label: "Scheduled runs today (UTC)", value: <span className="num font-semibold text-ink">{data.quota.runs_today} / {data.quota.max_runs_per_day}</span> },
    { label: "AI context", value: latest ? (
      <span className="inline-flex flex-wrap items-center gap-1.5">
        <StateBadge state={latest.state} />
        <span className="text-xs text-ink-3">{latest.symbol}</span>
        {latest.expired ? <Badge tone="neutral">{t("EXPIRED")}</Badge> : <span className="text-xs text-ink-3">{t("until")} <Timestamp iso={latest.expires_at} relative={false} /></span>}
      </span>
    ) : <span className="text-sm text-ink-3"><T>No context yet</T></span> },
  ];
  return (
    <section aria-label={t("Scheduler status")} className="grid grid-cols-2 divide-line overflow-hidden rounded-lg border border-line bg-surface lg:grid-cols-4 lg:divide-x">
      {items.map((item) => (
        <div key={item.label} className="min-w-0 px-3 py-2">
          <div className="text-[11px] text-ink-3">{t(item.label)}</div>
          <div className="mt-0.5 text-sm">{item.value}</div>
        </div>
      ))}
    </section>
  );
}

// --------------------------------------------------------------------------- mode and controls
const NUMBER_FIELDS: Array<{ key: keyof SchedulerSettings; label: string; min: number; max: number; step?: number }> = [
  { key: "cooldown_minutes", label: "Cooldown between AI analyses (min)", min: 10, max: 240 },
  { key: "max_cycles_per_hour", label: "Maximum AI analyses per hour", min: 1, max: 3 },
  { key: "retry_budget", label: "Retry budget (no provider retries)", min: 0, max: 3 },
  { key: "dedup_minutes", label: "Deduplication window (min)", min: 5, max: 1440 },
  { key: "periodic_context_minutes", label: "Periodic context every (min)", min: 30, max: 240 },
  { key: "context_ttl_minutes", label: "AI context lifetime (min)", min: 5, max: 240 },
];

function ModeCard({ data, ask }: { data: SchedulerView; ask: Ask }) {
  const t = useT();
  const [draft, setDraft] = useState<SchedulerSettings>(data.settings);
  const applied = JSON.stringify(data.settings);
  useEffect(() => setDraft(JSON.parse(applied) as SchedulerSettings), [applied]);
  const dirty = JSON.stringify(draft) !== applied;
  const set = <K extends keyof SchedulerSettings>(key: K, value: SchedulerSettings[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const toggle = (key: "trigger_events" | "context_timeframes", value: string) =>
    setDraft((d) => ({ ...d, [key]: d[key].includes(value) ? d[key].filter((v) => v !== value) : [...d[key], value] }));
  const changes = (): SchedulerChanges => {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(draft) as Array<keyof SchedulerSettings>) {
      if (JSON.stringify(draft[key]) !== JSON.stringify(data.settings[key])) out[key] = draft[key];
    }
    return out as SchedulerChanges;
  };
  const save = () => ask({
    title: t("Change the scheduler settings"),
    detail: <T>The change is audited. It never turns the schedule on and never calls an AI provider by itself.</T>,
    confirmLabel: t("Save settings"),
    run: (reauth) => schedulerApi.update(reauth, changes()),
  });
  const apply = (name: string) => ask({
    title: t("Apply the stored profile"),
    detail: <T>The profile's values replace the current ones and start in dry run.</T>,
    confirmLabel: t("Apply profile"),
    run: (reauth) => schedulerApi.update(reauth, { apply_profile: name }),
  });
  const fixed = draft.mode === "FIXED_INTERVAL";
  return (
    <Card title="Mode and controls" subtitle={data.updated_at ? t("Last changed by {who}", { who: data.updated_by ?? DASH }) : t("Defaults (never changed)")}
      actions={dirty ? <Badge tone="warn">{t("UNSAVED CHANGES")}</Badge> : <Badge tone="neutral">{t("APPLIED")}</Badge>}>
      <div className="space-y-4">
        <fieldset>
          <legend className="text-xs font-medium text-ink-3"><T>Scheduler mode</T></legend>
          <div className="mt-1 grid gap-2 md:grid-cols-3">
            {data.modes.map((mode) => (
              <label key={mode} className={`flex cursor-pointer gap-2 rounded-md border px-2.5 py-2 text-sm ${draft.mode === mode ? "border-accent bg-surface-2" : "border-line"}`}>
                <input type="radio" name="scheduler-mode" value={mode} checked={draft.mode === mode} onChange={() => set("mode", mode)} className="mt-0.5" />
                <span>
                  <span className="font-medium text-ink">{t(MODE_LABEL[mode])}</span>
                  {mode === "FIXED_INTERVAL" && <span className="ml-1 text-xs text-ink-3">({t("default")})</span>}
                  <span className="block text-xs text-ink-3">{t(MODE_HINT[mode])}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        {fixed && <Notice tone="info" title="Fixed interval: today's behaviour"><T>The controls below apply only to the event-driven and adaptive modes. The interval and the daily maximum are set in the AI analysis schedule.</T></Notice>}
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <label className="inline-flex items-center gap-2"><input type="checkbox" checked={!fixed && draft.dry_run} disabled={fixed} onChange={(e) => set("dry_run", e.target.checked)} /> <T>Dry run (log decisions, no AI call)</T></label>
          <label className="inline-flex items-center gap-2"><input type="checkbox" checked={draft.context_enabled} onChange={(e) => set("context_enabled", e.target.checked)} /> <T>Build AI market contexts</T></label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {NUMBER_FIELDS.map((f) => (
            <label key={f.key} className="text-xs text-ink-3">
              {t(f.label)}
              <input type="number" className={`${FIELD} num`} min={f.min} max={f.max} step={f.step ?? 1} value={draft[f.key] as number}
                onChange={(e) => set(f.key, Number(e.target.value) as never)} />
            </label>
          ))}
          <label className="text-xs text-ink-3">
            {t("Entry evaluation timeframe")}
            <select className={FIELD} value={draft.entry_timeframe} onChange={(e) => set("entry_timeframe", e.target.value)}>
              {data.scan_timeframes.map((tf) => <option key={tf} value={tf}>{tf}</option>)}
            </select>
          </label>
        </div>
        <div className="grid gap-3 md:grid-cols-[auto_minmax(0,1fr)]">
          <fieldset className="text-xs text-ink-3">
            <legend><T>Context timeframes</T></legend>
            <div className="mt-1 flex gap-3 text-sm text-ink-2">
              {data.scan_timeframes.map((tf) => (
                <label key={tf} className="inline-flex items-center gap-1.5"><input type="checkbox" checked={draft.context_timeframes.includes(tf)} onChange={() => toggle("context_timeframes", tf)} />{tf}</label>
              ))}
            </div>
          </fieldset>
          <fieldset className="text-xs text-ink-3">
            <legend><T>Events that may start an AI analysis</T></legend>
            <div className="mt-1 grid gap-x-4 gap-y-1 text-sm text-ink-2 sm:grid-cols-2 lg:grid-cols-3">
              {data.trigger_kinds.map((kind) => (
                <label key={kind} className="inline-flex items-center gap-1.5"><input type="checkbox" checked={draft.trigger_events.includes(kind)} onChange={() => toggle("trigger_events", kind)} />{t(EVENT_LABEL[kind] ?? kind)}</label>
              ))}
            </div>
          </fieldset>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
          {dirty && <Button onClick={() => setDraft(JSON.parse(applied) as SchedulerSettings)}><T>Discard changes</T></Button>}
          <Button tone="primary" disabled={!dirty} onClick={save}><T>Save settings</T></Button>
        </div>
        <section aria-label={t("Stored profiles")}>
          <h3 className="mb-1 text-xs font-medium text-ink-3"><T>Stored profiles</T></h3>
          <DataTable dense rows={data.profiles} rowKey={(p) => p.name} columns={[
            { key: "name", header: "Profile", cell: (p) => <span className="font-mono text-xs">{p.name}</span> },
            { key: "label", header: "Description", wrap: true, cell: (p) => p.label },
            { key: "active", header: "State", cell: (p) => <Badge tone={p.active ? "warn" : "neutral"}>{p.active ? t("ACTIVE") : t("NOT ACTIVE")}</Badge> },
            { key: "do", header: "", align: "right", cell: (p) => <Button disabled={p.active} onClick={() => apply(p.name)}><T>Apply profile</T></Button> },
          ]} />
        </section>
      </div>
    </Card>
  );
}

function NextActionsCard({ data }: { data: SchedulerView }) {
  const t = useT();
  const st = useServerText();
  const d = data.state.last_decision;
  return (
    <Card title="Next actions" padded={false}>
      <ul className="divide-y divide-line text-sm">
        {data.next_actions.map((a) => (
          <li key={a.code} className="flex items-center justify-between gap-3 px-3 py-2">
            <span className="text-ink-2">
              {t(a.code === "periodic_due" && data.settings.dry_run
                ? "Next periodic dry-run decision due"
                : ACTION_LABEL[a.code] ?? a.code)}
            </span>
            <span className="text-xs text-ink-3">{a.at ? <Timestamp iso={a.at} relative={false} /> : null}</span>
          </li>
        ))}
      </ul>
      <div className="border-t border-line px-3 py-2">
        <KeyValue items={[
          ["Last decision", d ? <span key="d" title={d.detail}>{t(DECISION_LABEL[d.code] ?? d.code)}{d.trigger?.kind ? ` · ${t(EVENT_LABEL[d.trigger.kind] ?? (d.trigger.kind === "periodic" ? "Periodic context" : d.trigger.kind))}` : ""}</span> : DASH],
          ["Decided", <Timestamp key="t" iso={d?.at} />],
          ["Fixed-interval last result", data.fixed_state.last_result ? st(data.fixed_state.last_result) : DASH],
        ]} />
      </div>
    </Card>
  );
}

function QuotaCard({ data }: { data: SchedulerView }) {
  const t = useT();
  const q = data.quota;
  return (
    <Card title="Quotas" subtitle="Daily counters reset at 00:00 UTC" padded={false}>
      <div className="px-3 py-2">
        <KeyValue items={[
          ["Scheduled runs today (UTC)", <span key="r" className="num">{q.runs_today} / {q.max_runs_per_day}</span>],
          ["Scheduled runs still planned today (UTC)", <span key="p" className="num">{q.planned_runs}</span>],
          ["AI analyses in the last hour", <span key="h" className="num">{q.starts_last_hour} / {q.max_cycles_per_hour}</span>],
          ["Cooldown", q.cooldown_until ? <Timestamp key="c" iso={q.cooldown_until} relative={false} /> : t("{n} min, not active", { n: q.cooldown_minutes })],
          ["Retry budget", <span key="b" className="num">{q.retry_budget}</span>],
        ]} />
      </div>
      <DataTable dense rows={q.accounts} rowKey={(a) => a.agent}
        empty={<EmptyState compact title="No AI account is enabled" />}
        columns={[
          { key: "agent", header: "Agent", cell: (a) => <span className={a.selected ? "font-medium text-ink" : "text-ink-3"}>{a.agent}</span> },
          { key: "used", header: "Used / limit", align: "right", cell: (a) => <span className="num">{a.used} / {a.limit}</span> },
          { key: "reserved", header: "Kept for the schedule", align: "right", cell: (a) => <span className="num">{a.reserved_for_schedule}</span> },
          { key: "manual", header: "Left for manual runs", align: "right", cell: (a) => <span className="num">{a.left_for_manual}</span> },
        ]} />
      <p className="border-t border-line px-3 py-2 text-xs leading-relaxed text-ink-3">
        <T>The daily call limit is per AI account and counts every real call (scheduled, manual, errors and timeouts); Strategy Factory calls are not counted. Scheduled runs keep the plain limit; other runs only use what is left after the calls kept for the schedule.</T>
      </p>
    </Card>
  );
}

// --------------------------------------------------------------------------- AI context
function ContextCard({ data }: { data: SchedulerView }) {
  const t = useT();
  const rows = data.contexts.recent;
  return (
    <Card title="AI market context" subtitle="techi-ai-context/1. WATCH and HOLD never authorize a trade." padded={false}
      actions={<Badge tone={data.contexts.sender_configured ? "info" : "neutral"}>{data.contexts.sender_configured ? t("EA TRANSPORT CONFIGURED") : t("NO EA TRANSPORT")}</Badge>}>
      {!data.settings.context_enabled && rows.length === 0 ? (
        <EmptyState compact title="AI contexts are not built" icon={<CalendarClock className="size-4" aria-hidden />}>
          <T>Turn on "Build AI market contexts" to build one context per scheduled analysis.</T>
        </EmptyState>
      ) : (
        <DataTable dense rows={rows} rowKey={(c) => c.context_id} empty={<EmptyState compact title="No context yet" />} columns={[
          { key: "time", header: "Analysed", cell: (c) => <Timestamp iso={c.analysed_at} relative={false} /> },
          { key: "symbol", header: "Symbol", cell: (c) => c.symbol },
          { key: "state", header: "State", cell: (c) => <StateBadge state={c.state} /> },
          { key: "dir", header: "Preferred / allowed", cell: (c) => <span className="font-mono text-xs">{c.body.preferred_direction.toUpperCase()} / {c.body.allowed_directions.map((d) => d.toUpperCase()).join(", ") || DASH}</span> },
          { key: "conf", header: "Confidence", align: "right", cell: (c) => <span className="num">{c.body.confidence.toFixed(2)}</span> },
          { key: "risk", header: "Risk", cell: (c) => c.details ? <Badge tone={RISK_TONE[c.details.risk_status]}>{t(RISK_LABEL[c.details.risk_status])}</Badge> : DASH },
          { key: "expires", header: "Expires", cell: (c) => c.expired ? <Badge tone="neutral">{t("EXPIRED")}</Badge> : <Timestamp iso={c.expires_at} relative={false} /> },
          { key: "reasons", header: "HOLD reasons", wrap: true, cell: (c) => (c.details?.hold_reasons ?? []).map((r) => t(HOLD_REASON_LABEL[r] ?? r)).join(" · ") || DASH },
          { key: "sent", header: "EA", cell: (c) => c.delivery ? <Badge tone={c.delivery.sent ? "ok" : "warn"}>{c.delivery.sent ? t("SENT") : t("NOT SENT")}</Badge> : <span className="text-xs text-ink-3">{t("not sent")}</span> },
        ]} />
      )}
    </Card>
  );
}

// --------------------------------------------------------------------------- scanner events
function EventsCard({ data }: { data: SchedulerView }) {
  const t = useT();
  const [kind, setKind] = useState("");
  const [hideCandles, setHideCandles] = useState(true);
  const rows = useMemo(() => data.events.filter((e) => (!kind || e.kind === kind) && (!hideCandles || kind === "candle_closed" || e.kind !== "candle_closed")), [data.events, kind, hideCandles]);
  return (
    <Card title="Scanner events" subtitle="Deterministic, from closed candles and quotes. No AI call." padded={false}
      actions={
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <label className="inline-flex items-center gap-1.5 text-ink-3"><input type="checkbox" checked={hideCandles} onChange={(e) => setHideCandles(e.target.checked)} /><T>Hide closed candles</T></label>
          <select aria-label={t("Event kind")} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">{t("All events")}</option>
            {data.event_kinds.map((k) => <option key={k} value={k}>{t(EVENT_LABEL[k] ?? k)}</option>)}
          </select>
        </div>
      }>
      {data.settings.mode === "FIXED_INTERVAL" && data.events.length === 0 ? (
        <EmptyState compact title="The scanner runs only in the event-driven and adaptive modes" />
      ) : (
        <div className="max-h-[28rem] overflow-y-auto">
          <DataTable<SchedulerEvent> dense rows={rows} rowKey={(e) => String(e.id)} empty={<EmptyState compact title="No scanner event recorded yet" />} columns={[
            { key: "at", header: "Time", cell: (e) => <Timestamp iso={e.at} relative={false} /> },
            { key: "symbol", header: "Symbol", cell: (e) => `${e.symbol}${e.timeframe ? ` ${e.timeframe}` : ""}` },
            { key: "kind", header: "Event", cell: (e) => t(EVENT_LABEL[e.kind] ?? e.kind) },
            { key: "dir", header: "Direction", cell: (e) => e.direction ? <span className="font-mono text-xs">{e.direction.toUpperCase()}</span> : DASH },
            { key: "decision", header: "Decision", cell: (e) => e.decision ? <Badge tone={e.decision === "start" ? "ok" : e.decision === "dry_run" ? "info" : "neutral"}>{t(DECISION_LABEL[e.decision] ?? e.decision)}</Badge> : <span className="text-ink-3">{DASH}</span> },
          ]} />
        </div>
      )}
    </Card>
  );
}

// --------------------------------------------------------------------------- HOLD analytics
function pct(n: number, total: number): string {
  return total > 0 ? `${((100 * n) / total).toFixed(1)}%` : DASH;
}

function HoldAnalyticsCard() {
  const t = useT();
  const [days, setDays] = useState(7);
  const query = useHoldAnalytics(days);
  return (
    <Card title="HOLD analytics" subtitle="Real research runs only (simulated runs are never counted)" padded={false}
      actions={
        <select aria-label={t("Window")} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[7, 14, 30].map((d) => <option key={d} value={d}>{t("Last {n} days", { n: d })}</option>)}
        </select>
      }>
      {query.isError && !query.data ? <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        : !query.data ? <Loading />
        : <HoldBody data={query.data} />}
    </Card>
  );
}

function HoldBody({ data }: { data: HoldAnalytics }) {
  const t = useT();
  const st = useServerText();
  if (data.fused.total === 0) return <EmptyState compact title="No real analysis in this window" />;
  const reasons = Object.entries(data.fused.by_reason).map(([code, n]) => ({ code, n }));
  const themes = Object.entries(data.hold_themes.themes).map(([code, n]) => ({ code, n }));
  return (
    <div className="divide-y divide-line">
      <div className="grid grid-cols-2 gap-3 px-3 py-2 text-sm sm:grid-cols-4">
        <div><div className="text-[11px] text-ink-3">{t("Fusion decisions")}</div><div className="num font-semibold text-ink">{data.fused.decided}</div></div>
        <div><div className="text-[11px] text-ink-3">{t("HOLD")}</div><div className="num font-semibold text-ink">{data.fused.hold} ({data.fused.hold_pct ?? DASH}%)</div></div>
        <div><div className="text-[11px] text-ink-3">{t("Risk passed / rejected / not evaluated")}</div><div className="num font-semibold text-ink">{data.risk.risk_passed} / {data.risk.risk_rejected} / {data.risk.risk_not_evaluated}</div></div>
        <div><div className="text-[11px] text-ink-3">{t("Snapshot after the candle close (median)")}</div><div className="num font-semibold text-ink">{data.timing.after_close_p50_s === null ? DASH : t("{n} min", { n: (data.timing.after_close_p50_s / 60).toFixed(1) })}</div></div>
      </div>
      <DataTable dense rows={reasons} rowKey={(r) => r.code} columns={[
        { key: "reason", header: "Fusion outcome", cell: (r) => t(HOLD_REASON_LABEL[r.code] ?? r.code) },
        { key: "n", header: "Runs", align: "right", cell: (r) => <span className="num">{r.n}</span> },
        { key: "pct", header: "Share", align: "right", cell: (r) => <span className="num">{pct(r.n, data.fused.total)}</span> },
      ]} />
      <DataTable dense rows={data.agents} rowKey={(a) => a.agent} columns={[
        { key: "agent", header: "Agent", cell: (a) => a.agent },
        { key: "bsh", header: "BUY / SELL / HOLD", align: "right", cell: (a) => <span className="num">{a.buy} / {a.sell} / {a.hold}</span> },
        { key: "hold", header: "HOLD %", align: "right", cell: (a) => <span className="num">{a.hold_pct ?? DASH}</span> },
        { key: "fail", header: "Failed", align: "right", cell: (a) => <span className="num">{a.failed}</span> },
        { key: "conf", header: "Confidence HOLD / direction", align: "right", cell: (a) => <span className="num">{a.confidence_hold?.toFixed(2) ?? DASH} / {a.confidence_directional?.toFixed(2) ?? DASH}</span> },
        { key: "lat", header: "Latency p50 / p90 (s)", align: "right", cell: (a) => <span className="num">{a.latency_p50_s ?? DASH} / {a.latency_p90_s ?? DASH}</span> },
      ]} />
      <DataTable dense rows={themes} rowKey={(r) => r.code} empty={<EmptyState compact title="No HOLD reason codes recorded" />} columns={[
        { key: "theme", header: "Agents' HOLD reasons (theme)", cell: (r) => t(THEME_LABEL[r.code] ?? r.code) },
        { key: "n", header: "HOLD answers", align: "right", cell: (r) => <span className="num">{r.n}</span> },
        { key: "pct", header: "Share", align: "right", cell: (r) => <span className="num">{pct(r.n, data.hold_themes.hold_outputs)}</span> },
      ]} />
      {Object.keys(data.paper).length > 0 && (
        <DataTable dense rows={Object.entries(data.paper).map(([code, n]) => ({ code, n }))} rowKey={(r) => r.code} columns={[
          { key: "paper", header: "PAPER outcome of directional decisions", wrap: true, cell: (r) => r.code === "opened" ? t("Opened") : st(r.code) },
          { key: "n", header: "Runs", align: "right", cell: (r) => <span className="num">{r.n}</span> },
        ]} />
      )}
    </div>
  );
}
