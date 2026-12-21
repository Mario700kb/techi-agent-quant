import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, CircleDashed, PlugZap, RefreshCw, XCircle } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client";
import { useAgents, useBroker, useCryptoHealth, useEngineEvents, useEvents, useHealth, useRuntime } from "../api/hooks";
import { BackupRecovery } from "../components/BackupRecovery";
import { HostHealth } from "../components/HostHealth";
import { FeedCard } from "../components/crypto";
import type { BrokerView, CryptoHealth, EventView, Health, RuntimeView, TopologyNode } from "../api/types";
import {
  Badge,
  Button,
  Card,
  cx,
  DataTable,
  EmptyState,
  Grid,
  KeyValue,
  Notice,
  PageHeader,
  QueryView,
  ReadinessPill,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatLatency, titleCase } from "../lib/format";
import { TechDetails } from "../components/kit";
import { TerminalsCard } from "../components/Terminals";
import { ToolTable } from "../components/ToolTable";
import { BackupsCard, PaperExecutions, ReleaseCard, ServicesCard, SourceCharts, TerminalsTable } from "../components/systemCards";
import { closedAt } from "./Overview";

const CATEGORIES = ["", "safety", "kill_switch", "broker", "market_data", "ingest", "analysis", "system", "config"];

export function HealthPage() {
  const st = useServerText();
  const health = useHealth();
  const errors = useEvents({ severity: "error", limit: 25 });
  const client = useQueryClient();
  const ingest = useMutation({ mutationFn: api.ingest, onSuccess: () => void client.invalidateQueries() });
  const t = useT();
  const reread = (
    <button
            type="button"
            onClick={() => ingest.mutate()}
            disabled={ingest.isPending}
            title={t("Re-read logs/cycles and the paper state now (local files only; no AI call, no MT5)")}
            className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-2 hover:bg-surface-2 disabled:opacity-50"
          >
            <RefreshCw className="size-3.5" aria-hidden /> <T>Re-read engine output</T>
          </button>
  );
  return (
    <>
      <PageHeader
        title="System Health"
        description="Backend, database, MT5 gateway and AI provider configuration, with the service event log."
      />
      {ingest.data && (
        <div className="mb-4">
          <Notice tone="info" title={t("Read {scanned} cycle file(s), {ingested} new", { scanned: ingest.data.cycles_scanned, ingested: ingest.data.cycles_ingested })}>
            {ingest.data.cycles_failed ? t("{n} file(s) could not be read.", { n: ingest.data.cycles_failed }) : "No unreadable files."}
          </Notice>
        </div>
      )}
      <QueryView query={health}>
        {(h) => (
          <div className="space-y-4">
            <TerminalsTable />
            <SourceCharts />
            <div className="grid items-stretch gap-4 md:grid-cols-2 2xl:grid-cols-3">
              <ServicesCard health={h} className="md:max-2xl:col-span-2" />
              <HostHealth />
              <BackupsCard />
            </div>
            {h.schema_revision !== h.schema_head && <Notice tone="warn" title="Database schema is not at head"><TN text="Run {cmd}." nodes={{ cmd: <code>uv run maq-api db upgrade</code> }} /></Notice>}
            {h.restart_required && (
              <Notice tone="warn" title="Restart the API to run the checked-out code">
                <TN text="The API runs commit {running}, but the checkout is now at {checkout}." nodes={{ running: <code>{h.build?.short_commit}</code>, checkout: <code>{h.checkout_commit}</code> }} />
              </Notice>
            )}
            <div className="grid gap-4 2xl:grid-cols-12"><EventsCard className="2xl:col-span-8" /></div>
            <PaperExecutions />
            <div className="grid gap-4 2xl:grid-cols-12"><ReleaseCard health={h} className="2xl:col-span-4" /></div>
            <TechDetails lazy summary="Diagnostics, backups in detail and logs"><div className="space-y-4">
            <div className="flex justify-end">{reread}</div>
            <BackupRecovery />
            <TerminalsCard />
            <ConnectionMap health={h} />
            <BinanceHealth />
            <Grid className="lg:grid-cols-2">
              <GatewayDiagnosticsCard />
              <ProvidersCard />
            </Grid>
            <Grid>
              <Card title="AI provider configuration" subtitle="Configuration only (CLI on PATH / key variable set); key values are never shown" padded={false}>
                <DataTable
                  rows={h.providers}
                  rowKey={(p) => p.agent_id}
                  columns={[
                    { key: "agent", header: "Agent", cell: (p) => <span className="font-mono text-xs">{p.agent_id}</span> },
                    { key: "provider", header: "Provider", cell: (p) => p.provider },
                    { key: "enabled", header: "Enabled", cell: (p) => <Badge tone={p.enabled ? "ok" : "neutral"}>{p.enabled ? "YES" : "NO"}</Badge> },
                    { key: "configured", header: "Configured", cell: (p) => <Badge tone={p.configured ? "ok" : "warn"}>{p.configured ? "READY" : "MISSING"}</Badge> },
                    { key: "detail", header: "Detail", cell: (p) => <span className="text-xs">{p.detail ? st(p.detail, p.detail_msg) : DASH}</span> },
                  ]}
                />
              </Card>
            </Grid>
            <Card title="Recent errors" padded={false}>
              <QueryView query={errors}>{(rows) => <ActivityTable events={[...h.recent_errors, ...rows.filter((r) => !h.recent_errors.some((e) => e.id === r.id))].slice(0, 25)} />}</QueryView>
            </Card>
            <SyncCard health={h} />
            <EngineLog />
            </div></TechDetails>
          </div>
        )}
      </QueryView>
    </>
  );
}

