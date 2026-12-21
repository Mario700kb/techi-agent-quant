// AD-06 Market factor discovery (FS-1, techi-factor-study/1) inside Advanced Tools: the eligible D datasets, the
// frozen catalog and protocol, the trial budget BEFORE anything runs, a manual study (draft -> start), its results by
// factor (class, chronological stability, cost sensitivity, long/short) and a read-only hypothesis draft for a
// promising factor. Nothing here starts a campaign, creates a strategy, promotes or reaches a broker.
import { oneByOne } from "../../api/hooks";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { api, researchApi } from "../../api/client";
import type { FactorClass, FactorRow, FactorStudiesView, FactorStudy } from "../../api/types";
import { FIELD, type Ask } from "../reauth";
import { Badge, Button, Card, DataTable, KeyValue, Notice, QueryView } from "../ui";
import { DASH, formatNumber } from "../../lib/format";
import { T, useT } from "../../lib/i18n";
import type { Tone } from "../../lib/status";

const CLASS_TONE: Record<FactorClass, Tone> = {
  PROMISING_EXPLORATORY: "accent", WEAK: "info", REJECTED: "bad", INCONCLUSIVE: "neutral",
};
const num = (v: number | null | undefined, d = 3) => (v === null || v === undefined || Number.isNaN(v) ? DASH : formatNumber(v, d));
const short = (s: string) => `${s.slice(0, 10)}…`;

export function FactorStudiesPanel({ ask }: { ask: Ask }) {
  const t = useT();
  const view = useQuery({ queryKey: ["factor-studies"], queryFn: api.factorStudies });
  const [open, setOpen] = useState<string | null>(null);
  return (
    <QueryView query={view}>{(v) => (
      <div className="space-y-4">
        <Notice tone="info" title="Exploratory factor screening"><T>{v.notice}</T></Notice>
        <CatalogCard v={v} />
        {v.budget.left > 0 ? <CreateStudy v={v} ask={ask} /> : (
          <Notice tone="neutral" title="FS-1 is complete: its trial budget is spent">
            {t("All {cap} looks of the FS-1 catalog are used. No new FS-1 study can start (the budget is never raised); the studies below stay readable.", { cap: v.budget.cap })}
          </Notice>
        )}
        <Card title="Factor studies">
          {v.studies.length === 0 ? <p className="text-xs text-ink-3"><T>No factor study yet.</T></p> : (
            <DataTable rows={v.studies} rowKey={(r) => r.key ?? r.protocol_sha256} dense onRowClick={(r) => setOpen(r.key)} selected={open}
              columns={[
                { key: "key", header: "Study", cell: (r) => <code>{r.key}</code> },
                { key: "name", header: "Name", cell: (r) => r.name, wrap: true },
                { key: "status", header: "Status", cell: (r) => <Badge tone={r.status === "finished" ? "ok" : "neutral"}>{r.status}</Badge> },
                { key: "looks", header: "N_sel looks", cell: (r) => r.looks, align: "right" },
                { key: "spans", header: "D spans", cell: (r) => r.spans.join(" · "), wrap: true },
                { key: "classes", header: "Promising", cell: (r) => Object.values(r.classes).filter((c) => c === "PROMISING_EXPLORATORY").length, align: "right" },
              ]} />
          )}
        </Card>
        {open && <StudyDetail studyKey={open} ask={ask} />}
      </div>
    )}</QueryView>
  );
}

function CatalogCard({ v }: { v: FactorStudiesView }) {
  const t = useT();
  const b = v.budget;
  return (
    <Card title="FS-1 catalog and trial budget" subtitle={`${v.catalog.catalog} · ${short(v.catalog.catalog_sha256)}`}>
      <KeyValue items={[
        [t("Trial budget (N_sel looks)"), t("{used} of {cap} used · {left} left", { used: b.used, cap: b.cap, left: b.left })],
        [t("Horizons (H1 bars)"), v.catalog.horizons.join(", ")],
        [t("Counting"), b.unit],
        [t("Promising rule"), String(v.catalog.protocol.promising_rule ?? "")],
        [t("Control"), String(v.catalog.protocol.control ?? "")],
      ]} />
      <ul className="mt-3 grid gap-1 text-xs sm:grid-cols-2">
        {v.catalog.factors.map((f) => <li key={f}><code>{f}</code> <span className="text-ink-3">{v.catalog.mechanisms[f]}</span></li>)}
      </ul>
    </Card>
  );
}

