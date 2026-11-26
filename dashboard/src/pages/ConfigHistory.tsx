// Settings → Configuration history (v03.5.0): every versioned configuration document (AI model
// registry, prompts, AI profiles, the live profile selection). Versions never change: a rollback
// writes a NEW version with the old content (validated against today's rules) and applies it.

import { useEffect, useState } from "react";
import { aiRegistry } from "../api/client";
import { useConfigDiff, useConfigHistory, useConfigKinds } from "../api/hooks";
import type { ConfigDiffChange, ConfigKindsView, ConfigVersionStatus, ConfigVersionView } from "../api/types";
import { SettingsTabs } from "../components/kit";
import { useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, PageHeader, QueryView, Timestamp, cx, type Column } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";
import type { Tone } from "../lib/status";

const STATUS: Record<ConfigVersionStatus, { tone: Tone; label: string }> = {
  active: { tone: "ok", label: "APPLIED" },
  pending: { tone: "warn", label: "PENDING" },
  superseded: { tone: "neutral", label: "SUPERSEDED" },
  published: { tone: "info", label: "PUBLISHED" },
  discarded: { tone: "neutral", label: "DISCARDED" },
};
const KIND_LABEL: Record<string, string> = {
  ai_model: "AI model", ai_prompt: "Prompt", ai_profile: "AI profile", ai_profile_selection: "Live AI profile",
};
const INVALIDATE = [["config-versions"], ["ai-models"], ["ai-profiles"]];
type Doc = { kind: string; mode: "single" | "library"; key: string; versions: number; active: number | null; pending: number[]; updated: string | null };

export function ConfigHistoryPage() {
  const kinds = useConfigKinds();
  const reauth = useReauth(useWindowOpen(kinds.data?.reauth_expires_at ?? null), INVALIDATE);
  return (
    <>
      <PageHeader title="Configuration history" description="Every version of the AI configuration: who saved it, when, what changed. Rollback writes a new version." />
      <SettingsTabs />
      <QueryView query={kinds}>{(data) => <HistoryBody data={data} ask={reauth.ask} />}</QueryView>
      {reauth.dialog}
    </>
  );
}

function HistoryBody({ data, ask }: { data: ConfigKindsView; ask: Ask }) {
  const t = useT();
  const docs: Doc[] = data.kinds.flatMap((k) => k.documents.map((d) => ({
    kind: k.kind, mode: k.mode, key: d.key, versions: d.versions, active: d.active_version, pending: d.pending_versions, updated: d.updated_at,
  })));
  const [selected, setSelected] = useState<Doc | null>(null);
  const [filter, setFilter] = useState("");
  const rows = docs.filter((d) => !filter || d.kind === filter);
  const columns: Column<Doc>[] = [
    { key: "kind", header: "Kind", cell: (d) => t(KIND_LABEL[d.kind] ?? d.kind) },
    { key: "key", header: "Document", cell: (d) => <span className="font-mono text-xs">{d.key}</span> },
    { key: "versions", header: "Versions", align: "right", cell: (d) => <span className="num">{d.versions}</span> },
    { key: "active", header: "Applied", align: "right", cell: (d) => d.mode === "library" ? <span className="text-xs text-ink-3" title={t("all published")}>{t("all@published")}</span> : <span className="num">{d.active !== null ? `v${d.active}` : DASH}</span> },
    { key: "pending", header: "Pending", align: "right", cell: (d) => d.pending.length ? <Badge tone="warn">{t("{n} PENDING", { n: d.pending.length })}</Badge> : <span className="text-ink-3">{DASH}</span> },
    { key: "updated", header: "Last change", hideBelow: "md", cell: (d) => <Timestamp iso={d.updated} /> },
  ];
  return (
    <div className="grid gap-4 2xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <Card title="Documents" padded={false} actions={
        <select aria-label={t("Kind")} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">{t("All kinds")}</option>
          {data.kinds.map((k) => <option key={k.kind} value={k.kind}>{t(KIND_LABEL[k.kind] ?? k.kind)}</option>)}
        </select>
      }>
        <DataTable rows={rows} columns={columns} rowKey={(d) => `${d.kind}/${d.key}`} dense sticky onRowClick={setSelected}
          selected={selected ? `${selected.kind}/${selected.key}` : null}
          empty={<EmptyState title="No configuration version yet" compact />} />
      </Card>
      {selected ? <DocumentHistory doc={selected} ask={ask} /> : (
        <Card title="Versions"><EmptyState title="Select a document" compact>{t("Choose a row to see its versions and compare two of them.")}</EmptyState></Card>
      )}
    </div>
  );
}