/** logs/events.db of the engine pipeline, read only. */
function EngineLog() {
  const engine = useEngineEvents();
  return (
        <Card title="Engine event log" subtitle="logs/events.db — hash-chained, read-only here (verify with `uv run maq audit verify`)" padded={false}>
          <QueryView query={engine}>
            {(log) =>
              log.available ? (
                <DataTable
                  rows={log.items}
                  rowKey={(e) => String(e.seq)}
                  dense
                  columns={[
                    { key: "seq", header: "#", cell: (e) => <span className="num">{e.seq}</span> },
                    { key: "ts", header: "Time", cell: (e) => <Timestamp iso={e.ts} /> },
                    { key: "kind", header: "Kind", cell: (e) => <span className="font-mono text-xs">{e.kind}</span> },
                    { key: "hash", header: "Hash", cell: (e) => <span className="font-mono text-[11px] text-ink-3">{e.hash.slice(0, 16)}…</span> },
                  ]}
                />
              ) : (
                <EmptyState title="No engine event log yet"><T>Created by the engine pipeline (maq-engine) when it first records an event.</T></EmptyState>
              )
            }
          </QueryView>
        </Card>
  );
}

function ActivityTable({ events }: { events: EventView[] }) {
  const st = useServerText();
  return (
    <DataTable rows={events} rowKey={(e) => String(e.id)} dense empty={<EmptyState title="No events yet" />} columns={[
      { key: "ts", header: "When", cell: (e) => <Timestamp iso={e.ts} /> },
      { key: "severity", header: "Severity", cell: (e) => <StatusPill state={e.severity} /> },
      { key: "category", header: "Category", cell: (e) => <Badge tone="neutral">{e.category}</Badge> },
      { key: "message", header: "Message", wrap: true, cell: (e) => <span className="text-ink">{st(e.message)}</span> },
      { key: "source", header: "Source", cell: (e) => <span className="font-mono text-xs text-ink-3">{e.source}</span> },
    ]} />
  );
}

const text = (e: EventView) => `${e.message} ${e.source} ${e.category}`;
function EventsCard({ className }: { className?: string }) {
  const t = useT();
  const st = useServerText();
  const [category, setCategory] = useState("");
  const events = useEvents({ category: category || undefined, limit: 100 });
  return (
    <Card title="System events" padded={false} className={className}>
      <QueryView query={events}>{(rows) => (
        <ToolTable id="system-events" rows={rows} rowKey={(e) => String(e.id)} pageSize={6} search={text} empty={<EmptyState title="No events yet" />}
          chips={[{ id: "all", label: "All", match: () => true }, { id: "error", label: "Errors", match: (e) => e.severity === "error" || e.severity === "critical" }, { id: "warning", label: "Warnings", match: (e) => e.severity === "warning" }]}
          tools={
            <select aria-label={t("Event category")} value={category} onChange={(e) => setCategory(e.target.value)} className="h-8 rounded-lg border border-field bg-surface-2 px-2 text-xs">
              {CATEGORIES.map((c) => <option key={c} value={c}>{t(c ? titleCase(c) : "All categories")}</option>)}
            </select>
          }
          columns={[
            { key: "ts", header: "UTC", cell: (e) => <span className="num">{closedAt(e.ts)}</span> },
            { key: "severity", header: "Severity", cell: (e) => <Badge tone={e.severity === "error" || e.severity === "critical" ? "bad" : e.severity === "warning" ? "warn" : "neutral"}>{t(titleCase(e.severity))}</Badge> },
            { key: "source", header: "Source", cell: (e) => <span className="font-mono text-xs text-ink-3">{e.source}</span> },
            { key: "message", header: "Message", wrap: true, cell: (e) => <span className="text-ink">{st(e.message)}</span> },
          ]} />
      )}</QueryView>
    </Card>
  );
}