function CreateStudy({ v, ask }: { v: FactorStudiesView; ask: Ask }) {
  const t = useT();
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: ({ signal }) => oneByOne(api.researchInputs, signal) });
  const dSets = v.datasets.filter((d) => d.span_class === "D" && d.sha256);
  const profiles = useMemo(() => {
    const out = new Map<string, { base?: string; combined_stress?: string; name: string }>();
    for (const c of inputs.data?.cost_details ?? []) {
      if (!c.profile || !c.scenario) continue;
      const row = out.get(c.profile) ?? { name: c.name ?? c.profile };
      if (c.scenario === "base" || c.scenario === "combined_stress") row[c.scenario] = c.sha256;
      out.set(c.profile, row);
    }
    return [...out.entries()].filter(([, r]) => r.base && r.combined_stress);
  }, [inputs.data]);
  const [name, setName] = useState("FS-1");
  const [profile, setProfile] = useState("");
  const [rows, setRows] = useState([{ dataset: "", start: "", end: "" }, { dataset: "", start: "", end: "" }]);
  const chosen = profiles.find(([k]) => k === profile)?.[1];
  const filled = rows.filter((r) => r.dataset && r.start && r.end);
  const looks = v.catalog.factors.length * v.catalog.horizons.length * filled.length;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!chosen?.base || !chosen.combined_stress) return;
    const spans = filled.map((r) => ({ dataset: r.dataset, costs: { base: chosen.base!, combined_stress: chosen.combined_stress! },
      window: { start: new Date(r.start).toISOString(), end: new Date(r.end).toISOString() } }));
    ask({ title: t("Create factor study (draft)"), confirmLabel: "Create",
      run: (r) => researchApi.createFactorStudy(r, { name, spans }), done: () => setRows(rows.map(() => ({ dataset: "", start: "", end: "" }))) });
  };
  return (
    <Card title="New factor study" subtitle={t("A draft records the frozen protocol and its hash; nothing runs and nothing is counted until you start it.")}>
      <form onSubmit={submit} className="grid gap-2 text-xs">
        <input className={FIELD} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} aria-label={t("Name")} />
        <select className={FIELD} value={profile} onChange={(e) => setProfile(e.target.value)} aria-label={t("Cost profile")}>
          <option value="">{t("Cost profile (base + combined_stress)")}</option>
          {profiles.map(([k, r]) => <option key={k} value={k}>{r.name}</option>)}
        </select>
        {rows.map((r, i) => (
          <div key={i} className="grid gap-2 sm:grid-cols-3">
            <select className={FIELD} value={r.dataset} aria-label={t("D dataset {n}", { n: i + 1 })}
              onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, dataset: e.target.value } : x)))}>
              <option value="">{t("D dataset (optional for the second span)")}</option>
              {dSets.map((d) => <option key={d.sha256!} value={d.sha256!}>{`${d.broker ?? d.source ?? ""} ${(d.timeframe ?? "").replace("PERIOD_", "")} ${(d.first_utc ?? "").slice(0, 10)} → ${(d.last_utc ?? "").slice(0, 10)} · ${(d.spans ?? []).join(",")}`}</option>)}
            </select>
            <input className={FIELD} type="datetime-local" value={r.start} aria-label={t("Window start (UTC)")} onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, start: e.target.value } : x)))} />
            <input className={FIELD} type="datetime-local" value={r.end} aria-label={t("Window end (UTC)")} onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, end: e.target.value } : x)))} />
          </div>
        ))}
        <p className="text-ink-3">{t("Trial budget of this study: {n} N_sel looks · {left} left", { n: looks, left: v.budget.left })}</p>
        <div><Button type="submit" tone="primary" disabled={!chosen || filled.length === 0 || looks > v.budget.left}><T>Create draft</T></Button></div>
      </form>
    </Card>
  );
}

function StudyDetail({ studyKey, ask }: { studyKey: string; ask: Ask }) {
  const t = useT();
  const study = useQuery({ queryKey: ["factor-study", studyKey], queryFn: () => api.factorStudy(studyKey), refetchInterval: 30000 });
  return (
    <QueryView query={study}>{(s) => (
      <Card title={`${s.key} · ${s.name}`} subtitle={`${s.status} · protocol ${short(s.protocol_sha256)}`}>
        <div className="mb-3 flex flex-wrap gap-2">
          {s.status === "draft" && <Button tone="primary" onClick={() => ask({ title: t("Start {key}: {n} looks count in N_sel", { key: s.key, n: s.looks }), confirmLabel: "Start", run: (r) => researchApi.factorStudyAction(r, s.key, "start") })}><T>Start</T></Button>}
          {(s.status === "draft" || s.status === "running") && <Button tone="danger" onClick={() => ask({ title: t("Cancel {key}", { key: s.key }), confirmLabel: "Cancel study", danger: true, run: (r) => researchApi.factorStudyAction(r, s.key, "cancel") })}><T>Cancel</T></Button>}
        </div>
        <KeyValue items={s.spans.map((p) => [p.span_id, `${p.window.start.slice(0, 16)} → ${p.window.end.slice(0, 16)} · ${short(p.dataset)}`] as [string, string])} />
        {s.results ? <Results s={s} /> : <p className="mt-2 text-xs text-ink-3"><T>No result yet: the research worker runs one sandboxed job per span after the start.</T></p>}
      </Card>
    )}</QueryView>
  );
}