function DocumentHistory({ doc, ask }: { doc: Doc; ask: Ask }) {
  const t = useT();
  const history = useConfigHistory(doc.kind, doc.key);
  const [a, setA] = useState<number | null>(null);
  const [b, setB] = useState<number | null>(null);
  const versions = history.data?.versions ?? [];
  useEffect(() => {
    // default comparison: the latest version against the one before it
    setA(versions[1]?.version ?? null);
    setB(versions[0]?.version ?? null);
  }, [doc.kind, doc.key, versions.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const confirmNeeded = doc.kind === "ai_profile_selection";
  const activate = (v: ConfigVersionView) => ask({
    title: "Apply pending version", confirmLabel: "Apply", danger: confirmNeeded,
    detail: t("{kind} {key} v{v} becomes the applied version; the current one is kept as superseded.", { kind: t(KIND_LABEL[doc.kind] ?? doc.kind), key: doc.key, v: v.version }),
    run: (r) => aiRegistry.activateVersion(doc.kind, doc.key, v.version, r),
  });
  const discard = (v: ConfigVersionView) => ask({
    title: "Discard pending version", confirmLabel: "Discard",
    detail: t("v{v} is closed without being applied. It stays in the history.", { v: v.version }),
    run: (r) => aiRegistry.discardVersion(doc.kind, doc.key, v.version, r),
  });
  const rollback = (v: ConfigVersionView) => ask({
    title: "Roll back", confirmLabel: "Roll back", danger: true,
    detail: t("A new version with the content of v{v} is written and applied (checked against today's rules). {extra}", {
      v: v.version, extra: confirmNeeded ? t("This changes the live analysis profile.") : "",
    }),
    run: (r) => aiRegistry.rollback(doc.kind, doc.key, v.version, r),
  });
  const columns: Column<ConfigVersionView>[] = [
    { key: "pick", header: "Compare", cell: (v) => (
      <span className="flex gap-2 text-xs">
        <label className="flex items-center gap-1"><input type="radio" name="diff-a" checked={a === v.version} onChange={() => setA(v.version)} />{t("from")}</label>
        <label className="flex items-center gap-1"><input type="radio" name="diff-b" checked={b === v.version} onChange={() => setB(v.version)} />{t("to")}</label>
      </span>
    ) },
    { key: "version", header: "Version", align: "right", cell: (v) => <span className="num">v{v.version}</span> },
    { key: "status", header: "Status", cell: (v) => <Badge tone={STATUS[v.status].tone}>{t(STATUS[v.status].label)}</Badge> },
    { key: "by", header: "By", hideBelow: "md", cell: (v) => <span className="font-mono text-[11px]">{v.created_by ? v.created_by.slice(0, 8) : t("system import")}</span> },
    { key: "at", header: "Saved", cell: (v) => <Timestamp iso={v.created_at} /> },
    { key: "note", header: "Note", wrap: true, cell: (v) => <span className="text-xs">{v.note ?? DASH}</span> },
    { key: "sha", header: "SHA-256", hideBelow: "lg", cell: (v) => <span className="font-mono text-[11px] text-ink-3">{v.sha256.slice(0, 12)}</span> },
    { key: "actions", header: "", align: "right", cell: (v) => (
      <div className="flex justify-end gap-1.5">
        {v.status === "pending" && doc.mode === "single" && <><Button tone="primary" onClick={() => activate(v)}><T>Apply</T></Button><Button onClick={() => discard(v)}><T>Discard</T></Button></>}
        {v.status === "superseded" && <Button onClick={() => rollback(v)}><T>Roll back to this</T></Button>}
      </div>
    ) },
  ];
  return (
    <div className="space-y-4">
      <Card title={t("{kind} · {key}", { kind: t(KIND_LABEL[doc.kind] ?? doc.kind), key: doc.key })} padded={false}
        subtitle={doc.mode === "library" ? "Every version stays usable; profiles refer to a version number." : "One applied version at a time; pending versions take effect only when applied."}>
        <QueryView query={history}>
          {() => <DataTable rows={versions} columns={columns} rowKey={(v) => String(v.version)} dense sticky />}
        </QueryView>
      </Card>
      <DiffView kind={doc.kind} docKey={doc.key} a={a} b={b} />
    </div>
  );
}

function show(value: unknown): string {
  if (value === null || value === undefined) return DASH;
  return typeof value === "string" ? value : JSON.stringify(value);
}

function DiffView({ kind, docKey, a, b }: { kind: string; docKey: string; a: number | null; b: number | null }) {
  const t = useT();
  const diff = useConfigDiff(kind, docKey, a, b);
  if (a === null || b === null || a === b) {
    return <Card title="Changes"><p className="text-xs text-ink-3">{t("Pick two different versions to compare.")}</p></Card>;
  }
  return (
    <Card title={t("Changes v{a} → v{b}", { a, b })} padded={false}>
      <QueryView query={diff}>
        {(data) => data.changes.length === 0 ? <EmptyState title="The two versions are identical" compact /> : (
          <ul className="divide-y divide-line" aria-label={t("Changes")}>
            {data.changes.map((c) => <DiffRow key={`${c.op}:${c.path}`} change={c} />)}
          </ul>
        )}
      </QueryView>
    </Card>
  );
}

const OP: Record<ConfigDiffChange["op"], { tone: Tone; label: string }> = {
  added: { tone: "ok", label: "ADDED" }, removed: { tone: "bad", label: "REMOVED" }, changed: { tone: "info", label: "CHANGED" },
};

function DiffRow({ change }: { change: ConfigDiffChange }) {
  const t = useT();
  return (
    <li className="px-3 py-2 sm:px-4">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Badge tone={OP[change.op].tone}>{t(OP[change.op].label)}</Badge>
        <span className="font-mono text-ink">{change.path}</span>
      </div>
      {change.lines ? (
        <pre className="mt-1.5 max-h-80 overflow-auto rounded-md border border-line bg-surface-2 p-2 font-mono text-[11px] leading-relaxed" aria-label={t("Line diff")}>
          {change.lines.map((line, i) => (
            <div key={i} className={cx(line.startsWith("+") && !line.startsWith("+++") && "text-emerald-600 dark:text-emerald-400",
              line.startsWith("-") && !line.startsWith("---") && "text-rose-600 dark:text-rose-300", line.startsWith("@@") && "text-ink-3")}>{line || " "}</div>
          ))}
        </pre>
      ) : (
        <div className="mt-1 grid gap-1 font-mono text-[11px] sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] sm:items-start">
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-ink-3 [overflow-wrap:anywhere]">{t("before")}: {show(change.old)}</span>
          <span className="hidden text-ink-3 sm:block" aria-hidden>→</span>
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-ink [overflow-wrap:anywhere]">{t("after")}: {show(change.new)}</span>
        </div>
      )}
    </li>
  );
}
