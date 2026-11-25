// Strategy Router (P4; docs/phase-3/SF_ROUTER_SINGLE_MT5.md, ADR-0020 Proposed).
//
// A record of which strategy version the single MT5 gateway is assigned and in which mode. Nothing
// on this page can execute: the only write records a DISABLED assignment (password + code, or the
// 5-minute window). The other modes are shown, but their buttons are always disabled and carry the
// reason (while BROKER_WRITES_LOCKED is True: "Execution locks are enabled"). The api client has no
// function that could request them.

import { CheckCircle2, CircleHelp, Lock, Waypoints, XCircle } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { routerApi } from "../api/client";
import { useStrategyRouter } from "../api/hooks";
import type { RouterCheck, RouterMode, RouterStatus, RouterStrategy } from "../api/types";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, KeyValue, Notice, PageHeader, QueryView, StatusPill, Timestamp } from "../components/ui";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";

const LOCKS_REASON = "Execution locks are enabled";
const ACTIVE_MODES: Array<Exclude<RouterMode, "disabled">> = ["paper_shadow", "demo_manual", "demo_auto"];
const MODE_LABEL: Record<RouterMode, string> = {
  disabled: "DISABLED",
  paper_shadow: "PAPER shadow",
  demo_manual: "DEMO manual",
  demo_auto: "DEMO automatic",
};
const REASON_TEXT: Record<string, string> = {
  phase_lock: LOCKS_REASON,
  mode_locked: "This mode's own lock is off",
  kill_switch: "The kill switch is engaged",
  not_qualified: "Not qualified",
  broker_incompatible: "Broker not compatible",
  broker_unknown: "Broker compatibility unknown",
};
const COMPAT: Record<RouterStrategy["compatibility"]["state"], { tone: Tone; label: string }> = {
  compatible: { tone: "ok", label: "COMPATIBLE" },
  incompatible: { tone: "bad", label: "INCOMPATIBLE" },
  unknown: { tone: "warn", label: "UNKNOWN" },
};

export function RouterPage() {
  const router = useStrategyRouter();
  const until = router.data?.reauth_expires_at ?? null;
  const windowOpen = useWindowOpen(until);
  const reauth = useReauth(windowOpen, [["router"]]);
  return (
    <>
      <PageHeader
        title="Strategy Router"
        description="Which strategy version the MT5 gateway is assigned, and in which mode. A record only: nothing on this page can send anything to the broker."
      />
      <QueryView query={router}>{(data) => <Body data={data} ask={reauth.ask} />}</QueryView>
      {reauth.dialog}
    </>
  );
}

function Body({ data, ask }: { data: RouterStatus; ask: Ask }) {
  return (
    <div className="space-y-4">
      {!data.locks.activation_available && (
        <Notice tone="warn" title={data.locks.activation_blocked_reason ?? LOCKS_REASON}>
          <T>Only a DISABLED assignment can be recorded. Every other mode stays locked in code (BROKER_WRITES_LOCKED) and is refused by the server.</T>
        </Notice>
      )}
      <GatewayCard data={data} />
      <StrategiesCard data={data} />
      {data.strategies.map((s) => (
        <StrategyCard key={s.version_id} strategy={s} locks={data.locks} ask={ask} />
      ))}
      <HistoryCard data={data} />
    </div>
  );
}

function lockBadge(on: boolean, onLabel: string, offLabel: string, onTone: Tone, offTone: Tone) {
  return <Badge tone={on ? onTone : offTone}>{on ? onLabel : offLabel}</Badge>;
}

