// Strategy Factory research campaigns (v03.4, Phase D): pre-registration, registration and freeze
// (password + authenticator code), the snapshot and the recorded results. Paid AI generation, the
// snapshot and the offline evaluation are host commands on purpose; this page says so instead of
// pretending to run them. No control here evaluates, trades or sends an order.
// F6a (wave 4, soft): LEGACY. Strategy Research is the one campaign workflow; the create, register and freeze tools
// stay behind an explicit "legacy tools" disclosure until it has parity (the API answers them with deprecation headers).
import { useState } from "react";
import { Link } from "react-router";
import { aiConfig } from "../../api/client";
import type { ResearchCampaign, ResearchModelView, ResearchOverview } from "../../api/types";
import { DASH } from "../../lib/format";
import { T, TN, translate, useT, type Vars } from "../../lib/i18n";
import { FIELD, useReauth } from "../reauth";
import { Badge, Button, Card, DataTable, EmptyState, Notice } from "../ui";

function short(hash: string | null | undefined): string {
  return hash ? `${hash.slice(0, 12)}…` : DASH;
}

/** The research the generator was (or will be) allowed to see, from the pre-registration and the snapshot.
 *  `t` (from useT) gives the chosen language; without it the text is English. */
export function researchSources(c: ResearchCampaign, t: (text: string, vars?: Vars) => string = (text, vars) => translate("en", text, vars)): string {
  const policy = c.ai_research_effective === "excluded"
    ? t(c.ai_research === null ? "persisted AI analyses excluded (not pre-registered before v03.4.1: treated as excluded)" : "persisted AI analyses excluded (pre-registered)")
    : t("persisted AI analyses that pass the hold-out and account-state filter");
  const s = c.snapshot?.research_sources;
  if (!s) return t("pre-hold-out dataset statistics, recorded trials of the program; {policy}", { policy });
  const trials = s.exploratory_trials.length ? s.exploratory_trials.join(", ") : t("none");
  return t("{n} pre-hold-out dataset statistics, trials {trials}, {refs} AI references; {policy} (frozen in the snapshot)",
    { n: s.dataset_statistics.length, trials, refs: s.ai_research_refs.length, policy });
}

/** Where a campaign stands, and the one next step (with who performs it). */
function nextStep(c: ResearchCampaign): { label: string; detail: string; data?: true } {
  const accepted = c.lifecycle?.accepted ?? 0;
  if (!c.budget.frozen && accepted > 0) return { label: "Register candidates", detail: "registers the accepted AI candidates and checks their inherited evidence" };
  if (!c.budget.frozen && (c.lifecycle?.evidence_checked ?? 0) > 0) return { label: "Freeze campaign", detail: "freezes every candidate before any evaluation" };
  if (!c.budget.frozen) return { label: "AI generation (host)", detail: "maq-api factory generate --campaign … --confirm-paid-call (paid, operator-confirmed)" };
  if (!c.snapshot) return { label: "Snapshot (host)", detail: "maq-api factory campaign-snapshot --campaign … --engine-commit … --execute" };
  if (!c.results) return { label: "Offline evaluation (workstation)", detail: "tools/factory/run_campaign.py, then maq-api factory record-campaign" };
  return { label: "Results recorded", detail: c.results.label, data: true };
}

