import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { HostLevel } from "../api/types";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { Badge, Card, DataTable, Timestamp } from "./ui";

// AQ #14: the host timer's real health check report, read through an authenticated read-only route.
const LEVEL: Record<HostLevel, { label: string; tone: Tone }> = {
  ok: { label: "OK", tone: "ok" },
  warn: { label: "Warning", tone: "warn" },
  crit: { label: "Critical", tone: "bad" },
};
const NAMES: Record<string, string> = {
  containers: "Containers",
  postgres: "PostgreSQL",
  readiness: "API readiness",
  backup: "Backups",
  disk: "Disk",
  memory: "Memory",
  app_errors: "API errors",
  gateway_data: "Market data (gateway)",
  scheduler: "AI scheduler",
  sandbox_image: "Sandbox image",
  worker: "Research worker",
  scalping: "Scalping Experimental PAPER",
  terminals: "MT5 terminals",
};

export function HostHealth() {
  const t = useT();
  const refresh = useRefresh();
  const query = useQuery({ queryKey: ["host-health"], queryFn: api.hostHealth, refetchInterval: refresh });
  const view = query.isError ? undefined : query.data;
  const overall = view?.available && view.status ? LEVEL[view.status] : undefined;
  return (
    <section aria-label={t("Host health checks")} className="mb-4">
      <Card
        title="Host health checks"
        subtitle={view?.generated_at ? <>{t("Last check")} <Timestamp iso={view.generated_at} /></> : undefined}
        actions={
          !view ? <Badge tone="warn">{t("Unavailable")}</Badge>
            : !view.configured ? <Badge tone="neutral">{t("Not configured")}</Badge>
            : !view.available ? <Badge tone="warn">{t("Unavailable")}</Badge>
            : view.stale ? <Badge tone="warn">{t("Stale")}</Badge>
            : overall ? <Badge tone={overall.tone}>{t(overall.label)}</Badge> : null
        }
        padded={false}
      >
        <DataTable
          rows={view?.available ? view.checks : []}
          rowKey={(c) => c.name}
          empty={<div className="p-4 text-sm text-ink-3">{t(view && !view.configured ? "The host health report is not connected." : "No host health report is available.")}</div>}
          columns={[
            { key: "name", header: "Check", cell: (c) => t(NAMES[c.name] ?? c.name) },
            { key: "status", header: "Status", cell: (c) => <Badge tone={LEVEL[c.status].tone}>{t(LEVEL[c.status].label)}</Badge> },
            { key: "detail", header: "Detail", cell: (c) => <span className="text-ink-2">{c.detail}</span> },
          ]}
        />
      </Card>
    </section>
  );
}
