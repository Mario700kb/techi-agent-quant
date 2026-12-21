import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { HostLevel } from "../api/types";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { Badge, Card, StatusDot, Timestamp } from "./ui";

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
    <section aria-label={t("Host health checks")} className="grid min-w-0">
      <Card
        title="Host resources"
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
        {view?.available ? (
          <ul className="divide-y divide-line">
            {view.checks.map((c) => (
              <li key={c.name} className="grid min-h-11 grid-cols-[auto_auto_minmax(0,1fr)] items-center gap-3 px-4 py-2.5 text-[13px]" title={c.detail}>
                <StatusDot tone={LEVEL[c.status].tone} />
                <span className="font-medium text-ink">{t(NAMES[c.name] ?? c.name)}<span className="sr-only"> · {t(LEVEL[c.status].label)}</span></span>
                <span className="truncate text-right text-xs text-ink-3">{c.detail}</span>
              </li>
            ))}
          </ul>
        ) : <div className="p-4 text-sm text-ink-3">{t(view && !view.configured ? "The host health report is not connected." : "No host health report is available.")}</div>}
      </Card>
    </section>
  );
}
