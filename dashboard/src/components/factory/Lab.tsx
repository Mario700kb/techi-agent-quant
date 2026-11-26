// Strategy Factory v03.5 research laboratory: compose a campaign pre-registration, preview its exact first
// request (nothing recorded, reserved or sent), and create it with password + authenticator code and an explicit
// approval of the exact budget. Paid AI generation is NOT started from here: it stays the host command with
// --confirm-paid-call (the server has no route for it). Scheduled research is shown disabled (not released).
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { ApiError, aiConfig } from "../../api/client";
import { useFactoryCostModels, useFactoryLab } from "../../api/hooks";
import type {
  CostModelsView, LabCreated, LabForm, LabOptions, LabPreview, LabSpreadStats, RawCostDocument, ResearchCampaign,
  ResearchOverview, StandardCostView,
} from "../../api/types";
import { DASH } from "../../lib/format";
import { T, TN, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { errorText, FIELD, useReauth } from "../reauth";
import { Badge, Button, Card, DataTable, EmptyState, Notice, QueryView, cx } from "../ui";

const usd = (x: number | null | undefined, digits = 4) => (x === null || x === undefined ? DASH : x.toFixed(digits));
const LABEL = "block text-xs text-ink-3";

/** "verified" / "unverified" as text with an icon (never colour alone). */
export function Verification({ status }: { status: string }) {
  const t = useT();
  const ok = status === "verified";
  return (
    <span className={cx("inline-flex items-center gap-1 text-xs font-medium", ok ? "text-emerald-400" : "text-amber-400")}>
      {ok ? <CheckCircle2 className="size-3.5" aria-hidden /> : <AlertTriangle className="size-3.5" aria-hidden />}
      {t(ok ? "verified" : "unverified")}
    </span>
  );
}

function Mono({ children }: { children: ReactNode }) {
  return <span className="break-all font-mono text-[11px] text-ink-2">{children}</span>;
}

function refusal(error: unknown, t: ReturnType<typeof useT>, st: (text: string) => string): string {
  if (error instanceof ApiError && error.status === 422) {
    const detail = (error.detail ?? {}) as { detail?: unknown };
    if (typeof detail.detail === "string") return st(detail.detail);
  }
  return errorText(error, t, st);
}

// ------------------------------------------------------------------------------------------- form
interface Draft extends LabForm { family: string; timeframe: string }

function initialDraft(o: LabOptions): Draft {
  const tpl = o.templates.find((x) => x.generator_supported && x.ready_servers.length > 0) ?? o.templates[0];
  const snap = o.snapshots.find((s) => s.usable_by_lab && s.template_version_id === tpl?.version_id);
  const model = o.models.find((m) => m.default) ?? o.models[0];
  return {
    name: "", family: tpl?.family ?? "", timeframe: tpl?.timeframe ?? "", template_version_id: tpl?.version_id ?? "",
    server: tpl?.ready_servers[0] ?? "", research_snapshot_sha256: snap?.sha256 ?? "", model: model?.id ?? "",
    effort: null, objective: null, cost_profile: "standard", raw_cost_model_sha256: null, acknowledge_unverified: false,
    max_candidates: o.limits.max_candidates, max_calls: o.limits.max_calls, max_usd: o.limits.default_max_usd,
    max_output_tokens: 12000, override_reason: null,
  };
}

/** The form exactly as the server receives it (unset optional fields left out). */
export function formOf(d: Draft): LabForm {
  const f: LabForm = {
    name: d.name.trim(), template_version_id: d.template_version_id, server: d.server,
    research_snapshot_sha256: d.research_snapshot_sha256, model: d.model, cost_profile: d.cost_profile,
    max_candidates: d.max_candidates, max_calls: d.max_calls, max_usd: d.max_usd, max_output_tokens: d.max_output_tokens,
  };
  if (d.effort) f.effort = d.effort;
  if (d.objective && d.objective.trim()) f.objective = d.objective;
  if (d.cost_profile === "raw") {
    f.raw_cost_model_sha256 = d.raw_cost_model_sha256;
    f.acknowledge_unverified = d.acknowledge_unverified;
  }
  if (d.override_reason && d.override_reason.trim()) f.override_reason = d.override_reason;
  return f;
}

function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  const t = useT();
  return <label className={cx(LABEL, className)}>{t(label)}{children}</label>;
}

