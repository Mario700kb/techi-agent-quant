import type { ReactNode } from "react";
import { PaperStatus, RISK_STEP } from "../components/paperExecution";
import { T, useT } from "../lib/i18n";
import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { useRun } from "../api/hooks";
import type { RefusedPlan, RunDetail, RunProvenance, Vote } from "../api/types";
import {
  ActionBadge,
  Badge,
  Card,
  ConfidenceBar,
  cx,
  DataTable,
  FreshnessBadge,
  Grid,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  SimulatedBadge,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatDuration, formatLatency, formatNumber, formatPercent, titleCase } from "../lib/format";
import { actionTone, usePreferences } from "../lib/preferences";
import { OutputsTable } from "./Agents";
import { usd } from "../components/aiCosts";
import { Lifecycle } from "./Signals";

const DATA_SOURCE: Record<string, string> = {
  "mt5-gateway": "MT5 Demo via the gateway",
  synthetic: "Synthetic bars (no market data)",
  simulated: "Synthetic bars (no market data)", // rows recorded before Phase 2.5
  cycle_file: "Engine cycle file",
};

export function RunPage() {
  const { runId } = useParams();
  const query = useRun(runId);
  return (
    <>
      <PageHeader
        title="Analysis result"
        actions={<Link to="/agents" className="inline-flex items-center gap-1 text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><ArrowLeft className="size-3" /> <T>Agents</T></Link>}
      />
      <QueryView query={query}>{(detail) => <RunBody detail={detail} />}</QueryView>
    </>
  );
}

function RunBody({ detail }: { detail: RunDetail }) {
  const t = useT();
  const { run, outputs, fusion, signal, risk, provenance } = detail;
  return (
    <div className="space-y-4">
      {run.simulated && (
        <Notice tone="warn" title="SIMULATED — not real AI analysis">
          <T>Deterministic simulated agents produced these results; no AI provider was called. Their confidence is a heuristic, and their agreement is not independent model consensus.</T>
          {provenance?.market_data ? <>{" "}{t("Data: {label}.", { label: provenance.market_data.label })}</> : ""}
        </Notice>
      )}
      {run.data_origin === "fixture" && (
        <Notice tone="warn" title="FIXTURE data"><T>Sample data seeded for UI development (maq-api fixtures seed). Not a real analysis.</T></Notice>
      )}
      <Notice tone="neutral" title="Analysis only — not an execution permission">
        <T>A risk approval here never authorises an order. Broker writes are locked; nothing from this run was or can be sent to a broker.</T>
      </Notice>
      <Grid className="lg:grid-cols-3">
        <Card
          title={`${run.instrument} · ${run.timeframe ?? DASH}`}
          subtitle={run.source === "operator" ? t(run.mode === "research" ? "Operator research" : "Operator simulation") : run.source_ref ?? run.source}
          actions={<span className="flex gap-1">{run.simulated && <SimulatedBadge />}<OriginBadge origin={run.data_origin} /></span>}
        >
          <KeyValue
            items={[
              ["Status", <StatusPill key="s" state={run.status} />],
              ["Started", <Timestamp key="t" iso={run.started_at} relative={false} />],
              ["Duration", run.duration_ms === null ? DASH : formatDuration(run.duration_ms / 1000)],
              ["Market data", run.data_source ? (DATA_SOURCE[run.data_source] ? t(DATA_SOURCE[run.data_source]!) : run.data_source) : DASH],
              ["Quote age at analysis", run.data_age_seconds === null ? DASH : formatDuration(run.data_age_seconds)],
              ["Agents ok / failed", `${run.agents_ok} / ${run.agents_failed}`],
              ["AI cost (estimate)", run.simulated ? t("none (simulated)") : run.cost_usd === null || run.cost_usd === undefined ? DASH
                : t("{cost} · {in} / {out} tokens", { cost: usd(run.cost_usd), in: formatNumber(run.tokens_in ?? 0, 0), out: formatNumber(run.tokens_out ?? 0, 0) })],
              ["Error", run.error ?? DASH],
            ]}
          />
        </Card>
        <Card title="Fusion decision" subtitle={fusion?.simulated ? "Simulated agents — not independent consensus" : undefined}>
          {fusion ? (
            <div className="space-y-3">
              <KeyValue
                items={[
                  ["Action", <ActionBadge key="a" action={fusion.action} />],
                  ["Weight supporting it", formatPercent(fusion.agreement_ratio)],
                  ["Directional score", formatNumber(fusion.directional_score)],
                  [fusion.simulated ? "Avg heuristic score" : "Avg confidence", <ConfidenceBar key="c" value={fusion.average_confidence} basis={fusion.simulated ? "simulated_heuristic" : undefined} />],
                  ["Regime", `${t(titleCase(fusion.regime))}${fusion.regime_ok === false ? ` (${t("no agreement")})` : ""}`],
                ]}
              />
            </div>
          ) : (
            <p className="text-sm text-ink-3"><T>No fusion decision: the run produced no usable agent signal.</T></p>
          )}
          {detail.fusion_explanation.length > 0 && (
            <ul className="mt-3 list-disc space-y-1 pl-4 text-xs text-ink-2" aria-label={t("Fusion explanation")}>
              {detail.fusion_explanation.map((line) => <li key={line}>{line}</li>)}
            </ul>
          )}
        </Card>
        <Card title="Risk decision">
          {signal ? (
            <div className="space-y-3">
              <KeyValue
                items={[
                  ["Risk (preliminary)", <StatusPill key="r" state={signal.risk_outcome} label={RISK_STEP[signal.risk_outcome]} />],
                  ["PAPER result", <PaperStatus key="p" paper={signal.paper_execution} />],
                  ["Fusion → after risk", <span key="f" className="inline-flex gap-1"><ActionBadge action={signal.research_action} /> → <ActionBadge action={signal.final_action} /></span>],
                  ["Execution permitted", <Badge key="e" tone="bad"><T>NO</T></Badge>],
                ]}
              />
              {detail.risk_reasons.length > 0 ? (
                <ul className="space-y-2" aria-label={t("Risk reasons")}>
                  {detail.risk_reasons.map((reason) => (
                    <li key={reason.code} className="rounded-md bg-surface-2 p-2 text-xs">
                      <div className="font-medium text-ink">{reason.title}</div>
                      <div className="text-ink-3">{reason.detail}</div>
                      <code className="text-[10px] text-ink-3">{reason.code}</code>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-ink-3">
                  {t(signal.risk_outcome === "not_applicable" ? "The ensemble said HOLD: there was nothing for the risk layer to check." : "No risk limit was hit.")}
                </p>
              )}
              {risk?.daily_stats && <p className="text-[11px] text-ink-3">{t("Daily figures from {source}.", { source: String(risk.daily_stats.source ?? t("the run")) })}</p>}
              <Lifecycle signal={signal} />
            </div>
          ) : (
            <p className="text-sm text-ink-3"><T>No signal for this run.</T></p>
          )}
        </Card>
      </Grid>
      <VotesCard votes={detail.votes} simulated={run.simulated} />
      <Card title="Agent results" subtitle="Each research agent's recommendation for this run" padded={false}>
        <OutputsTable outputs={outputs} />
      </Card>
      {provenance && <ProvenanceCard provenance={provenance} />}
    </div>
  );
}

const ACTIONS = ["BUY", "HOLD", "SELL"] as const;

export function VotesCard({ votes, simulated }: { votes: Vote[]; simulated: boolean }) {
  const t = useT();
  const { price_colors } = usePreferences();
  const voted = votes.filter((v) => v.action);
  const failed = votes.filter((v) => !v.action);
  const weightOf = (v: Vote) => v.weight ?? 1;
  const total = voted.reduce((sum, v) => sum + weightOf(v), 0);
  const bars = { BUY: "bg-emerald-500/70", HOLD: "bg-slate-500/70", SELL: "bg-rose-500/70" } as const;
  return (
    <Card
      title="Agent votes"
      subtitle={simulated ? "Simulated agents: correlated stand-ins, not independent models" : "Bar width = fusion weight (1.0 when no weight was recorded)"}
      actions={simulated ? <SimulatedBadge /> : undefined}
    >
      {votes.length === 0 ? (
        <p className="text-sm text-ink-3"><T>No agent took part in this run.</T></p>
      ) : (
        <div className="space-y-3">
          {total > 0 && (
            <div className="flex h-3 w-full overflow-hidden rounded-full bg-surface-2" role="img" aria-label={t("Votes: {list}", { list: ACTIONS.map((a) => `${voted.filter((v) => v.action === a).length} ${a}`).join(", ") })}>
              {ACTIONS.map((action) => {
                const share = voted.filter((v) => v.action === action).reduce((sum, v) => sum + weightOf(v), 0) / total;
                return share > 0 ? <div key={action} className={bars[action]} style={{ width: `${share * 100}%` }} title={t("{action}: {p} of the weight", { action, p: formatPercent(share) })} /> : null;
              })}
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-3">
            {ACTIONS.map((action) => {
              const group = voted.filter((v) => v.action === action);
              return (
                <div key={action} className="rounded-md border border-line p-2">
                  <div className={cx("mb-1 font-mono text-xs font-bold", actionTone(action, price_colors))}>{action} · {group.length}</div>
                  {group.length === 0 ? <p className="text-[11px] text-ink-3"><T>no votes</T></p> : (
                    <ul className="space-y-1">
                      {group.map((v) => (
                        <li key={v.agent_id} className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-mono">{v.agent_id}{v.weight !== null && <span className="text-ink-3"> ×{formatNumber(v.weight, 2)}</span>}</span>
                          <ConfidenceBar value={v.confidence} basis={simulated ? "simulated_heuristic" : undefined} />
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
          {failed.length > 0 && (
            <p className="text-xs text-ink-3">
              {t("Did not vote:")} {failed.map((v) => <span key={v.agent_id} className="mr-2"><span className="font-mono">{v.agent_id}</span> <StatusPill state={v.status} title={v.error ?? undefined} /></span>)}
            </p>
          )}
        </div>
      )}
    </Card>
  );
}

const refusedPlans = (plans: RefusedPlan[]) => plans.map((p) => `${p.agent ?? DASH} (${p.code ?? DASH})`).join(", ");

function ProvenanceCard({ provenance }: { provenance: RunProvenance }) {
  const t = useT();
  const market = provenance.market_data;
  return (
    <Card title="Provenance" subtitle="What was called, with which data, configuration and code">
      <Grid className="lg:grid-cols-3">
        <KeyValue
          items={[
            ["Agents", provenance.agents_kind === "simulated" ? <SimulatedBadge key="s" /> : <Badge key="r" tone="info"><T>REAL PROVIDERS</T></Badge>],
            ["Confirmed", provenance.confirmed_at ? <Timestamp key="c" iso={provenance.confirmed_at} relative={false} /> : t("not needed (free)")],
            ["Cost acknowledged", t(provenance.cost_acknowledged ? "yes" : "no")],
            ["Automatic retries", String(provenance.retries)],
            ["Paper trade", !provenance.paper_trade ? DASH : provenance.paper_trade.opened
              ? <Link key="p" to="/trading" className="text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>opened (PAPER)</T></Link>
              : <span key="p" className="text-xs text-ink-3">{t("not opened: {reason}", { reason: provenance.paper_trade.reason ?? "" })}</span>],
            ...(provenance.paper_trade?.plan_fallback || provenance.paper_trade?.plans_refused ? [["Plan used", <span key="f" className="text-xs">
              {provenance.paper_trade.plan_fallback ? t("{agent}'s plan; refused before it: {plans}", { agent: provenance.paper_trade.plan_fallback.agent, plans: refusedPlans(provenance.paper_trade.plan_fallback.refused) })
                : t("none; refused: {plans}", { plans: refusedPlans(provenance.paper_trade.plans_refused ?? []) })}</span>] as [string, ReactNode]] : []),
            ["Code", provenance.code ? <span key="b" className="font-mono text-xs">{provenance.code.build}{provenance.code.branch ? ` (${provenance.code.branch})` : ""}</span> : t("UNKNOWN")],
          ]}
        />
        <KeyValue
          items={[
            ["Market data", market?.label ?? DASH],
            ["Freshness at analysis", market?.freshness && market.freshness !== "not_applicable" ? <FreshnessBadge key="f" freshness={market.freshness} detail={market.freshness_detail} /> : DASH],
            ["Quote time", <Timestamp key="q" iso={market?.quote_time ?? null} relative={false} />],
            ["Bars", market?.bars ? t("{n} · last {time}", { n: market.bars, time: market.last_bar_time ? new Date(market.last_bar_time).toISOString().slice(0, 16).replace("T", " ") + " UTC" : DASH }) : DASH],
            ["Why synthetic", market?.reason ?? DASH],
          ]}
        />
        <KeyValue
          items={Object.entries(provenance.config).map(([name, hash]) => [
            name.replace("_sha256", "").replace(/_/g, " "),
            <span key={name} className="font-mono text-[11px]" title={hash ?? undefined}>{hash ? `${hash.slice(0, 12)}…` : t("unreadable")}</span>,
          ])}
        />
      </Grid>
      <div className="mt-3">
        <DataTable
          rows={provenance.calls}
          rowKey={(c) => c.agent}
          dense
          columns={[
            { key: "agent", header: "Agent", cell: (c) => <span className="font-mono text-xs">{c.agent}</span> },
            { key: "provider", header: "Provider", cell: (c) => <span className="text-xs">{c.provider}</span> },
            { key: "status", header: "Status", cell: (c) => <StatusPill state={c.status === "ok" ? "done" : c.status} /> },
            { key: "attempts", header: "Calls", align: "right", cell: (c) => <span className="num text-xs">{c.attempts}</span> },
            { key: "timeout", header: "Timeout", align: "right", cell: (c) => <span className="num text-xs">{c.timeout_seconds}s</span> },
            { key: "latency", header: "Latency", align: "right", cell: (c) => <span className="num text-xs">{formatLatency(c.latency_ms)}</span> },
            { key: "error", header: "Error", wrap: true, cell: (c) => <span className="text-xs text-rose-500">{c.error ?? ""}</span> },
          ]}
        />
      </div>
      <p className="mt-2 text-[11px] text-ink-3">{provenance.execution.note}</p>
    </Card>
  );
}