function GatewayCard({ data }: { data: RouterStatus }) {
  const t = useT();
  const st = useServerText();
  const g = data.gateway;
  const l = data.locks;
  const source = g.account_server_source === "terminal" ? "read from the terminal" : g.account_server_source === "broker_account" ? "the active DEMO account record" : null;
  return (
    <Card title="MT5 gateway" subtitle="The single gateway of this installation (primary)" actions={<Waypoints className="size-4 text-ink-3" aria-hidden />}>
      <div className="grid gap-4 lg:grid-cols-2">
        <section aria-label={t("Gateway")}>
          <KeyValue items={[
            ["Gateway", g.id],
            ["Configured", <Badge key="c" tone={g.configured ? "ok" : "neutral"}>{g.configured ? "YES" : "NO"}</Badge>],
            ["Connection", <StatusPill key="s" state={g.connection} />],
            ["Account server", g.account_server ? <span key="a">{g.account_server}{source && <span className="ml-1 text-xs text-ink-3">(<T>{source}</T>)</span>}</span> : <T>unknown</T>],
            ["Account type", g.account_kind ? <Badge key="k" tone={g.account_kind === "demo" ? "info" : "bad"}>{g.account_kind.toUpperCase()}</Badge> : <T>unknown</T>],
            ...(g.terminal_live === undefined ? [] : [["Terminal identity", (
              <span key="i" className="inline-flex flex-wrap items-center justify-end gap-1">
                <Badge tone={g.terminal_live ? "ok" : "warn"}>{g.terminal_live ? "LIVE" : t("NOT CONFIRMED")}</Badge>
                {!g.terminal_live && g.terminal_reason && <span className="text-xs text-ink-3">{st(g.terminal_reason, g.terminal_reason_msg)}</span>}
                {!g.terminal_live && g.last_terminal_server && <span className="text-xs text-ink-3">{t("last seen on {server}, not confirmed", { server: g.last_terminal_server })}</span>}
              </span>
            )] as [string, ReactNode]]),
            ["Checked", <Timestamp key="t" iso={g.checked_at} />],
          ]} />
          {g.server_mismatch && (
            <div className="mt-3">
              <Notice tone="bad" title="Terminal and active account differ">
                {`${g.terminal_server ?? "?"} / ${g.active_account_server ?? "?"}`}
              </Notice>
            </div>
          )}
        </section>
        <section aria-label={t("Execution locks")}>
          <KeyValue items={[
            ["BROKER_WRITES_LOCKED", lockBadge(l.broker_writes_locked, "LOCKED", "LIFTED", "bad", "warn")],
            ["Manual DEMO writes", lockBadge(l.manual_demo_writes_enabled, "ON", "OFF", "warn", "neutral")],
            ["Automatic DEMO writes", lockBadge(l.auto_demo_writes_enabled, "ON", "OFF", "warn", "neutral")],
            ["PAPER shadow", lockBadge(l.paper_shadow_enabled, "ON", "OFF", "warn", "neutral")],
            ["Kill switch", lockBadge(l.kill_switch_engaged, "ENGAGED", "RELEASED", "bad", "ok")],
          ]} />
          <p className="mt-2 flex items-center gap-1.5 text-xs text-ink-3">
            <Lock className="size-3.5" aria-hidden />
            <T>Code constants, not settings: nothing on this page can change them.</T>
          </p>
        </section>
      </div>
    </Card>
  );
}

function checkCount(checks: RouterCheck[]): string {
  return `${checks.filter((c) => c.state === "pass").length}/${checks.length}`;
}

function StrategiesCard({ data }: { data: RouterStatus }) {
  const t = useT();
  return (
    <Card title="Strategies" subtitle="Registered Strategy Factory versions and their assignment on the gateway" padded={false}>
      <DataTable
        rows={data.strategies}
        rowKey={(s) => s.version_id}
        empty={<EmptyState compact title="No strategy version is registered" />}
        columns={[
          { key: "strategy", header: "Strategy", cell: (s) => <span><span className="font-medium text-ink">{s.strategy_id}</span> <span className="text-ink-3">v{s.version_label}</span></span> },
          { key: "market", header: "Market", cell: (s) => `${s.instrument} ${s.timeframe}`, hideBelow: "sm" },
          { key: "mode", header: "Assignment", cell: (s) => <Badge tone={s.assignment.mode === "disabled" ? "neutral" : "warn"}>{MODE_LABEL[s.assignment.mode]}</Badge> },
          { key: "qualified", header: "Qualification", cell: (s) => <Badge tone={s.qualification.qualified ? "ok" : "bad"}>{`${s.qualification.qualified ? t("QUALIFIED") : t("NOT QUALIFIED")} ${checkCount(s.qualification.checks)}`}</Badge> },
          { key: "broker", header: "Broker compatibility", cell: (s) => <Badge tone={COMPAT[s.compatibility.state].tone}>{COMPAT[s.compatibility.state].label}</Badge> },
        ]}
      />
    </Card>
  );
}

const STATE_ICON = {
  pass: { Icon: CheckCircle2, className: "text-emerald-500", label: "met" },
  fail: { Icon: XCircle, className: "text-rose-500", label: "not met" },
  unknown: { Icon: CircleHelp, className: "text-amber-500", label: "unknown" },
} as const;

