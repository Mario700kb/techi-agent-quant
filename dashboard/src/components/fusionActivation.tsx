// AI Fusion 2.1 (v03.24.0): the controlled activation. One approval of the exact plan; then every stage advances, waits or
// returns to the earlier behaviour on its own recorded evidence. Nothing here can raise a limit, promote or trade.
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { ActivationStage, ActivationView, CycleSummary } from "../api/fusion2";
import { useFusionOverview } from "./fusion2";
import { DASH, formatLatency, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { ControlCard } from "./controlSections";
import { TechDetails } from "./kit";
import { useReauth, useWindowOpen } from "./reauth";
import { Badge, Button, DataTable, Grid, KeyValue, Notice, QueryView, Stat, Timestamp } from "./ui";

const STATE: Record<string, [Tone, string]> = {
  waiting: ["neutral", "Waiting"], active: ["info", "Running"], passed: ["ok", "Passed"], blocked: ["bad", "Blocked"], reverted: ["warn", "Returned to the earlier behaviour"],
  off: ["neutral", "Switched off by the operator"], failed: ["bad", "Limits not met"],
};
const CODE: Record<string, string> = {
  not_approved: "Needs the approval of the plan", not_reached: "An earlier stage comes first", healthy: "All checks in order", collecting: "Collecting evidence", checkpoint_reached: "Checkpoint reached", observing: "Reading new quotes",
  accepted: "Accepted", switched_on_by_operator: "Switched on again by the operator", measuring: "Measuring", active_skips_only: "Active: it can only skip an analysis", measured_waiting_for_earlier_stages: "Measured; waits for the earlier stages", measured_waiting_time: "Measured; waits one day", measurement_only: "Measurement only: it cannot skip an analysis",
  would_skip_too_much: "It would skip too many analyses", low_disk: "Not enough free disk", a0_mismatch: "The copy did not match the baseline", low_valid_answer_rate: "Too many unusable answers", two_cycles_without_quorum: "Two analyses without enough answers",
  repeated_provider_call: "An agent was called twice", daily_limit_exceeded: "The daily limit was exceeded", switched_off_by_operator: "It stays off until you switch it on", server_ceiling: "Not allowed by the server", s0_accepted: "S0 limits not met yet",
  plan_source: "No scalping plan source", finished: "Finished", broker_locks_closed: "A broker lock is open", schedule_on: "The schedule is off", daily_limit_within_the_approved_maximum: "The daily limit is above the approved maximum", risk_configuration_readable: "The risk configuration cannot be read", disk: "Not enough free disk",
};
const num = (value: unknown) => (typeof value === "number" ? value : null);

/** One short line of evidence per stage; the full record is in the technical details. */
function evidenceLine(stage: ActivationStage, t: ReturnType<typeof useT>): string | null {
  const e = stage.evidence ?? {};
  switch (stage.key) {
    case "parallel_ai": {
      const now = e.parallel as CycleSummary | undefined; const before = e.sequential_before as CycleSummary | undefined;
      return now ? t("{n} of {m} analyses · median {a} (before: {b}) · valid answers {v}", { n: now.cycles, m: num(e.checkpoint_cycles) ?? 10, a: formatLatency(now.cycle_ms_median), b: formatLatency(before?.cycle_ms_median), v: formatPercent(now.valid_rate, 0) }) : null;
    }
    case "a0": return t("{n} of {m} trades reproduced", { n: num(e.pairs_evaluable) ?? 0, m: num(e.needed) ?? 5 });
    case "entry": return t("{n} plans", { n: Object.values((e.plans ?? {}) as Record<string, number>).reduce((a, b) => a + b, 0) });
    case "intelligence": return e.rounds === undefined ? null : t("{n} rounds · usable answers {u} · extra cost today ${c} of ${l}", { n: num(e.rounds) ?? 0, u: formatPercent(num(e.usable_rate), 0), c: formatNumber(num(e.added_usd_today), 3), l: formatNumber(num(e.added_usd_limit_per_day), 2) });
    case "scheduler": return e.gate_starts === undefined ? null : t("{n} of {m} starts measured · would skip {s}", { n: num(e.gate_starts) ?? 0, m: num(e.needed_starts) ?? 30, s: formatPercent(num(e.skip_share), 0) });
    case "s0": return e.complete_days === undefined ? null : t("{n} of 10 complete trading days · {h} hours", { n: num(e.complete_days) ?? 0, h: num(e.hours) ?? 0 });
    case "s1": return e.open === undefined ? null : t("{n} of 15 conditions open", { n: num(e.open) ?? 15 });
    default: return null;
  }
}

const CHECKPOINT: Record<string, string> = { ten_cycles: "After 10 analyses", first_complete_session: "First complete trading day", five_trading_days: "Five trading days" };

/** What waits for the operator, and what went wrong, stay in sight while the settings are folded. */
function ActivationState({ view }: { view: ActivationView }) {
  const t = useT();
  const passed = view.stages.filter((s) => s.state === "passed").length;
  const trouble = view.stages.filter((s) => s.state === "failed" || s.state === "reverted").length;
  const [tone, label]: [Tone, string] = view.status === "running" ? ["info", "Running"]
    : view.status === "paused" ? ["warn", "Paused: it waits for you to continue"]
    : !view.server_ready ? ["neutral", view.status === "stopped" ? "Stopped" : "Not allowed by the server"]
    : ["warn", view.status === "stopped" ? "Stopped: a new approval is needed" : "Waits for your approval"];
  return (
    <>
      <Badge tone={tone}>{t(label)}</Badge>
      <Badge>{t("{n} of {m} stages passed", { n: passed, m: view.stages.length })}</Badge>
      {trouble > 0 && <Badge tone="bad">{t("Stages outside their limits: {n}", { n: trouble })}</Badge>}
      {view.resources.collection_paused && <Badge tone="bad">{t("Collection paused: low disk space")}</Badge>}
    </>
  );
}

export function ActivationSection() {
  const query = useQuery({ queryKey: ["fusion2-activation"], queryFn: api.fusionActivation, refetchInterval: 60_000 });
  const overview = useFusionOverview();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  // a pause only holds back what is new: no password, no code, and it stays in sight while the settings are folded
  const pause = () => {
    setBusy(true); setFailed(false);
    void api.fusionActivationPause("operator pause from the dashboard").then(() => Promise.all([query.refetch(), overview.refetch()])).catch(() => setFailed(true)).finally(() => setBusy(false));
  };
  return (
    <ControlCard title="AI Fusion 2.1 activation" description="Activation, approvals, pause and resume · existing safeguards remain in place." settings="Activation settings"
      state={<QueryView query={query}>{(view) => <ActivationState view={view} />}</QueryView>}
      actions={<>
        {query.data?.status === "running" && <Button disabled={busy} onClick={pause}><T>Pause new stages</T></Button>}
        {failed && <span role="alert" className="text-xs text-bad"><T>The request failed. Check the connection to the API.</T></span>}
      </>}>
      <QueryView query={query}>{(view) => <Activation view={view} />}</QueryView>
    </ControlCard>
  );
}

function Activation({ view }: { view: ActivationView }) {
  const t = useT();
  const reauth = useReauth(useWindowOpen(view.reauth_expires_at), [["fusion2-activation"], ["fusion2-overview"]]);
  const idle = view.status === "not_approved" || view.status === "stopped";
  const approve = () => reauth.ask({
    title: "Approve the activation plan?", danger: true, fresh: true, confirmLabel: "Approve and start",
    detail: (
      <div className="space-y-2">
        <p>{t("You approve plan {sha} and the use of new XAUUSD quotes from this moment on.", { sha: view.plan_sha256.slice(0, 12) })}</p>
        <ul className="list-disc space-y-1 pl-4">
          <li><T>The four AI agents answer at the same time.</T></li>
          <li>{t("While a position is open, the same request also asks how to manage it. Extra cost: at most ${n} a day (estimate).", { n: formatNumber(view.plan.management_request.max_added_usd_per_day, 2) })}</li>
          <li><T>Virtual experiments start in their own ledger. The PAPER rules, limits and weights do not change.</T></li>
          <li><T>Later, if its measurement allows it, the scheduler may skip some analyses. It can never add one.</T></li>
        </ul>
      </div>
    ),
    run: (credentials) => api.fusionActivationStart(credentials, view.plan_sha256),
  });
  return (
    <>
      <div className="space-y-3">
        <p className="text-[13px] text-ink-3">{idle ? <T>One approval. Then each stage advances only on its own evidence and returns by itself when a limit is broken. It asks for your password and authenticator code every time.</T> : <T>Each stage advances only on its own evidence and returns by itself when a limit is broken.</T>}</p>
        {idle ? <Button tone="primary" disabled={!view.server_ready} onClick={approve}><T>Review and approve…</T></Button>
          : view.status === "running" ? null : <Button onClick={() => reauth.ask({ title: "Continue the activation?", confirmLabel: "Continue", run: (credentials) => api.fusionActivationResume(credentials) })}><T>Continue</T></Button>}
      <TechDetails summary="Stages, conditions and reports">
      <div className="space-y-4">
        {!view.server_ready && idle && <Notice tone="warn" title="Not allowed by the server"><T>The server configuration does not allow every function of the plan yet.</T></Notice>}
        {view.server_ready && idle && <Notice tone="info" title={view.status === "stopped" ? "Stopped: a new approval is needed" : "Ready: nothing new is on yet"}><T>One approval with password and code starts the whole sequence.</T></Notice>}
        {view.status === "paused" && <Notice tone="warn" title="Paused"><T>No new stage starts. What is on stays on, and the automatic returns stay armed.</T></Notice>}
        {view.resources.collection_paused && <Notice tone="bad" title="Collection paused: low disk space"><T>The virtual experiments write nothing until there is enough free space. The PAPER account is not affected.</T></Notice>}
        <Grid className="grid-cols-2 lg:grid-cols-4">
          <Stat label="Status" value={t(view.status === "running" ? "Running" : view.status === "paused" ? "Paused" : view.status === "stopped" ? "Stopped" : "Not approved")} />
          <Stat label="Approved" value={view.approved_at ? <Timestamp iso={view.approved_at} /> : DASH} />
          <Stat label="Free disk" value={view.resources.disk_free_gb === null ? DASH : `${formatNumber(view.resources.disk_free_gb, 1)} GB`} hint={t("pauses below {n} GB", { n: view.resources.pause_below_gb })} />
          <Stat label="API memory" value={view.resources.api_memory_mb === null ? DASH : `${formatNumber(view.resources.api_memory_mb, 0)} MB`} />
        </Grid>
        <DataTable rows={view.stages} rowKey={(s) => s.key}
          columns={[
            { key: "stage", header: "Stage", wrap: true, cell: (s) => <span className="font-medium text-ink">{t(s.title)}<span className="block text-xs font-normal text-ink-3">{t(s.does)}</span><span className="block text-xs font-normal text-ink-2 sm:hidden">{t(CODE[s.code] ?? s.code)}</span></span> },
            { key: "state", header: "Status", cell: (s) => <Badge tone={(STATE[s.state] ?? ["neutral"])[0] as Tone}>{t((STATE[s.state] ?? ["", s.state])[1])}</Badge> },
            { key: "why", header: "Now", wrap: true, cell: (s) => { const line = evidenceLine(s, t); return <span className="text-sm text-ink-2">{t(CODE[s.code] ?? s.code)}{line && <span className="block text-xs text-ink-3">{line}</span>}</span>; } },
            { key: "gate", header: "Condition", wrap: true, cell: (s) => <span className="text-xs text-ink-3">{t(s.gate)}{s.rollback && <span className="block">{t("Return rule")}: {t(s.rollback)}</span>}</span> },
          ]} />
        {view.checkpoints.length > 0 && (
          <div><h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Recorded reports</T></h3>
            <DataTable rows={view.checkpoints} rowKey={(c) => c.name} dense
              columns={[
                { key: "name", header: "Report", cell: (c) => <span className="font-medium text-ink">{t(CHECKPOINT[c.name] ?? c.name)}<span className="block text-[11px] font-normal text-ink-3"><Timestamp iso={c.at} /></span></span> },
                { key: "n", header: "Analyses", align: "right", cell: (c) => c.report.parallel.cycles + c.report.sequential.cycles },
                { key: "speed", header: "Median cycle", align: "right", cell: (c) => formatLatency(c.report.parallel.cycle_ms_median) },
                { key: "cost", header: "AI cost", align: "right", cell: (c) => `$${formatNumber(c.report.ai_cost_usd, 2)}` },
                { key: "paper", header: "PAPER trades", align: "right", cell: (c) => Object.values(c.report.paper_trades).reduce((a, b) => a + b, 0) },
                { key: "advice", header: "Advice rounds", align: "right", cell: (c) => Object.values(c.report.management_rounds).reduce((a, b) => a + b, 0) },
              ]} />
            <p className="mt-2 text-xs text-ink-3"><T>Technical reports. They are not a financial conclusion.</T></p></div>
        )}
        <TechDetails summary="Conditions for Scalping S1">
          <KeyValue items={view.s1_gates.map((g): [ReactNode, ReactNode] => [t(g.label), <span key={g.key}><Badge tone={g.ok ? "ok" : "warn"}>{t(g.ok ? "met" : "open")}</Badge>{g.note && !g.ok && <span className="ml-2 text-xs text-ink-3">{t(g.note)}</span>}</span>])} />
        </TechDetails>
        <TechDetails summary="What the approval covers">
          <KeyValue items={[
            ["Data", t(view.plan.data_use.source)], ["From", t(view.plan.data_use.from)], ["Used for", view.plan.data_use.purposes.map((p) => t(p)).join(", ")],
            ["Never used", view.plan.data_use.excluded.map((p) => t(p)).join("; ")], ["The plan never allows", view.plan.never.map((p) => t(p)).join("; ")],
            ["Plan", <span key="sha" className="font-mono text-xs">{view.plan_sha256.slice(0, 16)}</span>],
            ...(view.authorization ? [["Recorded authorization", <span key="a" className="font-mono text-xs">{`v${view.authorization.version} ${view.authorization.sha256.slice(0, 16)}`}</span>] as [ReactNode, ReactNode]] : []),
          ]} />
        </TechDetails>
      </div>
      </TechDetails>
      </div>
      {reauth.dialog}
    </>
  );
}
