import { Link } from "react-router";
import { useControlState } from "../api/hooks";
import type { ControlState, SchedulerMode } from "../api/types";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { Badge, Notice, Timestamp } from "./ui";

export const MODE_LABEL: Record<SchedulerMode, string> = {
  FIXED_INTERVAL: "Fixed interval",
  EVENT_DRIVEN: "Event-driven",
  ADAPTIVE_HYBRID: "Adaptive hybrid",
};

const SCHEDULER_STATUS: Record<ControlState["scheduler"]["status"], { label: string; tone: Tone }> = {
  off: { label: "Schedule off", tone: "warn" },
  halted: { label: "Intraday analysis stopped", tone: "bad" },
  worker_off: { label: "Scheduler worker off", tone: "warn" },
  paid_off: { label: "Paid AI analysis off", tone: "warn" },
  dry_run: { label: "Dry run", tone: "warn" },
  waiting: { label: "Waiting for a scheduled run", tone: "neutral" },
  overdue: { label: "No recent scheduled run", tone: "warn" },
  recent: { label: "Recent scheduled run", tone: "ok" },
};
const EA_STATUS: Record<ControlState["ea_bridge_status"], { label: string; tone: Tone }> = {
  inert: { label: "Inert", tone: "neutral" },
  unverified: { label: "UNVERIFIED", tone: "warn" },
  waiting: { label: "No telemetry", tone: "neutral" },
  stale: { label: "Stale telemetry", tone: "warn" },
  ready: { label: "Ready", tone: "ok" },
};

export const ANALYSIS_SCHEDULE_LINK = "/settings/ai-providers#analysis-schedule";

export function ControlStateRibbon() {
  const t = useT();
  const query = useControlState();
  const state = query.isError ? undefined : query.data;
  const scheduler = state ? SCHEDULER_STATUS[state.scheduler.status] : undefined;
  const ea = state ? EA_STATUS[state.ea_bridge_status] : undefined;

  return (
    <div role="region" aria-label={t("Effective system state")}
      className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface px-3 py-1.5 sm:px-4 lg:px-6">
      {!state || !scheduler || !ea ? (
        <Badge tone={query.isError ? "warn" : "neutral"}>
          {t(query.isError ? "Control state unavailable" : "Loading control state")}
        </Badge>
      ) : (
        <>
          <Link to="/scheduler" className="rounded-md focus-visible:outline-2 focus-visible:outline-accent">
            <Badge tone={scheduler.tone}>{t(scheduler.label)} · {t(MODE_LABEL[state.scheduler.mode])}</Badge>
          </Link>
          <Badge tone={state.paid_execution_enabled ? "warn" : "neutral"}>
            {t("Paid AI")} · {t(state.paid_execution_enabled ? "ON" : "OFF")}
          </Badge>
          <Badge tone={state.kill_switch_engaged ? "bad" : "neutral"}>
            {t("Kill switch")} · {t(state.kill_switch_engaged ? "Engaged" : "Released")}
          </Badge>
          <Badge tone={ea.tone}>{t("EA bridge")} · {t(ea.label)}</Badge>
          <Badge>{state.mt5_login_masked ? `MT5 ${state.mt5_login_masked}` : t("MT5 identity unavailable")}</Badge>
          <Badge title={state.commit ?? undefined}>
            {state.release ?? t("Release unknown")} · {state.commit?.slice(0, 12) ?? t("Commit unknown")}
          </Badge>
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