function Checklist({ title, checks }: { title: string; checks: RouterCheck[] }) {
  const t = useT();
  const st = useServerText();
  return (
    <section aria-label={t(title)}>
      <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3"><T>{title}</T></h3>
      <ul className="space-y-2">
        {checks.map((c) => {
          const { Icon, className, label } = STATE_ICON[c.state];
          return (
            <li key={c.id} className="flex items-start gap-2 text-sm" data-state={c.state}>
              <Icon className={`mt-0.5 size-4 shrink-0 ${className}`} aria-label={t(label)} />
              <div className="min-w-0">
                <div className="text-ink"><T>{c.label}</T></div>
                <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{st(c.detail, c.detail_msg)}</div>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function blockedReason(strategy: RouterStrategy, mode: Exclude<RouterMode, "disabled">, locks: RouterStatus["locks"]): string {
  if (locks.broker_writes_locked) return LOCKS_REASON;
  const codes = strategy.blocked[mode];
  if (codes.length) return codes.map((c) => REASON_TEXT[c] ?? c).join(" · ");
  return "Not available from this dashboard";
}

function StrategyCard({ strategy, locks, ask }: { strategy: RouterStrategy; locks: RouterStatus["locks"]; ask: Ask }) {
  const t = useT();
  const [reason, setReason] = useState("");
  const name = `${strategy.strategy_id} v${strategy.version_label}`;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const text = reason.trim();
    ask({
      title: "Record DISABLED assignment",
      detail: `${name} · ${t("gateway")} ${strategy.assignment.gateway_id}`,
      confirmLabel: "Record DISABLED",
      run: (reauth) => routerApi.recordDisabled(reauth, strategy.version_id, text),
      done: () => setReason(""),
    });
  };
  const a = strategy.assignment;
  return (
    <Card title={name} subtitle={`${strategy.instrument} ${strategy.timeframe} · ${strategy.status} · ${strategy.version_id.slice(0, 12)}`}
      actions={<Badge tone={a.mode === "disabled" ? "neutral" : "warn"}>{MODE_LABEL[a.mode]}</Badge>}>
      <div className="space-y-4" role="region" aria-label={t("Router strategy {name}", { name })}>
        <p className="text-xs text-ink-3">
          {a.explicit
            ? <>{t("Recorded")} <Timestamp iso={a.created_at} />{a.reason ? ` · ${a.reason}` : ""}</>
            : <T>Never assigned: disabled by default.</T>}
        </p>
        <div className="grid gap-4 lg:grid-cols-2">
          <Checklist title="Qualification" checks={strategy.qualification.checks} />
          <Checklist title="Broker compatibility" checks={strategy.compatibility.checks} />
        </div>
        <form onSubmit={submit} aria-label={t("Record assignment for {name}", { name })} className="space-y-3 border-t border-line pt-3">
          <label className="block text-xs text-ink-3"><T>Reason</T>
            <input className={FIELD} required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)}
              placeholder={t("Why this assignment (kept in the audit log)")} />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" tone="primary" disabled={reason.trim().length < 3}><T>Record DISABLED assignment</T></Button>
            {ACTIVE_MODES.map((mode) => {
              const why = blockedReason(strategy, mode, locks);
              return (
                <Button key={mode} disabled title={t(why)}>
                  <Lock className="size-3" aria-hidden />
                  {MODE_LABEL[mode]}
                </Button>
              );
            })}
          </div>
          <p className="text-xs text-ink-3" data-testid="activation-reason">
            <Lock className="mr-1 inline size-3" aria-hidden />
            <T>{blockedReason(strategy, "demo_manual", locks)}</T>
          </p>
        </form>
      </div>
    </Card>
  );
}

function HistoryCard({ data }: { data: RouterStatus }) {
  const t = useT();
  const names = new Map(data.strategies.map((s) => [s.version_id, `${s.strategy_id} v${s.version_label}`]));
  return (
    <Card title="Audit trail" subtitle="Recorded assignments and refused requests (append-only)">
      <div className="grid gap-4 lg:grid-cols-2">
        <section aria-label={t("Recorded assignments")}>
          <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3"><T>Recorded assignments</T></h3>
          {data.history.length === 0 ? <EmptyState compact title="Nothing recorded yet" /> : (
            <ul className="space-y-1.5 text-sm">
              {data.history.map((h) => (
                <li key={h.id ?? h.created_at} className="flex flex-wrap items-center gap-2">
                  <Badge tone="neutral">{MODE_LABEL[h.mode]}</Badge>
                  <span className="text-ink">{names.get(h.version_id) ?? h.version_id.slice(0, 12)}</span>
                  <span className="text-xs text-ink-3"><Timestamp iso={h.created_at} />{h.reason ? ` · ${h.reason}` : ""}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section aria-label={t("Refused requests")}>
          <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3"><T>Refused requests</T></h3>
          {data.recent_refusals.length === 0 ? <EmptyState compact title="No refused request" /> : (
            <ul className="space-y-1.5 text-sm">
              {data.recent_refusals.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-2">
                  <Badge tone="bad">{r.mode ? MODE_LABEL[r.mode] : "?"}</Badge>
                  <span className="text-ink">{(r.version_id && names.get(r.version_id)) ?? r.version_id?.slice(0, 12)}</span>
                  <span className="text-xs text-ink-3"><Timestamp iso={r.at} /> · {r.reasons.map((c) => t(REASON_TEXT[c] ?? c)).join(", ")}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </Card>
  );
}