export function CampaignPanel({ data }: { data: ResearchOverview }) {
  const reauth = useReauth(false, [["factory-research"]]);
  const t = useT();
  const [legacy, setLegacy] = useState(false);
  return (
    <Card title="Research campaigns" subtitle="Pre-registered, budgeted, frozen before evaluation; results recorded once">
      {reauth.dialog}
      <div className="space-y-4">
        <Notice tone="warn" title="Legacy: use Strategy Research">
          <T>These factory campaigns are kept for the record. Create and run research campaigns in Strategy Research; the legacy create, register and freeze tools stay available below until Strategy Research covers them.</T>{" "}
          <Link className="font-medium underline" to="/research"><T>Open Strategy Research</T></Link>
        </Notice>
        <button type="button" onClick={() => setLegacy((v) => !v)} aria-expanded={legacy} aria-controls="factory-legacy-tools"
          className="inline-flex min-h-9 items-center rounded-md border border-dashed border-line px-3 text-xs font-medium text-ink-2 hover:bg-surface-2">
          {t(legacy ? "Hide legacy tools" : "Show legacy tools")}
        </button>
        {data.campaigns.length === 0 && <EmptyState compact title="No research campaign yet"><T>Pre-register one below.</T></EmptyState>}
        {data.campaigns.map((c) => {
          const step = nextStep(c);
          const accepted = c.lifecycle?.accepted ?? 0;
          return (
            <div key={c.name} className="rounded-lg border border-line bg-surface-2 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-ink">{c.name}</span>
                <Badge tone={c.budget.frozen ? "info" : "neutral"}>{c.budget.frozen ? "FROZEN" : "OPEN"}</Badge>
                <Badge tone={c.ai_research_effective === "excluded" ? "info" : "warn"}>
                  {c.ai_research_effective === "excluded" ? "AI RESEARCH EXCLUDED" : "AI RESEARCH: ELIGIBLE ONLY"}
                </Badge>
                {c.snapshot && <Badge tone="info">{t("SNAPSHOT {hash}", { hash: short(c.snapshot.sha256) })}</Badge>}
                {c.results && <Badge tone={c.results.label === "NO QUALIFIED CANDIDATES" ? "warn" : "ok"}><>{c.results.label}</></Badge>}
                <span className="text-xs text-ink-3">{c.server} · {c.model ?? DASH} · {Object.entries(c.lifecycle ?? {}).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ") || t("no candidates")}</span>
              </div>
              <div className="mt-2 grid gap-1 text-xs text-ink-3 md:grid-cols-2">
                <span>{t("Pre-registration {hash} · prior N {n}", { hash: short(c.preregistration_sha256), n: c.prior_runs_at_creation ?? DASH })}</span>
                <span>{c.snapshot ? t("DSR basis N = {n} ({historical} historical + {planned} planned) · engine {engine}", { n: c.snapshot.dsr_basis_n, historical: c.snapshot.historical_trial_count, planned: c.snapshot.planned_trial_count, engine: c.snapshot.engine_commit.slice(0, 12) }) : t("DSR basis fixed at the snapshot")}</span>
              </div>
              {c.research_model && <ResearchModel m={c.research_model} />}
              <div className="mt-1 text-xs text-ink-3">
                {t("Research sources: {sources}", { sources: researchSources(c, t) })}
              </div>
              {c.generator && c.generator.calls.length > 0 && (
                <div className="mt-1 text-xs text-ink-3">
                  {t("Generator: {calls}", { calls: c.generator.calls.map((g, i) => t(g.structured_output ? "call {n} {version} (structured output)" : "call {n} {version}", { n: i + 1, version: g.version })).join(" · ") })}
                  {c.generator.change && <> · {t("change to {to} recorded: {reason}", { to: c.generator.change.to, reason: c.generator.change.reason })}</>}
                </div>
              )}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <span className="text-xs text-ink-2"><TN text="Next: {step} — {detail}" nodes={{ step: <b>{t(step.label)}</b>, detail: <span className="text-ink-3">{step.data ? step.detail : t(step.detail)}</span> }} /></span>
                {legacy && !c.budget.frozen && accepted > 0 && (
                  <Button onClick={() => reauth.ask({ title: t("Register candidates of {name}", { name: c.name }), confirmLabel: "Register",
                    detail: t("Each accepted candidate becomes an immutable research version; its evidence is checked. This never grants trading eligibility."),
                    run: (r) => aiConfig.registerCandidates(r, c.name) })}><T>Register candidates</T></Button>
                )}
                {legacy && !c.budget.frozen && accepted === 0 && (c.lifecycle?.evidence_checked ?? 0) > 0 && (
                  <Button onClick={() => reauth.ask({ title: t("Freeze {name}", { name: c.name }), confirmLabel: "Freeze", danger: true,
                    detail: t("Freezing is final: no candidate can be added or changed afterwards."),
                    run: (r) => aiConfig.freezeCampaign(r, c.name) })}><T>Freeze campaign</T></Button>
                )}
              </div>
              {c.results && <CampaignResults c={c} />}
            </div>
          );
        })}
        {legacy && <div id="factory-legacy-tools"><CreateCampaign data={data} ask={reauth.ask} /></div>}
      </div>
    </Card>
  );
}

/** v03.4.9 (read-only): the pre-registered research model, its effort, the budget and, per paid call, the
 *  sha256 of the exact request it sent. A campaign is created with the host command; nothing here changes it. */
export function ResearchModel({ m }: { m: ResearchModelView }) {
  const t = useT();
  const effort = m.effort ?? t("API default");
  const usd = (x: number | null | undefined) => (x === null || x === undefined ? DASH : x.toFixed(4));
  return (
    <div className="mt-1 space-y-0.5 text-xs text-ink-3" aria-label={t("Research model")}>
      <div className="flex flex-wrap items-center gap-2">
        <span>{t("Research model {model} · effort {effort} · {transport}", { model: m.model ?? DASH, effort, transport: m.transport })}</span>
        {m.budget_override && <Badge tone="warn">{t("BUDGET ABOVE THE DEFAULT CAP (OPERATOR-APPROVED)")}</Badge>}
        {m.requires_30_day_retention && <Badge tone="neutral">{t("30-DAY RETENTION MODEL")}</Badge>}
      </div>
      <div>
        {t("Budget ≤ {usd} USD · ≤ {calls} calls · ≤ {candidates} candidates · {tokens} output tokens per call", {
          usd: m.max_usd?.toFixed(2) ?? DASH, calls: m.max_calls ?? DASH, candidates: m.max_candidates ?? DASH, tokens: m.max_output_tokens ?? DASH })}
        {m.pricing
          ? <> · {t("priced {input} / {output} USD per million tokens (snapshot of {date})", { input: m.pricing.input_per_mtok, output: m.pricing.output_per_mtok, date: m.pricing.verified_on })}</>
          : <> · {t("priced with the frozen legacy basis")}</>}
      </div>
      {m.budget_override && <div>{t("Override reason: {reason}", { reason: m.budget_override.reason })}</div>}
      {m.calls.length === 0
        ? <div>{t("Request sha256: shown after the first paid call; preview it on the host with maq-api factory generate-preview")}</div>
        : m.calls.map((x, i) => (
          <div key={x.reservation}>
            {t("call {n}: request {sha} · reserved {estimate} USD · cost {cost} USD · {outcome}", {
              n: i + 1, sha: short(x.request_sha256), estimate: usd(x.estimate_usd), cost: usd(x.cost_usd), outcome: t(x.outcome) })}
            {x.thinking_tokens !== null && <> · {t("thinking {thinking} of {output} output tokens", { thinking: x.thinking_tokens, output: x.output_tokens ?? DASH })}</>}
            {x.model_mismatch && <> · <Badge tone="bad">{t("SERVED MODEL DIFFERS: {model}", { model: x.response_model ?? DASH })}</Badge></>}
          </div>
        ))}
    </div>
  );
}

function CampaignResults({ c }: { c: ResearchCampaign }) {
  const r = c.results;
  const t = useT();
  if (!r) return null;
  return (
    <div className="mt-3 space-y-2">
      {r.ranking.length === 0 ? (
        <Notice tone="warn" title="NO QUALIFIED CANDIDATES">{t("No candidate passed all six gate runs with the campaign's DSR basis N = {n}. Nothing is ranked or promoted; no new campaign is started.", { n: r.dsr_basis_n })}</Notice>
      ) : (
        <DataTable rows={r.ranking} rowKey={(x) => String(x.candidate_id)} dense columns={[
          { key: "r", header: "#", cell: (x) => x.rank },
          { key: "s", header: "Candidate", cell: (x) => x.strategy_id },
          { key: "d", header: "Min DSR", cell: (x) => x.key[0]?.toFixed(4) ?? DASH, align: "right" },
        ]} />
      )}
      <DataTable rows={r.results} rowKey={(x) => String(x.candidate_id)} dense columns={[
        { key: "c", header: "Candidate", cell: (x) => x.strategy_id },
        { key: "s", header: "Evaluation", cell: (x) => x.status },
        { key: "v", header: "Verdict (campaign DSR basis)", cell: (x) => x.verdict ? <Badge tone={x.verdict === "PASS" ? "ok" : x.verdict === "FAIL" ? "bad" : "warn"}>{x.verdict}</Badge> : DASH },
        { key: "w", header: "Reason / trial row", cell: (x) => <span className="text-xs">{x.reason ?? (x.trial_row ? t("trial row {n}", { n: x.trial_row }) : DASH)}</span>, wrap: true },
      ]} />
      <div className="text-[11px] text-ink-3">{t("Bundle {bundle} · snapshot {snapshot} · ranking criteria frozen in the snapshot", { bundle: short(r.bundle_sha256), snapshot: short(r.snapshot_sha256) })}</div>
    </div>
  );
}

function CreateCampaign({ data, ask }: { data: ResearchOverview; ask: ReturnType<typeof useReauth>["ask"] }) {
  const templates = data.versions.filter((v) => v.source === "bundled" && v.readiness.label === "BACKTEST READY");
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [template, setTemplate] = useState(templates[0]?.version_id ?? "");
  const servers = Object.entries(templates.find((t) => t.version_id === template)?.readiness.by_server ?? {}).filter(([, ok]) => ok).map(([s]) => s);
  const [server, setServer] = useState(servers[0] ?? "");
  const [account, setAccount] = useState("standard");
  const [aiResearch, setAiResearch] = useState<"excluded" | "eligible_only">("excluded");
  const [context, setContext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const t = useT();
  if (!open) return <Button onClick={() => setOpen(true)}><T>Pre-register a campaign</T></Button>;
  const submit = () => {
    setError(null);
    let research: unknown;
    try {
      research = JSON.parse(context);
    } catch {
      setError("The research context must be the JSON file written by tools/factory/research_context.py.");
      return;
    }
    const strategy = templates.find((t) => t.version_id === template);
    ask({
      title: t("Pre-register {name}", { name }), confirmLabel: "Pre-register",
      detail: t("Fixed before any generation: scope, frozen template, budget (≤ 10 candidates, ≤ 2 calls, ≤ 2 USD), gates, trial-count method, hold-out rule and the AI-research policy ({policy}).", { policy: aiResearch }),
      run: (r) => aiConfig.createCampaign(r, { name, program: strategy?.strategy_id, instrument: "XAUUSD", server,
        account_type: account, template_version_id: template, research_context: research, ai_research: aiResearch }),
      done: () => setOpen(false),
    });
  };
  return (
    <div className="space-y-2 rounded-lg border border-dashed border-line p-3" aria-label={t("Pre-register a campaign")}>
      <div className="text-sm font-medium text-ink"><T>Pre-register a research campaign</T></div>
      <div className="grid gap-2 md:grid-cols-5">
        <label className="text-xs text-ink-3"><T>Name</T><input className={FIELD} value={name} onChange={(e) => setName(e.target.value)} placeholder="campaign-1" /></label>
        <label className="text-xs text-ink-3"><T>Template (frozen sections)</T>
          <select className={FIELD} value={template} onChange={(e) => setTemplate(e.target.value)}>
            {templates.map((t) => <option key={t.version_id} value={t.version_id}>{t.strategy_id} v{t.version}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Broker server</T>
          <select className={FIELD} value={server} onChange={(e) => setServer(e.target.value)}>
            {servers.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Account type</T>
          <select className={FIELD} value={account} onChange={(e) => setAccount(e.target.value)}>
            <option value="standard">standard</option><option value="raw">raw</option>
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Persisted AI research</T>
          <select className={FIELD} value={aiResearch} onChange={(e) => setAiResearch(e.target.value as "excluded" | "eligible_only")}>
            <option value="excluded">{t("excluded")}</option><option value="eligible_only">{t("eligible only (filtered)")}</option>
          </select>
        </label>
      </div>
      <label className="block text-xs text-ink-3"><T>Research context (pre-hold-out dataset statistics, JSON)</T>
        <textarea className={`${FIELD} h-24 font-mono text-[11px]`} value={context} onChange={(e) => setContext(e.target.value)} />
      </label>
      <div className="text-[11px] text-ink-3"><T>Budget ceilings are fixed by the operator decisions: 10 candidates, 2 generation calls, 2.00 USD; indicators EMA20, EMA50, RSI14, ATR14 only.</T></div>
      {error && <p role="alert" className="text-xs text-rose-500">{t(error)}</p>}
      <div className="flex gap-2">
        <Button onClick={() => setOpen(false)}><T>Cancel</T></Button>
        <Button tone="primary" disabled={!name || !template || !server || !context} onClick={submit}><T>Pre-register</T></Button>
      </div>
    </div>
  );
}
