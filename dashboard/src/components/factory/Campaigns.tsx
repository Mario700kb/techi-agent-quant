// Strategy Factory research campaigns (v03.4, Phase D): pre-registration, registration and freeze
// (password + authenticator code), the snapshot and the recorded results. Paid AI generation, the
// snapshot and the offline evaluation are host commands on purpose; this page says so instead of
// pretending to run them. No control here evaluates, trades or sends an order.
import { useState } from "react";
import { aiConfig } from "../../api/client";
import type { ResearchCampaign, ResearchOverview } from "../../api/types";
import { DASH } from "../../lib/format";
import { FIELD, useReauth } from "../reauth";
import { Badge, Button, Card, DataTable, EmptyState, Notice } from "../ui";

function short(hash: string | null | undefined): string {
  return hash ? `${hash.slice(0, 12)}…` : DASH;
}

/** The research the generator was (or will be) allowed to see, from the pre-registration and the snapshot. */
export function researchSources(c: ResearchCampaign): string {
  const policy = c.ai_research_effective === "excluded"
    ? `persisted AI analyses excluded${c.ai_research === null ? " (not pre-registered before v03.4.1: treated as excluded)" : " (pre-registered)"}`
    : "persisted AI analyses that pass the hold-out and account-state filter";
  const s = c.snapshot?.research_sources;
  if (!s) return `pre-hold-out dataset statistics, recorded trials of the program; ${policy}`;
  const trials = s.exploratory_trials.length ? s.exploratory_trials.join(", ") : "none";
  return `${s.dataset_statistics.length} pre-hold-out dataset statistics, trials ${trials}, ${s.ai_research_refs.length} AI references; ${policy} (frozen in the snapshot)`;
}

/** Where a campaign stands, and the one next step (with who performs it). */
function nextStep(c: ResearchCampaign): { label: string; detail: string } {
  const accepted = c.lifecycle?.accepted ?? 0;
  if (!c.budget.frozen && accepted > 0) return { label: "Register candidates", detail: "registers the accepted AI candidates and checks their inherited evidence" };
  if (!c.budget.frozen && (c.lifecycle?.evidence_checked ?? 0) > 0) return { label: "Freeze campaign", detail: "freezes every candidate before any evaluation" };
  if (!c.budget.frozen) return { label: "AI generation (host)", detail: "maq-api factory generate --campaign … --confirm-paid-call (paid, operator-confirmed)" };
  if (!c.snapshot) return { label: "Snapshot (host)", detail: "maq-api factory campaign-snapshot --campaign … --engine-commit … --execute" };
  if (!c.results) return { label: "Offline evaluation (workstation)", detail: "tools/factory/run_campaign.py, then maq-api factory record-campaign" };
  return { label: "Results recorded", detail: c.results.label };
}

export function CampaignPanel({ data }: { data: ResearchOverview }) {
  const reauth = useReauth(false, [["factory-research"]]);
  return (
    <Card title="Research campaigns" subtitle="Pre-registered, budgeted, frozen before evaluation; results recorded once">
      {reauth.dialog}
      <div className="space-y-4">
        {data.campaigns.length === 0 && <EmptyState compact title="No research campaign yet">Pre-register one below.</EmptyState>}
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
                {c.snapshot && <Badge tone="info">SNAPSHOT {short(c.snapshot.sha256)}</Badge>}
                {c.results && <Badge tone={c.results.label === "NO QUALIFIED CANDIDATES" ? "warn" : "ok"}>{c.results.label}</Badge>}
                <span className="text-xs text-ink-3">{c.server} · {c.model ?? DASH} · {Object.entries(c.lifecycle ?? {}).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ") || "no candidates"}</span>
              </div>
              <div className="mt-2 grid gap-1 text-xs text-ink-3 md:grid-cols-2">
                <span>Pre-registration {short(c.preregistration_sha256)} · prior N {c.prior_runs_at_creation ?? DASH}</span>
                <span>{c.snapshot ? `DSR basis N = ${c.snapshot.dsr_basis_n} (${c.snapshot.historical_trial_count} historical + ${c.snapshot.planned_trial_count} planned) · engine ${c.snapshot.engine_commit.slice(0, 12)}` : "DSR basis fixed at the snapshot"}</span>
              </div>
              <div className="mt-1 text-xs text-ink-3">
                Research sources: {researchSources(c)}
              </div>
              {c.generator && c.generator.calls.length > 0 && (
                <div className="mt-1 text-xs text-ink-3">
                  Generator: {c.generator.calls.map((g, i) => `call ${i + 1} ${g.version}${g.structured_output ? " (structured output)" : ""}`).join(" · ")}
                  {c.generator.change && <> · change to {c.generator.change.to} recorded: {c.generator.change.reason}</>}
                </div>
              )}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <span className="text-xs text-ink-2">Next: <b>{step.label}</b> — <span className="text-ink-3">{step.detail}</span></span>
                {!c.budget.frozen && accepted > 0 && (
                  <Button onClick={() => reauth.ask({ title: `Register candidates of ${c.name}`, confirmLabel: "Register",
                    detail: "Each accepted candidate becomes an immutable research version; its evidence is checked. This never grants trading eligibility.",
                    run: (r) => aiConfig.registerCandidates(r, c.name) })}>Register candidates</Button>
                )}
                {!c.budget.frozen && accepted === 0 && (c.lifecycle?.evidence_checked ?? 0) > 0 && (
                  <Button onClick={() => reauth.ask({ title: `Freeze ${c.name}`, confirmLabel: "Freeze", danger: true,
                    detail: "Freezing is final: no candidate can be added or changed afterwards.",
                    run: (r) => aiConfig.freezeCampaign(r, c.name) })}>Freeze campaign</Button>
                )}
              </div>
              {c.results && <CampaignResults c={c} />}
            </div>
          );
        })}
        <CreateCampaign data={data} ask={reauth.ask} />
      </div>
    </Card>
  );
}