function bestRow(rows: Record<string, FactorRow[]>, factor: string): Array<[string, FactorRow]> {
  return Object.entries(rows).flatMap(([span, rs]) => rs.filter((r) => r.factor === factor).map((r) => [span, r] as [string, FactorRow]));
}

function Results({ s }: { s: FactorStudy }) {
  const t = useT();
  const res = s.results!;
  const classes = res.classification.factors;
  const [pick, setPick] = useState<string | null>(null);
  const rows = Object.entries(classes).map(([factor, c]) => ({ factor, ...c }));
  return (
    <div className="mt-3 space-y-3">
      {!res.complete && <Notice tone="warn" title="Incomplete"><T>A span job did not finish: its factors can be at best inconclusive there.</T></Notice>}
      <DataTable rows={rows} rowKey={(r) => r.factor} dense onRowClick={(r) => setPick(r.factor)} selected={pick} columns={[
        { key: "f", header: "Factor", cell: (r) => <code>{r.factor}</code> },
        { key: "c", header: "Class", cell: (r) => <Badge tone={CLASS_TONE[r.class]}>{r.class}</Badge> },
        { key: "bh", header: "BH discoveries", cell: (r) => r.bh_discoveries, align: "right" },
        { key: "n", header: "Rows", cell: (r) => r.rows, align: "right" },
      ]} />
      {pick && <FactorDetail rows={bestRow(res.rows, pick)} factor={pick} cls={classes[pick]?.class} />}
      <p className="text-xs text-ink-3">{t("Rows tested: {n} · Benjamini-Hochberg q {q}", { n: res.classification.rows_tested, q: res.classification.bh_q ?? DASH })}</p>
    </div>
  );
}

function FactorDetail({ rows, factor, cls }: { rows: Array<[string, FactorRow]>; factor: string; cls?: FactorClass }) {
  const t = useT();
  const draft = cls === "PROMISING_EXPLORATORY" ? JSON.stringify({
    format: "techi-factor-hypothesis-draft/1", factor, status: "draft (not executable; needs a separate operator-approved pre-registration on unexposed data)",
    evidence: rows.map(([span, r]) => ({ span, h: r.h, edge: r.edge, ci_low: r.edge_ci_low, net_combined_stress: r.net_combined_stress, n_eff: r.n_eff })),
  }, null, 2) : null;
  return (
    <div className="space-y-2">
      <DataTable rows={rows} rowKey={([span, r]) => `${span}-${r.h}`} dense columns={[
        { key: "s", header: "Span", cell: ([span]) => span },
        { key: "h", header: "h", cell: ([, r]) => r.h, align: "right" },
        { key: "n", header: "Events / n_eff", cell: ([, r]) => `${r.n_events} / ${num(r.n_eff, 0)}`, align: "right" },
        { key: "e", header: "Edge (ATR) [CI]", cell: ([, r]) => `${num(r.edge)} [${num(r.edge_ci_low)}, ${num(r.edge_ci_high)}]`, align: "right" },
        { key: "p", header: "p", cell: ([, r]) => `${num(r.p, 4)}${r.bh_discovery ? " *" : ""}`, align: "right" },
        { key: "g", header: "Gross / net base / net stress", cell: ([, r]) => `${num(r.gross)} / ${num(r.net_base)} / ${num(r.net_combined_stress)}`, align: "right" },
        { key: "f", header: "Folds +", cell: ([, r]) => `${r.folds_positive}/${r.folds.length}`, align: "right" },
        { key: "ls", header: "Long / short net", cell: ([, r]) => `${num(r.long.net_combined_stress)} (${r.long.n}) / ${num(r.short.net_combined_stress)} (${r.short.n})`, align: "right" },
        { key: "rg", header: "High / low vol edge", cell: ([, r]) => `${num(r.regime.high_vol)} / ${num(r.regime.low_vol)}`, align: "right" },
      ]} />
      {draft && (
        <Card title="Hypothesis draft (read only)" subtitle={t("Copy into a pre-registered protocol; it never runs from here.")}>
          <pre className="overflow-auto text-xs">{draft}</pre>
        </Card>
      )}
    </div>
  );
}
