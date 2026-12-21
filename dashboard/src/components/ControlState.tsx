import { Link } from "react-router";
import { useBroker, useControlState } from "../api/hooks";
import type { ControlState, SchedulerMode } from "../api/types";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";
import { Badge, Notice, Timestamp } from "./ui";

export const MODE_LABEL: Record<SchedulerMode, string> = {
  FIXED_INTERVAL: "Fixed interval",
  EVENT_DRIVEN: "Event-driven",
  ADAPTIVE_HYBRID: "Adaptive hybrid",
};

export const SCHEDULER_STATUS: Record<ControlState["scheduler"]["status"], { label: string; tone: Tone }> = {
  off: { label: "Schedule off", tone: "warn" },
  halted: { label: "Intraday analysis stopped", tone: "bad" },
  worker_off: { label: "Scheduler worker off", tone: "warn" },
  paid_off: { label: "Paid AI analysis off", tone: "warn" },
  dry_run: { label: "Dry run", tone: "warn" },
  waiting: { label: "Waiting for a scheduled run", tone: "neutral" },
  overdue: { label: "No recent scheduled run", tone: "warn" },
  recent: { label: "Recent scheduled run", tone: "ok" },
};
/** Why no scheduled analysis starts now; null while the schedule works. An unread state says so and is never "running". */
export function scheduleWaits(state: { data?: ControlState; isError: boolean }): string | null {
  if (state.isError) return "Schedule state unknown";
  const s = state.data?.scheduler.status;
  return s && ["off", "worker_off", "paid_off", "dry_run", "overdue"].includes(s) ? SCHEDULER_STATUS[s].label : null;
}
const EA_STATUS: Record<ControlState["ea_bridge_status"], { label: string; tone: Tone }> = {
  inert: { label: "Inert", tone: "neutral" },
  unverified: { label: "UNVERIFIED", tone: "warn" },
  waiting: { label: "No telemetry", tone: "neutral" },
  stale: { label: "Stale telemetry", tone: "warn" },
  ready: { label: "Ready", tone: "ok" },
};

export const ANALYSIS_SCHEDULE_LINK = "/settings/schedule#analysis-schedule";

/** On every page: only what stops every engine, or that the state itself could not be read. */
export function ControlStateBanner() {
  const t = useT();
  const st = useServerText();
  const query = useControlState();
  const broker = useBroker().data;
  const foreign = broker?.account && broker.account.kind !== "demo";
  const rejected = (broker?.state === "rejected" || foreign) && <div className="mb-4"><Notice tone="bad" title={foreign ? t("The connected account is {kind}", { kind: broker.account!.kind.toUpperCase() }) : "Non-DEMO account rejected"}>{t("The terminal is logged into an account that is not DEMO. Its data are refused and no engine uses it.")}{broker?.detail ? ` ${st(broker.detail)}` : ""}</Notice></div>;
  if (query.isError) return <>{rejected}<div className="mb-4"><Notice tone="warn" title="Control state unavailable" /></div></>;
  if (!query.data?.kill_switch_engaged) return rejected || null;
  return <>{rejected}<div className="mb-4"><Notice tone="bad" title="Global kill switch engaged">{t("Every engine refuses new entries; it is released only from the command line.")} <code>uv run maq kill-switch release</code></Notice></div></>;
}

/** The whole effective state in one row (AI Scheduler). */
export function ControlStateRibbon() {
  const t = useT();
  const query = useControlState();
  const state = query.isError ? undefined : query.data;
  const scheduler = state ? SCHEDULER_STATUS[state.scheduler.status] : undefined;
  const ea = state ? EA_STATUS[state.ea_bridge_status] : undefined;
  return (
    <div role="region" aria-label={t("Effective system state")} className="flex flex-wrap items-center gap-1.5 rounded-xl border border-line bg-surface px-4 py-3">
      {!state || !scheduler || !ea ? (
        <Badge tone={query.isError ? "warn" : "neutral"}>{t(query.isError ? "Control state unavailable" : "Loading control state")}</Badge>
      ) : (
        <>
          <Link to="/scheduler" className="rounded-md focus-visible:outline-2 focus-visible:outline-accent"><Badge tone={scheduler.tone}>{t(scheduler.label)} · {t(MODE_LABEL[state.scheduler.mode])}</Badge></Link>
          <Badge>{t("Paid AI")} · {t(state.paid_execution_enabled ? "ON" : "OFF")}</Badge>
          <Badge tone={state.kill_switch_engaged ? "bad" : "neutral"}>{t("Kill switch")} · {t(state.kill_switch_engaged ? "Engaged" : "Released")}</Badge>
          <Badge tone={ea.tone}>{t("EA bridge")} · {t(ea.label)}</Badge>
          <Badge>{state.mt5_login_masked ? `MT5 ${state.mt5_login_masked}` : t("MT5 identity unavailable")}</Badge>
          <Badge title={state.commit ?? undefined}>{state.release ?? t("Release unknown")} · {state.commit?.slice(0, 12) ?? t("Commit unknown")}</Badge>
        </>
      )}
    </div>
  );
}

export function SchedulerBanner({ state }: { state: ControlState["scheduler"] }) {
  const t = useT();
  const status = SCHEDULER_STATUS[state.status];
  return (
    <Notice tone={status.tone} title={status.label}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {state.status === "dry_run" && <span>{t("Dry run: decisions are logged, no AI call")}</span>}
        {state.status === "off" && (
          <Link to={ANALYSIS_SCHEDULE_LINK} className="font-medium underline underline-offset-2">
            {t("Open AI analysis schedule")}
          </Link>
        )}
        <span>
          {t("Last actual scheduler run")} · {state.last_actual_run_at
            ? <Timestamp iso={state.last_actual_run_at} relative={false} />
            : t("None recorded")}
        </span>
      </div>
    </Notice>
  );
}