function CampaignResults({ c }: { c: ResearchCampaign }) {
  const r = c.results;
  if (!r) return null;
  return (
    <div className="mt-3 space-y-2">
      {r.ranking.length === 0 ? (
        <Notice tone="warn" title="NO QUALIFIED CANDIDATES">No candidate passed all six gate runs with the campaign's DSR basis N = {r.dsr_basis_n}. Nothing is ranked or promoted; no new campaign is started.</Notice>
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
        { key: "w", header: "Reason / trial row", cell: (x) => <span className="text-xs">{x.reason ?? (x.trial_row ? `trial row ${x.trial_row}` : DASH)}</span>, wrap: true },
      ]} />
      <div className="text-[11px] text-ink-3">Bundle {short(r.bundle_sha256)} · snapshot {short(r.snapshot_sha256)} · ranking criteria frozen in the snapshot</div>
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
  if (!open) return <Button onClick={() => setOpen(true)}>Pre-register a campaign</Button>;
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
      title: `Pre-register ${name}`, confirmLabel: "Pre-register",
      detail: `Fixed before any generation: scope, frozen template, budget (≤ 10 candidates, ≤ 2 calls, ≤ 2 USD), gates, trial-count method, hold-out rule and the AI-research policy (${aiResearch}).`,
      run: (r) => aiConfig.createCampaign(r, { name, program: strategy?.strategy_id, instrument: "XAUUSD", server,
        account_type: account, template_version_id: template, research_context: research, ai_research: aiResearch }),
      done: () => setOpen(false),
    });
  };
  return (
    <div className="space-y-2 rounded-lg border border-dashed border-line p-3" aria-label="Pre-register a campaign">
      <div className="text-sm font-medium text-ink">Pre-register a research campaign</div>
      <div className="grid gap-2 md:grid-cols-5">
        <label className="text-xs text-ink-3">Name<input className={FIELD} value={name} onChange={(e) => setName(e.target.value)} placeholder="campaign-1" /></label>
        <label className="text-xs text-ink-3">Template (frozen sections)
          <select className={FIELD} value={template} onChange={(e) => setTemplate(e.target.value)}>
            {templates.map((t) => <option key={t.version_id} value={t.version_id}>{t.strategy_id} v{t.version}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Broker server
          <select className={FIELD} value={server} onChange={(e) => setServer(e.target.value)}>
            {servers.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">Account type
          <select className={FIELD} value={account} onChange={(e) => setAccount(e.target.value)}>
            <option value="standard">standard</option><option value="raw">raw</option>
          </select>
        </label>
        <label className="text-xs text-ink-3">Persisted AI research
          <select className={FIELD} value={aiResearch} onChange={(e) => setAiResearch(e.target.value as "excluded" | "eligible_only")}>
            <option value="excluded">excluded</option><option value="eligible_only">eligible only (filtered)</option>
          </select>
        </label>
      </div>
      <label className="block text-xs text-ink-3">Research context (pre-hold-out dataset statistics, JSON)
        <textarea className={`${FIELD} h-24 font-mono text-[11px]`} value={context} onChange={(e) => setContext(e.target.value)} />
      </label>
      <div className="text-[11px] text-ink-3">Budget ceilings are fixed by the operator decisions: 10 candidates, 2 generation calls, 2.00 USD; indicators EMA20, EMA50, RSI14, ATR14 only.</div>
      {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
      <div className="flex gap-2">
        <Button onClick={() => setOpen(false)}>Cancel</Button>
        <Button tone="primary" disabled={!name || !template || !server || !context} onClick={submit}>Pre-register</Button>
      </div>
    </div>
  );
}
