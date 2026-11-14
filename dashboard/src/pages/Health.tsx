import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client";
import { useEngineEvents, useEvents, useHealth } from "../api/hooks";
import {
  Badge,
  Card,
  DataTable,
  EmptyState,
  Grid,
  KeyValue,
  Notice,
  PageHeader,
  QueryView,
  Stat,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatDuration, formatLatency, titleCase } from "../lib/format";
import { ActivityTable } from "./Overview";

const CATEGORIES = ["", "safety", "kill_switch", "broker", "ingest", "analysis", "system", "config"];

export function HealthPage() {
  const health = useHealth();
  const [category, setCategory] = useState("");
  const events = useEvents({ category: category || undefined, limit: 100 });
  const errors = useEvents({ severity: "error", limit: 25 });
  const engine = useEngineEvents();
  const client = useQueryClient();
  const ingest = useMutation({ mutationFn: api.ingest, onSuccess: () => void client.invalidateQueries() });
  return (
    <>
      <PageHeader
        title="System Health"
        description="Backend, database, MT5 gateway and AI provider configuration, with the service event log."
        actions={
          <button
            type="button"
            onClick={() => ingest.mutate()}
            disabled={ingest.isPending}
            title="Re-read logs/cycles and the paper state now (local files only; no AI call, no MT5)"
            className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-2 hover:bg-surface-2 disabled:opacity-50"
          >
            <RefreshCw className="size-3.5" aria-hidden /> Re-read engine output
          </button>
        }
      />
      {ingest.data && (
        <div className="mb-4">
          <Notice tone="info" title={`Read ${ingest.data.cycles_scanned} cycle file(s), ${ingest.data.cycles_ingested} new`}>
            {ingest.data.cycles_failed ? `${ingest.data.cycles_failed} file(s) could not be read.` : "No unreadable files."}
          </Notice>
        </div>
      )}
      <QueryView query={health}>
        {(h) => (
          <div className="space-y-4">
            <Grid className="grid-cols-2 md:grid-cols-4">
              <Card><Stat label="Overall" value={<StatusPill state={h.status} />} hint={`up ${formatDuration(h.uptime_seconds)}`} /></Card>
              <Card><Stat label="Version" value={<span className="font-mono text-base">{h.version}</span>} hint={h.git_commit ? `commit ${h.git_commit}` : "commit unknown"} /></Card>
              <Card><Stat label="Last successful analysis" value={<Timestamp iso={h.last_successful_analysis_at} />} hint="from recorded cycles" /></Card>
              <Card><Stat label="Database" value={h.database} hint={`schema ${h.schema_revision ?? "?"} (head ${h.schema_head ?? "?"})`} /></Card>
            </Grid>
            {h.schema_revision !== h.schema_head && <Notice tone="warn" title="Database schema is not at head">Run <code>uv run maq-api db upgrade</code>.</Notice>}
            <Grid className="lg:grid-cols-2">
              <Card title="Components" padded={false}>
                <DataTable
                  rows={h.components}
                  rowKey={(c) => c.name}
                  columns={[
                    { key: "name", header: "Component", cell: (c) => <span className="font-medium text-ink">{titleCase(c.name)}</span> },
                    { key: "state", header: "State", cell: (c) => <StatusPill state={c.state} /> },
                    { key: "latency", header: "Latency", align: "right", cell: (c) => <span className="num">{formatLatency(c.latency_ms)}</span> },
                    { key: "detail", header: "Detail", cell: (c) => <span className="text-xs">{c.detail ?? DASH}</span> },
                    { key: "checked", header: "Checked", cell: (c) => <Timestamp iso={c.checked_at} /> },
                  ]}
                />
              </Card>
              <Card title="AI provider configuration" subtitle="Checked without calling any provider; key values are never shown" padded={false}>
                <DataTable
                  rows={h.providers}
                  rowKey={(p) => p.agent_id}
                  columns={[
                    { key: "agent", header: "Agent", cell: (p) => <span className="font-mono text-xs">{p.agent_id}</span> },
                    { key: "provider", header: "Provider", cell: (p) => p.provider },
                    { key: "enabled", header: "Enabled", cell: (p) => <Badge tone={p.enabled ? "ok" : "neutral"}>{p.enabled ? "YES" : "NO"}</Badge> },
                    { key: "configured", header: "Configured", cell: (p) => <Badge tone={p.configured ? "ok" : "warn"}>{p.configured ? "READY" : "MISSING"}</Badge> },
                    { key: "detail", header: "Detail", cell: (p) => <span className="text-xs">{p.detail ?? DASH}</span> },
                  ]}
                />
              </Card>
            </Grid>
            <Card title="Recent errors" padded={false}>
              <QueryView query={errors}>{(rows) => <ActivityTable events={[...h.recent_errors, ...rows.filter((r) => !h.recent_errors.some((e) => e.id === r.id))].slice(0, 25)} />}</QueryView>
            </Card>
            <Card title="Background jobs">
              <KeyValue items={[["Last ingest of engine output", <Timestamp key="i" iso={h.last_ingest_at} />], ["API started", <Timestamp key="s" iso={h.started_at} relative={false} />]]} />
            </Card>
          </div>
        )}
      </QueryView>
      <div className="mt-4 space-y-4">
        <Card
          title="Service events"
          padded={false}
          actions={
            <select aria-label="Event category" value={category} onChange={(e) => setCategory(e.target.value)} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs">
              {CATEGORIES.map((c) => <option key={c} value={c}>{c ? titleCase(c) : "All categories"}</option>)}
            </select>
          }
        >
          <QueryView query={events}>{(rows) => <ActivityTable events={rows} />}</QueryView>
        </Card>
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
                <EmptyState title="No engine event log yet">Created by the engine pipeline (maq-engine) when it first records an event.</EmptyState>
              )
            }
          </QueryView>
        </Card>
      </div>
    </>
  );
}