function Hop({ title, state, detail }: { title: string; state: "ok" | "bad" | "warn" | "unknown"; detail: string }) {
  const Icon = state === "ok" ? CheckCircle2 : state === "unknown" ? CircleDashed : XCircle;
  const t = useT();
  const color = { ok: "text-emerald-500", bad: "text-rose-500", warn: "text-amber-500", unknown: "text-ink-3" }[state];
  return (
    <div className="min-w-0 flex-1 rounded-lg border border-line bg-surface-2 p-3">
      <div className="flex items-center gap-1.5 text-sm font-medium text-ink"><Icon className={cx("size-4 shrink-0", color)} aria-hidden />{t(title)}</div>
      <div className="mt-1 text-[11px] text-ink-3 [overflow-wrap:anywhere]">{detail}</div>
    </div>
  );
}

function hopFor(broker: BrokerView | undefined): { gateway: Parameters<typeof Hop>[0]["state"]; terminal: Parameters<typeof Hop>[0]["state"] } {
  if (!broker || broker.state === "not_configured") return { gateway: "unknown", terminal: "unknown" };
  const gateway = broker.gateway_reachable ? (broker.state === "error" ? "warn" : "ok") : broker.gateway_reachable === false ? "bad" : "unknown";
  const terminal = broker.terminal_connected === true ? "ok" : broker.terminal_connected === false ? "bad" : "unknown";
  return { gateway, terminal };
}

const TOPOLOGY_LABEL: Record<RuntimeView["topology"]["kind"], string> = {
  single_host: "Everything on one machine",
  split: "Backend and gateway on different machines",
  backend_only: "Backend only (no MT5 gateway configured)",
  unknown: "Location of the gateway unknown",
};

function where(node: TopologyNode | undefined, st: (text: string) => string = (x) => x): string {
  if (!node) return "";
  return [node.platform, node.location ? st(node.location) : null, node.address].filter(Boolean).join(" · ");
}

/** The deployment as the API detected it (not a fixed diagram). */
function ConnectionMap({ health }: { health: Health }) {
  const broker = useBroker().data;
  const runtime = useRuntime().data;
  const hops = hopFor(broker);
  const db = health.components.find((c) => c.name === "database");
  const nodes = Object.fromEntries((runtime?.topology.nodes ?? []).map((n) => [n.role, n])) as Partial<Record<TopologyNode["role"], TopologyNode>>;
  const topology = runtime?.topology;
  const t = useT();
  const st = useServerText();
  const ping = broker?.terminal_ping_ms ? ` · ${t("ping {ms} ms", { ms: broker.terminal_ping_ms.toFixed(0) })}` : "";
  return (
    <Card
      title="Connection map"
      subtitle={topology ? `${t(TOPOLOGY_LABEL[topology.kind])}${topology.gateway_link ? ` · ${t("link: {link}", { link: topology.gateway_link })}` : ""}${topology.override ? ` ${t("(set by MAQ_DEPLOYMENT_TOPOLOGY)")}` : ""}` : "Detecting the deployment…"}
    >
      <div className="flex flex-col items-stretch gap-2 md:flex-row md:items-center">
        <Hop title="MT5 terminal" state={hops.terminal}
          detail={`${broker?.terminal_connected === true ? `${t("connected to the trade server")}${ping}` : t(broker?.terminal_connected === false ? "not connected to the trade server" : "unknown")}${nodes.mt5_terminal?.platform ? ` · ${nodes.mt5_terminal.platform}` : ""}`} />
        <ArrowRight className="hidden size-4 shrink-0 text-ink-3 md:block" aria-hidden />
        <Hop title="MT5 gateway" state={hops.gateway}
          detail={broker ? `${t(`${broker.state.replace("_", " ")}@mt5`)}${broker.gateway_version ? ` · v${broker.gateway_version}` : ""}${where(nodes.gateway) ? ` · ${where(nodes.gateway, st)}` : ""}` : "…"} />
        <ArrowRight className="hidden size-4 shrink-0 text-ink-3 md:block" aria-hidden />
        <Hop title="Backend API" state={health.status === "down" ? "bad" : health.status === "degraded" ? "warn" : "ok"}
          detail={`maq-api ${health.build?.build ?? health.version} · ${db?.detail ?? t("database")} ${db?.latency_ms ? `${db.latency_ms.toFixed(0)} ms` : ""}${where(nodes.backend) ? ` · ${where(nodes.backend, st)}` : ""}`} />
        <ArrowRight className="hidden size-4 shrink-0 text-ink-3 md:block" aria-hidden />
        <Hop title="Dashboard" state="ok" detail={`${t("this browser")} · ${nodes.dashboard?.location ? st(nodes.dashboard.location) : t("read-only towards brokers")}`} />
      </div>
      <BinanceHops health={health} />
      {topology?.warnings.map((w) => <p key={w} className="mt-2 text-[11px] text-amber-500">{st(w)}</p>)}
      <p className="mt-2 text-[11px] text-ink-3"><T>The gateway token stays on the backend; the browser only talks to the API. All API times are UTC.</T></p>
    </Card>
  );
}