function Disclosure({ summary, children, flag }: { summary: string; children: ReactNode; flag?: ReactNode }) {
  const t = useT();
  return (
    <details className="group border-t border-line pt-2">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-xs font-medium text-ink-2 [&::-webkit-details-marker]:hidden">
        <span aria-hidden className="inline-block transition-transform group-open:rotate-90">›</span>{t(summary)}{flag}
      </summary>
      <div className="mt-2 space-y-2">{children}</div>
    </details>
  );
}

function ComposeForm({ o, draft, set, onPreview, busy }: {
  o: LabOptions; draft: Draft; set: (patch: Partial<Draft>) => void; onPreview: () => void; busy: boolean;
}) {
  const t = useT();
  const families = [...new Set(o.templates.map((x) => x.family))];
  const timeframes = [...new Set(o.templates.filter((x) => x.family === draft.family).map((x) => x.timeframe))];
  const templates = o.templates.filter((x) => x.family === draft.family && x.timeframe === draft.timeframe);
  const template = o.templates.find((x) => x.version_id === draft.template_version_id);
  const snapshots = o.snapshots.filter((s) => s.template_version_id === draft.template_version_id && s.usable_by_lab);
  const model = o.models.find((m) => m.id === draft.model);
  const rawRecorded = o.cost_profiles.raw_recorded.filter((r) => r.server === draft.server && r.intact);
  const above = draft.max_usd > o.limits.default_max_usd + 1e-9 || draft.max_output_tokens > o.limits.default_max_output_tokens;
  const pickTemplate = (family: string, timeframe: string) => {
    const tpl = o.templates.find((x) => x.family === family && x.timeframe === timeframe);
    const snap = o.snapshots.find((s) => s.usable_by_lab && s.template_version_id === tpl?.version_id);
    set({ family, timeframe, template_version_id: tpl?.version_id ?? "", server: tpl?.ready_servers[0] ?? "",
      research_snapshot_sha256: snap?.sha256 ?? "" });
  };
  const ready = draft.name.trim().length >= 3 && draft.template_version_id && draft.server && draft.research_snapshot_sha256 && draft.model;
  return (
    <form className="space-y-3" aria-label={t("Compose a campaign pre-registration")} onSubmit={(e) => { e.preventDefault(); onPreview(); }}>
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="Campaign name"><input className={FIELD} value={draft.name} onChange={(e) => set({ name: e.target.value })} placeholder="campaign-6" pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{2,63}" required /></Field>
        <Field label="Model (research-model registry, verified)">
          <select className={FIELD} value={draft.model} onChange={(e) => set({ model: e.target.value, effort: null })}>
            {o.models.map((m) => <option key={m.id} value={m.id}>{m.display_name} ({m.id})</option>)}
          </select>
        </Field>
        <Field label="Strategy family">
          <select className={FIELD} value={draft.family} onChange={(e) => pickTemplate(e.target.value, o.templates.find((x) => x.family === e.target.value)?.timeframe ?? "")}>
            {families.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
        </Field>
        <Field label="Timeframe">
          <select className={FIELD} value={draft.timeframe} onChange={(e) => pickTemplate(draft.family, e.target.value)}>
            {timeframes.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
        </Field>
        <Field label="Template (frozen sections)">
          <select className={FIELD} value={draft.template_version_id} onChange={(e) => {
            const tpl = o.templates.find((x) => x.version_id === e.target.value);
            set({ template_version_id: e.target.value, server: tpl?.ready_servers[0] ?? "",
              research_snapshot_sha256: o.snapshots.find((s) => s.usable_by_lab && s.template_version_id === e.target.value)?.sha256 ?? "" });
          }}>
            {templates.map((x) => <option key={x.version_id} value={x.version_id}>{x.strategy_id} v{x.version} · {x.version_id.slice(0, 12)}</option>)}
          </select>
        </Field>
        <Field label="Broker server (backtest-ready)">
          <select className={FIELD} value={draft.server} onChange={(e) => set({ server: e.target.value })}>
            {(template?.ready_servers ?? []).map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </Field>
        <Field label="Research snapshot (in-sample only; dataset)" className="sm:col-span-2">
          <select className={cx(FIELD, "font-mono text-[11px]")} value={draft.research_snapshot_sha256} onChange={(e) => set({ research_snapshot_sha256: e.target.value })}>
            {snapshots.map((s) => <option key={s.sha256} value={s.sha256}>{t(s.derived ? "{sha} · {tf} (derived from M5) · dataset {dataset}" : "{sha} · {tf} · dataset {dataset}", { sha: s.sha256.slice(0, 16), tf: s.timeframe ?? DASH, dataset: s.dataset_sha256?.slice(0, 12) ?? DASH })}</option>)}
          </select>
        </Field>
        <Field label="Effort">
          <select className={FIELD} value={draft.effort ?? ""} onChange={(e) => set({ effort: e.target.value || null })}>
            <option value="">{t("API default ({effort})", { effort: model?.default_effort ?? DASH })}</option>
            {(model?.effort_levels ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </Field>
        <Field label="Cost profile">
          <select className={FIELD} value={draft.cost_profile} onChange={(e) => set({ cost_profile: e.target.value as "standard" | "raw", acknowledge_unverified: false,
            raw_cost_model_sha256: e.target.value === "raw" ? rawRecorded[0]?.sha256 ?? null : null })}>
            <option value="standard">{t("IC Standard (verified, default)")}</option>
            <option value="raw">{t("IC Raw (unverified assumptions)")}</option>
          </select>
        </Field>
      </div>
      {draft.cost_profile === "raw" && (
        <div className="space-y-2 rounded-md border border-amber-500/40 p-2">
          <div className="flex items-center gap-2 text-xs text-amber-400"><AlertTriangle className="size-3.5" aria-hidden /><T>UNVERIFIED ASSUMPTIONS: Raw spread, commission (public price), swap and contract are not verified on a Raw account.</T></div>
          {rawRecorded.length === 0
            ? <p className="text-xs text-ink-3"><T>No Raw cost model is recorded for this server. Record one with the host command first (see Cost profiles).</T></p>
            : (
              <Field label="Recorded Raw cost model (techi-cost-profile/2)">
                <select className={cx(FIELD, "font-mono text-[11px]")} value={draft.raw_cost_model_sha256 ?? ""} onChange={(e) => set({ raw_cost_model_sha256: e.target.value })}>
                  {rawRecorded.map((r) => <option key={r.row} value={r.sha256 ?? ""}>{t("{sha} · evidence row {row}", { sha: r.sha256?.slice(0, 16) ?? DASH, row: r.row })}</option>)}
                </select>
              </Field>
            )}
          <label className="flex items-start gap-2 text-xs text-ink-2">
            <input type="checkbox" checked={!!draft.acknowledge_unverified} onChange={(e) => set({ acknowledge_unverified: e.target.checked })} />
            <T>I acknowledge the unverified assumptions of the Raw cost model (stored in the pre-registration).</T>
          </label>
        </div>
      )}
      <Disclosure summary="Budget and limits" flag={above ? <Badge tone="warn">{t("ABOVE THE DEFAULT CAP")}</Badge> : undefined}>
        <div className="grid gap-2 sm:grid-cols-4">
          <Field label="Max candidates"><input type="number" min={1} max={o.limits.max_candidates} className={cx(FIELD, "num")} value={draft.max_candidates} onChange={(e) => set({ max_candidates: Number(e.target.value) })} /></Field>
          <Field label="Max calls"><input type="number" min={1} max={o.limits.max_calls} className={cx(FIELD, "num")} value={draft.max_calls} onChange={(e) => set({ max_calls: Number(e.target.value) })} /></Field>
          <Field label="Budget USD"><input type="number" min={0.01} step={0.01} max={o.limits.absolute_max_usd} className={cx(FIELD, "num")} value={draft.max_usd} onChange={(e) => set({ max_usd: Number(e.target.value) })} /></Field>
          <Field label="Output tokens per call"><input type="number" min={1000} step={1000} max={o.limits.absolute_max_output_tokens} className={cx(FIELD, "num")} value={draft.max_output_tokens} onChange={(e) => set({ max_output_tokens: Number(e.target.value) })} /></Field>
        </div>
        <p className="text-[11px] text-ink-3">{t("Default caps {usd} USD / {tokens} tokens; an operator override up to the code ceiling {max_usd} USD / {max_tokens} tokens needs a reason and a model profile (choose an effort or another model). Calls and candidates are never raised.", {
          usd: o.limits.default_max_usd.toFixed(2), tokens: o.limits.default_max_output_tokens, max_usd: o.limits.absolute_max_usd.toFixed(2), max_tokens: o.limits.absolute_max_output_tokens })}</p>
        {above && <Field label="Override reason (stored in the pre-registration)"><input className={FIELD} value={draft.override_reason ?? ""} maxLength={300} onChange={(e) => set({ override_reason: e.target.value })} /></Field>}
      </Disclosure>
      <Disclosure summary="Objective / custom instructions (optional)">
        <textarea className={cx(FIELD, "h-20")} maxLength={o.limits.objective_max_chars} value={draft.objective ?? ""} onChange={(e) => set({ objective: e.target.value })}
          aria-label={t("Objective")} placeholder={t("e.g. pullbacks in the direction of the EMA50 trend with an ATR stop")} />
        <p className="text-[11px] text-ink-3">{t("Stored in the pre-registration (part of its sha256) and sent as quoted data. Refused when it names a date or year, an out-of-sample, hold-out or forward period, a result, verdict or statistic, a trial, candidate or campaign, a percentage or an amount.")}</p>
      </Disclosure>
      <Disclosure summary="Scheduled research">
        <label className="flex items-center gap-2 text-xs text-ink-3">
          <input type="checkbox" checked={false} disabled aria-describedby="lab-schedule-note" readOnly />
          <T>Run this research on a schedule</T>
        </label>
        <p id="lab-schedule-note" className="text-[11px] text-ink-3"><T>Not released in this version: the setting stays disabled and nothing runs it.</T></p>
      </Disclosure>
      <div className="flex items-center gap-2 border-t border-line pt-3">
        <Button type="submit" tone="primary" disabled={!ready || busy}><T>Preview request</T></Button>
        <span className="text-[11px] text-ink-3"><T>Free and offline: nothing is recorded, reserved or sent.</T></span>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------- preview
function Row({ label, children }: { label: string; children: ReactNode }) {
  const t = useT();
  return (
    <tr className="border-b border-line/60 last:border-0">
      <th scope="row" className="whitespace-nowrap py-1.5 pr-3 text-left text-xs font-normal text-ink-3">{t(label)}</th>
      <td className="py-1.5 text-xs text-ink-2">{children}</td>
    </tr>
  );
}

function NumRow({ label, value }: { label: string; value: ReactNode }) {
  const t = useT();
  return (
    <tr className="border-b border-line/60 last:border-0">
      <th scope="row" className="py-1.5 pr-3 text-left text-xs font-normal text-ink-3">{t(label)}</th>
      <td className="num py-1.5 text-right text-xs text-ink">{value}</td>
    </tr>
  );
}

function PreviewPanel({ pv, stale, approve, setApprove, onCreate, created }: {
  pv: LabPreview | null; stale: boolean; approve: boolean; setApprove: (v: boolean) => void; onCreate: () => void; created: LabCreated | null;
}) {
  const t = useT();
  if (!pv) return <EmptyState compact title="No preview yet"><T>Compose the campaign and preview its exact first request.</T></EmptyState>;
  return (
    <div className="space-y-3">
      {stale && <Notice tone="warn" title="The form changed after this preview">{t("Preview again before creating: creation needs the shas of the current form.")}</Notice>}
      <table className="w-full"><tbody>
        <Row label="Campaign">{pv.campaign}</Row>
        <Row label="preregistration_sha256"><Mono>{pv.preregistration_sha256}</Mono></Row>
        <Row label="request_sha256"><Mono>{pv.request_sha256}</Mono></Row>
        <Row label="Request">{t("{bytes} bytes · {generator} · {model} · effort {effort} · {transport}", {
          bytes: pv.request_bytes.toLocaleString("en-US"), generator: pv.generator_version, model: pv.model, effort: pv.effort ?? t("API default"), transport: pv.transport })}</Row>
        <Row label="Cost profile">{pv.cost_profile.verified
          ? <Verification status="verified" />
          : <span className="inline-flex flex-wrap items-center gap-2"><Verification status="unverified" /><span className="text-ink-3">{pv.cost_profile.unverified_assumptions.join(", ")}</span></span>}</Row>
      </tbody></table>
      <div className="grid gap-3 lg:grid-cols-2">
        <table className="w-full" aria-label={t("Worst-case cost")}>
          <caption className="pb-1 text-left text-xs font-medium text-ink-2">{t("Worst-case cost (USD)")}</caption>
          <tbody>
            <NumRow label="First call" value={usd(pv.cost.first_call_worst_case_usd)} />
            <NumRow label="Each later call (bound)" value={usd(pv.cost.later_call_bound_usd)} />
            <NumRow label="Campaign worst case" value={usd(pv.cost.campaign_worst_case_usd)} />
            <NumRow label="Budget (hard limit)" value={usd(pv.cost.budget_usd, 2)} />
          </tbody>
        </table>
        <table className="w-full" aria-label={t("DSR implications")}>
          <caption className="pb-1 text-left text-xs font-medium text-ink-2">{t("DSR trial count N")}</caption>
          <tbody>
            <NumRow label="N now (family, cumulative)" value={pv.dsr.n_now} />
            <NumRow label="Planned configurations (max)" value={pv.dsr.planned_runs_max} />
            <NumRow label="N max after this campaign" value={pv.dsr.n_max} />
          </tbody>
        </table>
      </div>
      <details className="border-t border-line pt-2">
        <summary className="cursor-pointer text-xs font-medium text-ink-2">{t("Exact request bytes (canonical JSON)")}</summary>
        <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-md border border-line bg-canvas p-2 font-mono text-[10px] text-ink-3">{pv.request_canonical}</pre>
      </details>
      <div className="space-y-2 border-t border-line pt-3">
        <label className="flex items-start gap-2 text-xs text-ink-2">
          <input type="checkbox" checked={approve} disabled={stale} onChange={(e) => setApprove(e.target.checked)} />
          <span>{t("I approve a budget of {usd} USD for this campaign (the equivalent of --approve-budget-usd).", { usd: pv.budget_approval.approve_usd.toFixed(2) })}
            {pv.budget_approval.override && <> <Badge tone="warn">{t("ABOVE THE DEFAULT CAP")}</Badge></>}</span>
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Button tone="primary" disabled={stale || !approve || !!created} onClick={onCreate}><T>Create campaign</T></Button>
          <span className="text-[11px] text-ink-3"><T>Needs your password and an authenticator code. Creating does not generate anything.</T></span>
        </div>
      </div>
      <Notice tone="info" title="Paid generation is a host command">
        <TN text="The dashboard cannot start a paid AI call in this release. After creation, run on the host: {cmd}" nodes={{ cmd: <code className="font-mono text-[11px]">{(created?.paid_generation ?? pv.paid_generation).host_command.replace("{name}", pv.campaign)}</code> }} />
      </Notice>
      {created && <Notice tone="ok" title="Campaign created">{t("{name} recorded · pre-registration {pre} · request {req}", { name: created.campaign, pre: created.preregistration_sha256.slice(0, 16), req: created.request_sha256.slice(0, 16) })}</Notice>}
    </div>
  );
}

// ------------------------------------------------------------------------------------------- campaigns
function verdicts(c: ResearchCampaign, compact = false): string {
  if (!c.results) return DASH;
  // compact: "F7 · P0 · I1" (the full "FAIL 7 · PASS 0 · INCONCLUSIVE 1" stays in the title)
  const parts = Object.entries(c.results.verdicts ?? {}).map(([k, n]) => (compact ? `${k.charAt(0)}${n}` : `${k} ${n}`));
  return parts.length ? parts.join(" · ") : DASH;
}

export function LabCampaigns({ data }: { data: ResearchOverview }) {
  const t = useT();
  const rows = [...data.campaigns].reverse();
  return (
    <DataTable rows={rows} rowKey={(c) => c.name} dense empty={<EmptyState compact title="No research campaign yet" />} columns={[
      { key: "n", header: "Campaign", cell: (c) => <span className="font-medium text-ink">{c.name}</span> },
      { key: "p", header: "Program", cell: (c) => c.program, hideBelow: "2xl" },
      { key: "m", header: "Model", cell: (c) => c.research_model?.model ?? c.model ?? DASH },
      { key: "e", header: "Effort", cell: (c) => c.research_model?.effort ?? t("API default") },
      { key: "b", header: "Budget USD", cell: (c) => <span className="num">{usd(c.budget.max_usd, 2)}</span>, align: "right" },
      { key: "s", header: "Cost USD", cell: (c) => <span className="num">{usd(c.budget.usd_spent)}</span>, align: "right" },
      { key: "k", header: "Calls", cell: (c) => <span className="num">{c.budget.calls_used}/{c.budget.max_calls}</span>, align: "right" },
      { key: "c", header: "Cand. acc./ref.", cell: (c) => <span className="num">{c.candidates.accepted}/{c.candidates.refused}</span>, align: "right" },
      { key: "f", header: "State", cell: (c) => t(c.results ? "results recorded" : c.snapshot ? "snapshot taken" : c.budget.frozen ? "frozen" : "open") },
      { key: "v", header: "Verdicts", cell: (c) => <span className="num text-xs" title={verdicts(c)}>{verdicts(c, true)}</span>, hideBelow: "md" },
      { key: "r", header: "Result", cell: (c) => c.results ? <Badge tone={c.results.label === "NO QUALIFIED CANDIDATES" ? "warn" : "ok"}><>{c.results.label}</></Badge> : DASH },
      { key: "h", header: "Pre-registration", cell: (c) => <Mono>{c.preregistration_sha256.slice(0, 12)}</Mono>, hideBelow: "lg" },
    ]} />
  );
}

// ------------------------------------------------------------------------------------------- page section
export function ResearchLabPanel({ data }: { data: ResearchOverview }) {
  const lab = useFactoryLab();
  return (
    <div className="space-y-4">
      <QueryView query={lab}>{(o) => <Lab o={o} />}</QueryView>
      <Card title="Campaigns" subtitle="Model, effort, budget, recorded cost, candidates and verdicts of every campaign">
        <LabCampaigns data={data} />
      </Card>
    </div>
  );
}

function Lab({ o }: { o: LabOptions }) {
  const t = useT();
  const st = useServerText();
  const [draft, setDraft] = useState<Draft>(() => initialDraft(o));
  const [pv, setPv] = useState<LabPreview | null>(null);
  const [pvKey, setPvKey] = useState<string | null>(null);
  const [approve, setApprove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<LabCreated | null>(null);
  const reauth = useReauth(false, [["factory-research"], ["factory-lab"]]);
  const form = useMemo(() => formOf(draft), [draft]);
  const key = JSON.stringify(form);
  const stale = pv !== null && pvKey !== key;
  const set = (patch: Partial<Draft>) => { setDraft((d) => ({ ...d, ...patch })); setApprove(false); };
  if (o.templates.length === 0) {
    return <Card title="Research laboratory"><EmptyState compact title="No registered template"><T>Register a template and record its evidence and a research snapshot on the host first.</T></EmptyState></Card>;
  }
  const preview = () => {
    setBusy(true); setError(null); setCreated(null);
    aiConfig.labPreview(form).then(
      (out) => { setPv(out); setPvKey(key); setApprove(false); },
      (failure: unknown) => { setPv(null); setPvKey(null); setError(refusal(failure, t, st)); },
    ).finally(() => setBusy(false));
  };
  const create = () => {
    if (!pv) return;
    const approved = pv.budget_approval.approve_usd;
    reauth.ask({
      title: t("Create {name}", { name: pv.campaign }), confirmLabel: "Create", danger: true,
      detail: <div className="space-y-1 text-xs">
        <div>{t("Budget approved: {usd} USD · pre-registration {pre} · request {req}", { usd: approved.toFixed(2), pre: pv.preregistration_sha256.slice(0, 16), req: pv.request_sha256.slice(0, 16) })}</div>
        <div className="text-ink-3">{t("The server renders the request again; any difference from this preview records nothing.")}</div>
      </div>,
      run: async (r) => {
        const out = await aiConfig.labCreate(r, form, approved, pv.preregistration_sha256, pv.request_sha256);
        setCreated(out);
      },
    });
  };
  return (
    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      {reauth.dialog}
      <Card title="Research laboratory" subtitle="Compose a campaign pre-registration (techi-generator/5, in-sample research only)">
        <ComposeForm o={o} draft={draft} set={set} onPreview={preview} busy={busy} />
        {error && <p role="alert" className="mt-2 text-xs text-rose-400">{error}</p>}
      </Card>
      <Card title="Request preview" subtitle="The exact first request the host command would send after creation">
        <PreviewPanel pv={pv} stale={stale} approve={approve} setApprove={setApprove} onCreate={create} created={created} />
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------- cost profiles
function hourly(hours: Record<string, LabSpreadStats> | null | undefined, key: "p50" | "p95", pick: "median" | "max"): number | null {
  const v = Object.values(hours ?? {}).map((h) => h[key]).filter((x): x is number => typeof x === "number").sort((a, b) => a - b);
  if (!v.length) return null;
  return (pick === "max" ? v[v.length - 1] : v[Math.floor((v.length - 1) / 2)]) ?? null;
}

function price(x: number | null | undefined): string {
  return x === null || x === undefined ? DASH : x.toFixed(2);
}

interface CompareRow { item: string; standard: ReactNode; standardStatus: string; raw: ReactNode; rawStatus: string }

function compareRows(std: StandardCostView, raw: RawCostDocument | undefined, t: ReturnType<typeof useT>): CompareRow[] {
  const rawHours = raw?.session_costs.by_server_hour;
  const swap = (s: Record<string, string | number | null> | null | undefined) => s ? `${s.swap_long ?? DASH} / ${s.swap_short ?? DASH}` : DASH;
  return [
    { item: "Spread, median of hourly p50", standard: price(hourly(std.spread.hours, "p50", "median")), standardStatus: std.spread.status,
      raw: raw ? price(hourly(rawHours, "p50", "median")) : DASH, rawStatus: raw?.spread.status ?? "unverified" },
    { item: "Spread, highest hourly p95", standard: price(hourly(std.spread.hours, "p95", "max")), standardStatus: std.spread.status,
      raw: raw ? price(hourly(rawHours, "p95", "max")) : DASH, rawStatus: raw?.spread.status ?? "unverified" },
    { item: "Spread before the daily break, p95", standard: price(std.spread.windows?.pre_break?.p95), standardStatus: std.spread.status,
      raw: raw ? price(raw.session_costs.windows?.pre_break?.p95) : DASH, rawStatus: raw?.session_costs.status ?? "unverified" },
    { item: "Markup over the tick history", standard: std.spread.markup_spread_adjust !== null ? `+${price(std.spread.markup_spread_adjust)} ${t("(measured)")}` : DASH,
      standardStatus: std.spread.status, raw: raw ? t("none (the history itself)") : DASH, rawStatus: raw?.spread.status ?? "unverified" },
    { item: "Commission per lot, round turn (USD)", standard: std.commission.round_turn_usd !== null ? price(std.commission.round_turn_usd) : DASH, standardStatus: std.commission.status,
      raw: raw ? `${price(raw.commission.round_turn_usd)} (${price(raw.commission.per_lot_per_side_usd)} ${t("per side")})` : DASH, rawStatus: raw?.commission.status ?? "unverified" },
    { item: "Slippage scenarios per fill", standard: raw ? raw.slippage.scenarios_price_units.join(" / ") : DASH, standardStatus: "unverified",
      raw: raw ? raw.slippage.scenarios_price_units.join(" / ") : DASH, rawStatus: raw?.slippage.status ?? "unverified" },
    { item: "Swap long / short (points per lot)", standard: swap(std.swap), standardStatus: std.commission.status,
      raw: raw ? swap(raw.swap) : DASH, rawStatus: raw?.swap.status ?? "unverified" },
    { item: "Swap time and rollover", standard: raw?.rollover.timezone_rule ?? DASH, standardStatus: raw?.rollover.status ?? "unverified",
      raw: raw ? `${raw.rollover.timezone_rule ?? DASH} · ${t("triple day")} ${raw.rollover.triple_swap_day ?? DASH}` : DASH, rawStatus: raw?.rollover.status ?? "unverified" },
    { item: "Contract size / tick value", standard: raw ? `${raw.contract.contract_size ?? DASH} / ${raw.contract.tick_value ?? DASH}` : DASH, standardStatus: "verified",
      raw: raw ? `${raw.contract.contract_size ?? DASH} / ${raw.contract.tick_value ?? DASH}` : DASH, rawStatus: raw?.contract.status ?? "unverified" },
  ];
}

function Comparison({ std, cand }: { std: StandardCostView; cand: CostModelsView["raw_candidates"][number] | undefined }) {
  const t = useT();
  const raw = cand?.document;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        <span className="font-medium text-ink">{std.server}</span>
        <span>{t("template {id}", { id: std.template_version_id.slice(0, 12) })}</span>
        <span>{t("Standard profile {sha} (evidence row {row})", { sha: (std.spread.profile_sha256 ?? "").slice(0, 12), row: std.spread.row })}</span>
        {raw && cand?.sha256 && <span>{t("Raw document {sha}", { sha: cand.sha256.slice(0, 12) })} · {t(cand.recorded ? "recorded" : "not recorded")}</span>}
      </div>
      <DataTable rows={compareRows(std, raw, t)} rowKey={(r) => r.item} dense columns={[
        { key: "i", header: "Item", cell: (r) => t(r.item) },
        { key: "s", header: "IC Standard (techi-cost-profile/1)", cell: (r) => <span className="num">{r.standard}</span>, align: "right" },
        { key: "ss", header: "Status", cell: (r) => <Verification status={r.standardStatus} /> },
        { key: "r", header: "IC Raw (techi-cost-profile/2)", cell: (r) => <span className="num">{r.raw}</span>, align: "right" },
        { key: "rs", header: "Status", cell: (r) => <Verification status={r.rawStatus} /> },
      ]} />
      {!raw && cand && <p className="text-xs text-ink-3">{t("No Raw document can be derived: {reason}", { reason: cand.reason ?? DASH })}</p>}
      {raw && (
        <details className="border-t border-line pt-2">
          <summary className="cursor-pointer text-xs font-medium text-ink-2">{t("Raw assumptions ({n} unverified)", { n: raw.unverified_assumptions.length })}</summary>
          <DataTable rows={raw.assumptions} rowKey={(a) => a.id} dense columns={[
            { key: "a", header: "Assumption", cell: (a) => <span className="font-mono text-[11px]">{a.id}</span> },
            { key: "s", header: "Status", cell: (a) => <Verification status={a.status} /> },
            { key: "d", header: "Statement (as recorded)", cell: (a) => <span className="text-xs">{a.statement}</span>, wrap: true },
            { key: "o", header: "Source", cell: (a) => <span className="text-[11px] text-ink-3">{a.source}</span>, wrap: true },
          ]} />
        </details>
      )}
    </div>
  );
}

export function CostProfilesPanel() {
  const query = useFactoryCostModels();
  return <QueryView query={query}>{(v) => <CostProfiles v={v} />}</QueryView>;
}

function CostProfiles({ v }: { v: CostModelsView }) {
  const t = useT();
  return (
    <div className="space-y-4">
      <Card title="Cost profiles" subtitle="IC Standard (the recorded, verified C-16/C-18 evidence) next to IC Raw (a separate, versioned model with labelled assumptions)">
        {v.standard.length === 0
          ? <EmptyState compact title="No verified Standard profile recorded" />
          : <div className="space-y-5">{v.standard.map((s) => (
            <Comparison key={`${s.template_version_id}-${s.server}`} std={s}
              cand={v.raw_candidates.find((c) => c.template_version_id === s.template_version_id && c.server === s.server)} />))}</div>}
        <p className="mt-3 text-[11px] text-ink-3">{t("Standard is the default of every campaign. Raw is used only when chosen explicitly, with its unverified assumptions acknowledged; there is no historical Raw execution cost.")}</p>
      </Card>
      <Card title="Recorded Raw cost models">
        <DataTable rows={v.raw_recorded} rowKey={(r) => String(r.row)} dense empty={<EmptyState compact title="No Raw cost model recorded" />} columns={[
          { key: "s", header: "sha256", cell: (r) => <Mono>{r.sha256}</Mono>, wrap: true },
          { key: "v", header: "Server", cell: (r) => r.server ?? DASH },
          { key: "r", header: "Evidence row", cell: (r) => <span className="num">{r.row}</span>, align: "right" },
          { key: "i", header: "Integrity", cell: (r) => t(r.intact ? "intact" : "MISMATCH") },
          { key: "u", header: "Unverified", cell: (r) => <span className="text-xs">{(r.unverified_assumptions ?? []).length}</span>, align: "right" },
        ]} />
        <p className="mt-2 text-[11px] text-ink-3"><TN text="Recorded only on the host, after the operator approves the exact document: {cmd}" nodes={{ cmd: <code className="font-mono">{v.record_command}</code> }} /></p>
      </Card>
    </div>
  );
}
