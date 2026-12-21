import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { BackupStatus, CleanupStatus } from "../api/types";
import { DASH, formatDuration } from "../lib/format";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { Badge, Card, cx, DataTable, KeyValue, Timestamp } from "./ui";

const statusLabels: Record<BackupStatus | CleanupStatus, { label: string; tone: Tone }> = {
  SUCCESS: { label: "Succeeded", tone: "ok" },
  NOTHING_TO_DELETE: { label: "Nothing to delete", tone: "ok" },
  RUNNING: { label: "Running", tone: "info" },
  FAILED: { label: "Failed", tone: "bad" },
  STALE: { label: "Stale", tone: "warn" },
  SKIPPED: { label: "Skipped", tone: "neutral" },
  NEVER_RUN: { label: "Never run", tone: "neutral" },
  UNKNOWN: { label: "Unknown", tone: "warn" },
};
const reasons: Record<string, string> = {
  preflight: "Backup prerequisites or capacity check failed",
  "image-inventory": "Installed images could not be verified",
  "database-dump": "PostgreSQL backup failed",
  "state-snapshot": "Application state snapshot failed",
  configuration: "Configuration archive failed",
  verification: "Backup verification failed",
  publication: "Backup publication failed",
  "backup-failed": "Cleanup skipped after backup failure",
  "preview-only": "Cleanup preview only",
  retention: "Retention cleanup failed",
  "metadata-stale": "Run status could not be confirmed",
};

function State({ status }: { status: BackupStatus | CleanupStatus }) {
  const t = useT();
  const { label, tone } = statusLabels[status];
  return <Badge tone={tone}>{t(label)}</Badge>;
}

function bytes(value: number | null | undefined) {
  return value == null ? DASH : `${(value / 1024 ** 2).toFixed(1)} MiB`;
}

export function BackupRecovery() {
  const t = useT();
  const refresh = useRefresh();
  const query = useQuery({ queryKey: ["backup-status"], queryFn: api.backupStatus, refetchInterval: refresh });
  const data = query.isError ? undefined : query.data;
  const backup = data?.backup;
  const cleanup = data?.cleanup;
  const reason = (value: string | null | undefined) => value && reasons[value] ? t(reasons[value]) : DASH;
  const duration = (value: number | null | undefined) => value == null ? DASH : formatDuration(value);
  const time = (value: string | null | undefined) => <Timestamp iso={value} relative={false} />;

  return (
    <div>
      <Card title="Backup & Recovery" subtitle="Verified local backups; copies outside the server are not part of it">
        {data && data.history.length > 0 && (
          <div className="mb-4 flex gap-1" role="img" aria-label={t("The last {n} backups: {ok} succeeded", { n: data.history.length, ok: data.history.filter((r) => r.status === "SUCCESS").length })}>
            {[...data.history].reverse().map((row, i) => (
              <span key={row.attempted_at ?? i} title={`${row.attempted_at ?? ""} · ${t(statusLabels[row.status].label)}`}
                className={cx("h-8 flex-1 rounded", row.status === "SUCCESS" ? "bg-emerald-500/60" : row.status === "FAILED" ? "bg-rose-500/80" : "bg-field")} />
            ))}
          </div>
        )}
        <div className="grid gap-4 md:grid-cols-2">
          <KeyValue items={[
            ["Backup health", <State status={backup?.status ?? "UNKNOWN"} />],
            ["Backup type", data?.backup_type ? t("Full application") : DASH],
            ["Backup destination", data?.location ? t("Local storage") : DASH],
            ["Last backup attempt", time(backup?.attempted_at)],
            ["Last successful backup", time(backup?.succeeded_at)],
            ["Backup duration", duration(backup?.duration_seconds)],
            ["Backup size", bytes(backup?.size_bytes)],
            ["Integrity verification", backup?.integrity ? t(backup.integrity === "VERIFIED" ? "Verified" : "Failed") : DASH],
            ["Encryption", backup?.encrypted ? "AGE" : DASH],
            ["Backup failure reason", reason(backup?.reason)],
            ["Next scheduled backup", time(data?.next_at)],
          ]} />
          <KeyValue items={[
            ["Cleanup result", <State status={cleanup?.status ?? "UNKNOWN"} />],
            ["Last cleanup attempt", time(cleanup?.attempted_at)],
            ["Last successful cleanup", time(cleanup?.succeeded_at)],
            ["Cleanup detail", reason(cleanup?.reason)],
            ["Expired sets removed", cleanup?.removed_sets ?? DASH],
            ["Storage reclaimed", bytes(cleanup?.reclaimed_bytes)],
            ["Retained verified sets", data?.retained_sets ?? DASH],
            ["Retention", data ? t("{days} days · minimum {sets} verified sets", { days: data.retention_days, sets: data.minimum_verified_sets }) : DASH],
            ["Storage capacity", bytes(data?.capacity_bytes)],
            ["Storage used", bytes(data?.used_bytes)],
          ]} />
        </div>
        {data && data.history.length > 0 && (
          <div className="mt-4">
            <h3 className="mb-2 text-sm font-semibold">{t("Backup history")}</h3>
            <DataTable rows={data.history} rowKey={(row) => row.attempted_at ?? row.status} columns={[
              { key: "at", header: "Attempt", cell: (row) => time(row.attempted_at) },
              { key: "status", header: "Status", cell: (row) => <State status={row.status} /> },
              { key: "duration", header: "Duration", cell: (row) => duration(row.duration_seconds) },
              { key: "size", header: "Size", cell: (row) => bytes(row.size_bytes) },
              { key: "reason", header: "Detail", cell: (row) => reason(row.reason) },
            ]} />
          </div>
        )}
      </Card>
    </div>
  );
}