export function GatewayDiagnosticsCard() {
  const t = useT();
  const st = useServerText();
  const report = useQuery({ queryKey: ["gateway-diagnostics"], queryFn: api.gatewayDiagnostics, enabled: false, retry: false });
  return (
    <Card title="Gateway diagnostics" subtitle="Step-by-step check of the backend → gateway link (read-only requests)"
      actions={<Button onClick={() => void report.refetch()} disabled={report.isFetching}>{report.isFetching ? "Checking…" : "Run diagnostics"}</Button>}>
      {report.data ? (
        <ol className="space-y-2 text-sm" aria-label={t("Gateway diagnostic steps")}>
          {report.data.steps.map((step) => (
            <li key={step.name} className="flex gap-2">
              {step.ok === true ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-500" aria-hidden /> : step.ok === false ? <XCircle className="mt-0.5 size-4 shrink-0 text-rose-500" aria-hidden /> : <CircleDashed className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden />}
              <div className="min-w-0">
                <div className="font-medium text-ink">{t(titleCase(step.name))} {step.latency_ms !== null && <span className="num text-xs text-ink-3">{formatLatency(step.latency_ms)}</span>}</div>
                <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{st(step.detail)}</div>
              </div>
            </li>
          ))}
          <li className="pt-1 text-xs"><Badge tone={report.data.passed ? "ok" : "bad"}>{report.data.passed ? "ALL CHECKS PASSED" : "CHECK FAILED"}</Badge> <span className="text-ink-3"><Timestamp iso={report.data.ran_at} /></span></li>
        </ol>
      ) : report.isError ? (
        <Notice tone="bad" title="Diagnostics could not run"><T>The API did not answer.</T></Notice>
      ) : (
        <EmptyState compact title="Not run yet"><T>Runs configuration, endpoint policy, reachability, execution lock, token, terminal, account type and a quote check.</T></EmptyState>
      )}
    </Card>
  );
}

function ProvidersCard() {
  const t = useT();
  const st = useServerText();
  const agents = useAgents();
  const client = useQueryClient();
  const probe = useMutation({ mutationFn: api.probeAgents, onSuccess: () => void client.invalidateQueries() });
  return (
    <Card title="AI provider readiness" subtitle="Free checks only — never a prompt. UNVERIFIED means no free check can prove it."
      actions={<Button onClick={() => probe.mutate()} disabled={probe.isPending}><PlugZap className="size-3.5" aria-hidden />{probe.isPending ? "Checking…" : "Check now"}</Button>}>
      <QueryView query={agents}>
        {(rows) => (
          <ul className="space-y-2 text-sm">
            {rows.map((a) => (
              <li key={a.id} className="flex flex-wrap items-start justify-between gap-2">
                <span className="min-w-0"><span className="text-ink">{a.display_name}</span><span className="block text-[11px] text-ink-3 [overflow-wrap:anywhere]">{a.availability_detail ? st(a.availability_detail) : t("not checked yet")}</span></span>
                <span className="flex flex-wrap items-center gap-1">
                  {a.availability_latency_ms !== null && <span className="num text-[11px] text-ink-3">{formatLatency(a.availability_latency_ms)}</span>}
                  {(["installed", "authenticated", "reachable", "model_accessible"] as const).map((k) => (
                    <span key={k} className="inline-flex items-center gap-0.5 text-[10px] text-ink-3" title={a.readiness?.[k]?.detail ? st(a.readiness[k]!.detail) : undefined}>
                      {{ installed: "inst", authenticated: "auth", reachable: "net", model_accessible: "model" }[k]}
                      <ReadinessPill state={a.readiness?.[k]?.state} title={a.readiness?.[k]?.detail ? st(a.readiness[k]!.detail) : undefined} />
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        )}
      </QueryView>
    </Card>
  );
}

function SyncCard({ health }: { health: Health }) {
  const t = useT();
  const broker = useBroker().data;
  return (
    <Card title="Data sync and build">
      <KeyValue
        items={[
          ["Last real AI analysis", <Timestamp key="a" iso={health.last_successful_analysis_at} />],
          ["Last simulated analysis", <Timestamp key="sim" iso={health.last_simulated_analysis_at} />],
          ["Last ingest of engine output", <Timestamp key="i" iso={health.last_ingest_at} />],
          ["Last gateway sync", <Timestamp key="g" iso={broker?.last_ok_at} />],
          ["Gateway failures in a row", broker ? String(broker.consecutive_failures) : DASH],
          ["Next gateway retry", <Timestamp key="n" iso={broker?.next_retry_at} />],
          ["API started", <Timestamp key="s" iso={health.started_at} relative={false} />],
          ["Commit", <span key="c" className="font-mono text-xs [overflow-wrap:anywhere]">{health.build?.commit ? `${health.build.branch ?? t("detached")} · ${health.build.short_commit}${health.build.dirty ? ` · ${t("modified")}` : ""} (${health.build.source})` : t("commit UNKNOWN (no git metadata)")}</span>],
          ["Database", `${health.database} · ${t("schema {revision} (head {head})", { revision: health.schema_revision ?? "?", head: health.schema_head ?? "?" })}`],
        ]}
      />
    </Card>
  );
}

/** Phase 3.4: the Binance public market-data feed; says so when the server has it off. */
function BinanceHealth() {
  const health = useCryptoHealth(10_000);
  if (!health.data) return null;
  if (!health.data.enabled) {
    return <Notice tone="info" title="The Binance feed is off"><T>Crypto prices appear here once the operator enables the Binance public market-data feed on the server (MAQ_BINANCE_ENABLED=1). It needs no key and cannot place orders.</T></Notice>;
  }
  return <FeedCard health={health.data} />;
}

function binanceHop(feed: CryptoHealth | undefined): Parameters<typeof Hop>[0]["state"] {
  if (!feed || !feed.enabled) return "unknown";
  return feed.state === "connected" ? "ok" : feed.state === "stale" || feed.state === "disconnected" ? "warn" : "bad";
}

/** Crypto plan: the second, separate path (Binance public data → the crypto engine). */
function BinanceHops({ health }: { health: Health }) {
  const feed = useCryptoHealth(10_000).data;
  const halted = feed?.halt?.halted;
  const t = useT();
  const detail = !feed ? "…" : !feed.enabled ? t("feed off on the server") : [
    feed.state.replace("_", " "),
    feed.host,
    feed.latency_ms !== null ? `${feed.latency_ms.toFixed(0)} ms` : null,
    feed.clock_skew_ms !== null ? t("clock {ms} ms", { ms: feed.clock_skew_ms }) : null,
  ].filter(Boolean).join(" · ");
  return (
    <div className="mt-2 flex flex-col items-stretch gap-2 md:flex-row md:items-center">
      <Hop title="Binance public API" state={binanceHop(feed)} detail={detail} />
      <ArrowRight className="hidden size-4 shrink-0 text-ink-3 md:block" aria-hidden />
      <Hop title="Crypto engine" state={!feed?.enabled ? "unknown" : halted ? "warn" : health.status === "down" ? "bad" : "ok"}
        detail={!feed?.enabled ? t("off") : halted ? t("stopped by its kill switch (MT5 not affected)") : t("running · {symbols} · PAPER only, no key, no orders", { symbols: feed.symbols.join(", ") })} />
    </div>
  );
}
