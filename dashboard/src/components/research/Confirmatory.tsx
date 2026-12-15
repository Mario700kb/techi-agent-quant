// G4-C confirmatory governance (techi-g4c/1) inside Advanced Tools -> Factor discovery: the cumulative N_conf ledger,
// the operator's activation (fresh password + code), the pre-registered claims (draft -> register -> approve with a
// fresh password + code) and, v03.21.2, the ONE-TIME execution of an approved claim (techi-g4c-exec/1: every check,
// the exact identities typed back, an irreversible-action warning, a fresh password + code; then progress, the sealed
// verdict and the report). The page never reads span E itself, never promotes and never reaches a broker.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, researchApi } from "../../api/client";
import type { ConfirmatoryClaim, ConfirmatoryExecution, ConfirmatoryProtocolSummary, ConfirmatoryResultSummary, ConfirmatoryView, ResultStats } from "../../api/types";
import { FIELD, type Ask } from "../reauth";
import { Badge, Button, Card, DataTable, KeyValue, Notice, QueryView } from "../ui";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";

const short = (s?: string) => (s ? `${s.slice(0, 12)}…` : DASH);

export type ConfirmatorySection = "confirmatory" | "history";

/** v03.22.0 (U2.4): "confirmatory" = activation, ledger, claims and the pre-execution screen; "history" = the consumed
 * claims with their execution status and sealed results. The claim list polls while a look runs. */
export function ConfirmatoryPanel({ ask, section = "confirmatory", initialClaim = null }: { ask: Ask; section?: ConfirmatorySection; initialClaim?: string | null }) {
  const view = useQuery({
    queryKey: ["confirmatory"], queryFn: api.confirmatory,
    refetchInterval: (q) => (q.state.data?.claims.some((c) => c.status === "looking") ? 10_000 : false),
  });
  const [selected, setSelected] = useState<string | null>(initialClaim);
  return (
    <QueryView query={view}>{(v) => {
      const consumed = v.claims.filter((c) => c.look_claimed_at);
      if (section === "history") {
        const claim = consumed.find((c) => c.key === selected) ?? consumed[0] ?? null;
        return (
          <div className="space-y-4">
            <LedgerCard v={v} />
            {consumed.length === 0 ? <Card title="Confirmatory executions"><p className="text-xs text-ink-3"><T>No confirmatory look has been executed.</T></p></Card> : (
              <Card title="Confirmatory executions">
                <DataTable rows={consumed} rowKey={(c) => c.key} dense onRowClick={(c) => setSelected(c.key)} selected={claim?.key ?? null} columns={[
                  { key: "k", header: "Claim", cell: (c) => <code>{c.key}</code> },
                  { key: "f", header: "Family", cell: (c) => <code>{c.family}</code> },
                  { key: "s", header: "Status", cell: (c) => <Badge tone="neutral">{c.status}</Badge> },
                  { key: "v", header: "Verdict", cell: (c) => c.verdict ? <Badge tone={verdictTone(c.verdict)}>{c.verdict}</Badge> : "" },
                  { key: "t", header: "Authorized", cell: (c) => (c.look_claimed_at ?? "").slice(0, 16).replace("T", " ") },
                ]} />
              </Card>
            )}
            {claim && <LookStatusCard claim={claim} />}
          </div>
        );
      }
      const claim = v.claims.find((c) => c.key === selected) ?? null;
      return (
        <div className="space-y-4">
          <Notice tone="info" title="Confirmatory research (G4-C)"><T>{v.notice}</T></Notice>
          <ActivationCard v={v} ask={ask} />
          <LedgerCard v={v} />
          <Claims v={v} ask={ask} onOpen={setSelected} />
          {claim && (claim.look_claimed_at ? <LookStatusCard claim={claim} /> : <ExecutionCard claim={claim} ask={ask} />)}
        </div>
      );
    }}</QueryView>
  );
}

const EXECUTABLE = ["approved", "looking", "evaluated", "failed"];

function verdictTone(verdict?: string | null): "ok" | "bad" | "warn" | "neutral" {
  return verdict === "pass" ? "ok" : verdict === "fail" ? "bad" : verdict ? "warn" : "neutral";
}

function ProtocolSummary({ p }: { p: ConfirmatoryProtocolSummary }) {
  const t = useT();
  const stats = (p.statistics ?? {}) as Record<string, unknown>;
  return (
    <div className="space-y-3">
      <KeyValue items={[
        [t("Protocol sha256"), <code key="p" className="break-all">{p.protocol_sha256}</code>],
        [t("Engine identity"), <code key="e" className="break-all">{p.engine_sha256}</code>],
        [t("Cost scenarios sha256"), <code key="c" className="break-all">{p.cost_model_sha256}</code>],
        [t("Dataset"), `${p.dataset_id} · ${p.source} ${p.symbol} · ${p.partitions} ${t("months")} (${p.first_partition} … ${p.last_partition}) · ${p.rows.toLocaleString()} ${t("ticks")}`],
        [t("Events"), `${p.primary_events} ${t("primary")} (${Object.entries(p.primary_by_kind).map(([k, n]) => `${k} ${n}`).join(", ")}) + ${p.control_events} ${t("fixed controls")}`],
        [t("Read windows"), `−${p.read_window.pre_s / 3600} h / +${p.read_window.post_s / 60} min · ${p.read_span[0].slice(0, 10)} … ${p.read_span[1].slice(0, 10)}`],
        [t("Family / alpha"), `${String(stats.family_index_expected ?? DASH)} · alpha ${String(stats.alpha ?? DASH)} · DSR ${String(stats.dsr_threshold ?? DASH)} · N_conf ${String(stats.n_conf_after_approval ?? DASH)}`],
        [t("Endpoint"), `${String((p.endpoint ?? {}).statistic ?? DASH)} · ${t("scenario")} ${p.endpoint_scenario} · min T ${String((p.endpoint ?? {}).min_t ?? DASH)}`],
        [t("Parameters"), Object.entries(p.parameters).map(([k, n]) => `${k} ${n}`).join(" · ")],
      ]} />
      <DataTable rows={Object.entries(p.cost_scenarios)} rowKey={([k]) => k} dense columns={[
        { key: "s", header: "Scenario", cell: ([k]) => <code>{k}</code> },
        { key: "sp", header: "Spread (points)", cell: ([, c]) => `${String(c.rebuild_ask_spread_points)} + ${String(c.event_spread_add_points)}`, align: "right" },
        { key: "sl", header: "Slippage (points)", cell: ([, c]) => String(c.slippage_points), align: "right" },
        { key: "la", header: "Latency / cancel (ms)", cell: ([, c]) => `${String(c.latency_ms)} / ${String(c.cancel_latency_ms)}`, align: "right" },
        { key: "co", header: "Commission (USD/oz/side)", cell: ([, c]) => String(c.commission_per_side_price), align: "right" },
        { key: "pt", header: "Point (USD)", cell: ([, c]) => String(c.point), align: "right" },
      ]} />
    </div>
  );
}

function download(name: string, body: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 1)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function ExecutionCard({ claim, ask }: { claim: ConfirmatoryClaim; ask: Ask }) {
  const t = useT();
  const client = useQueryClient();
  const view = useQuery({ queryKey: ["confirmatory-execution", claim.key], queryFn: () => api.confirmatoryExecution(claim.key) });
  const [typed, setTyped] = useState("");
  const [ack, setAck] = useState(false);
  const refresh = () => {
    for (const key of [["confirmatory"], ["confirmatory-execution", claim.key], ["executions"], ["executions-active"]]) void client.invalidateQueries({ queryKey: key });
  };
  return (
    <Card title={t("One-time confirmatory look: {key}", { key: claim.key })} subtitle={t("Not executed")}>
      <QueryView query={view}>{(x: ConfirmatoryExecution) => x.status !== "approved" ? (
        // the authoritative server state moved on (another tab, a refresh, a stale list): never the pre-execution screen
        <Notice tone="warn" title="This claim is no longer awaiting execution">
          {t("The server reports the claim as {status}. Open Execution history and results for its status.", { status: x.status })}
        </Notice>
      ) : (
        <div className="space-y-4">
          {x.protocol ? <ProtocolSummary p={x.protocol} /> : <Notice tone="bad" title="Protocol"><T>This release has no frozen protocol for this claim.</T></Notice>}
          <DataTable rows={x.checks} rowKey={(c) => c.id} dense columns={[
            { key: "o", header: "", cell: (c) => <Badge tone={c.ok ? "ok" : "bad"}>{c.ok ? "OK" : "NO"}</Badge> },
            { key: "i", header: "Check", cell: (c) => <code>{c.id}</code> },
            { key: "d", header: "Detail", cell: (c) => c.detail, wrap: true },
          ]} />
          <div className="space-y-2 rounded-md border border-red-500/60 p-3">
            <Notice tone="bad" title="Irreversible action"><T>{x.warning}</T></Notice>
            <label className="block text-xs text-ink-3">{t("Type the claim key {key} to confirm", { key: claim.key })}
              <input className={FIELD} value={typed} onChange={(e) => setTyped(e.target.value.trim())} />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-2">
              <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
              <T>I understand that span E is consumed once and for all, that N_conf stays counted and that the look is never repeated.</T>
            </label>
            <Button tone="danger" disabled={!x.ready || typed !== claim.key || !ack} onClick={() => {
              ask({ title: t("Execute the one-time confirmatory look of {key}", { key: claim.key }), confirmLabel: "Execute once", danger: true, fresh: true,
                detail: <code className="break-all text-xs">{x.confirm.protocol_sha256}</code>,
                run: (r) => researchApi.confirmatoryExecute(r, claim.key, x.confirm), done: refresh });
            }}><T>Execute One-Time Confirmatory Look</T></Button>
            {!x.ready && <p className="text-xs text-ink-3"><T>Every check must pass before the execution can be authorized.</T></p>}
          </div>
        </div>
      )}</QueryView>
    </Card>
  );
}

const PHASES = [["authorized", "Authorized (claim consumed)"], ["launched", "Running in the isolated sandbox"], ["recorded", "Result sealed and recorded"]] as const;

/** v03.22.0 (U2.1/U2.2): a consumed claim. Never the pre-execution screen; never a second execution. */
function LookStatusCard({ claim }: { claim: ConfirmatoryClaim }) {
  const t = useT();
  const running = claim.status === "looking";
  const monitor = useQuery({ queryKey: ["executions"], queryFn: api.executions, enabled: running, refetchInterval: running ? 10_000 : false });
  const item = monitor.data?.items.find((i) => i.id === `claim:${claim.key}`);
  const recorded = ["evaluated", "failed"].includes(claim.status);
  const summary = useQuery({ queryKey: ["confirmatory-result", claim.key], queryFn: () => api.confirmatoryResultSummary(claim.key), enabled: recorded && Boolean(claim.evidence) });
  const ex = claim.execution;
  const launcher = ex?.launcher;
  const technical = claim.status === "evaluated" || claim.verdict === "inconclusive" ? "completed" : recorded ? "failed" : null;
  const r = claim.result;
  const reached = ex?.phase ? PHASES.findIndex(([p]) => p === ex.phase) : (recorded ? 2 : 0);
  const na = <span className="text-ink-3"><T>Not available</T></span>;
  return (
    <Card title={t("One-time confirmatory look: {key}", { key: claim.key })} subtitle={t("Span E consumed for this claim: permanent")}>
      <div className="space-y-4">
        <ol className="flex flex-wrap gap-2 text-xs" aria-label={t("Execution phases")}>
          {PHASES.map(([p, label], i) => (
            <li key={p} className={`rounded-md px-2 py-1 ${i <= reached ? "bg-sky-500/15 text-ink" : "bg-surface-2 text-ink-3"}`}>
              {i + 1}. {t(label)}{i === reached && running ? ` · ${t("current")}` : ""}
            </li>
          ))}
        </ol>
        <KeyValue items={[
          [t("Authorized"), ex?.authorized_at ? `${ex.authorized_at.slice(0, 19).replace("T", " ")} UTC` : (claim.look_claimed_at ?? DASH)],
          [t("Execution started"), ex?.launched_at ? `${ex.launched_at.slice(0, 19).replace("T", " ")} UTC` : (running ? t("not yet (waiting for the research worker)") : DASH)],
          [t("Recorded"), ex?.recorded_at ? `${ex.recorded_at.slice(0, 19).replace("T", " ")} UTC` : (running ? t("running") : DASH)],
          [t("Elapsed"), item?.elapsed_s != null ? `${Math.round(item.elapsed_s / 60)} min` : (summary.data?.duration_s != null ? `${Math.round(summary.data.duration_s / 60)} min ${Math.round(summary.data.duration_s % 60)} s` : na)],
          [t("Memory (now / peak)"), item?.telemetry ? `${fmtBytes(item.telemetry.memory_current_bytes)} / ${fmtBytes(item.telemetry.memory_peak_bytes)}` : (launcher?.telemetry ? `${t("peak")} ${fmtBytes(launcher.telemetry.memory_peak_bytes)}` : na)],
          [t("Technical outcome"), technical ? <Badge key="t" tone={technical === "completed" ? "ok" : "bad"}>{technical === "completed" ? t("Technical PASS: the frozen protocol ran to the end") : t("Technical FAILURE (not a rejected hypothesis)")}</Badge> : t("running")],
          [t("Statistical verdict"), claim.verdict ? <Badge key="v" tone={verdictTone(claim.verdict)}>{claim.verdict.toUpperCase()}{r?.status === "binding" ? ` · ${t("binding")}` : ""}</Badge> : (running ? t("sealed only when the look ends") : na)],
          [t("Sealed result"), claim.evidence ? <code key="e" className="break-all">{`${claim.evidence.file} · sha256 ${claim.evidence.sha256}`}</code> : na],
          [t("Failure"), claim.failure ?? DASH],
        ]} />
        {r && r.checks && (
          <Notice tone={claim.verdict === "pass" ? "info" : "warn"} title="Why this verdict">
            {t("DSR {dsr} (threshold 0.95) · HAC p {p} (alpha {a}) · mean {dir} · T {n}: {passed} of 3 statistical conditions met.", {
              dsr: (r.dsr ?? 0).toFixed(3), p: (r.hac_p ?? 1).toFixed(4), a: (r.alpha ?? 0).toFixed(4),
              dir: r.checks.direction ? "> 0" : "≤ 0", n: r.t ?? "?", passed: Object.values(r.checks).filter(Boolean).length })}
          </Notice>
        )}
        {summary.data && <ResultSummary s={summary.data} />}
        {recorded && (
          <Button onClick={() => { void api.confirmatoryReport(claim.key).then((body) => download(`${claim.key}-report.json`, body)); }}>
            <T>Download report</T>
          </Button>
        )}
        <p className="text-xs text-ink-3"><T>This claim can never be executed again.</T></p>
      </div>
    </Card>
  );
}

function fmtBytes(v: number | null | undefined): string {
  return v == null ? "–" : v >= 1024 ** 3 ? `${(v / 1024 ** 3).toFixed(2)} GiB` : `${Math.round(v / 1024 ** 2)} MiB`;
}

function ResultSummary({ s }: { s: ConfirmatoryResultSummary }) {
  const t = useT();
  const fmt = (x: ResultStats | null | undefined, k: keyof ResultStats, digits = 3) => (x && x[k] != null ? Number(x[k]).toFixed(digits) : "–");
  const scen = Object.keys(s.scenarios.primary);
  const rows = scen.map((sc) => ({ sc, p: s.scenarios.primary[sc], c: s.scenarios.control[sc] }));
  const breakdown = (o: Record<string, ResultStats | null>) => Object.entries(o).map(([k, v]) => ({ k, v }));
  return (
    <div className="space-y-3">
      <p className="text-xs text-ink-3">{t("{e} of {p} primary events evaluated · {c} fixed controls · refused: {r}", { e: s.evaluated, p: s.primary_events, c: s.controls_evaluated, r: Object.entries(s.refused).map(([k, v]) => `${k} ${v}`).join(", ") || "0" })}</p>
      <DataTable rows={rows} rowKey={(r) => r.sc} dense columns={[
        { key: "s", header: "Cost scenario", cell: (r) => <code>{r.sc}{r.sc === s.endpoint_scenario ? " (endpoint)" : ""}</code> },
        { key: "m", header: "Mean R (events)", cell: (r) => fmt(r.p, "mean_r"), align: "right" },
        { key: "pf", header: "Profit factor", cell: (r) => fmt(r.p, "profit_factor", 2), align: "right" },
        { key: "w", header: "Win rate", cell: (r) => (r.p ? `${(r.p.win_rate * 100).toFixed(1)} %` : "–"), align: "right" },
        { key: "cm", header: "Mean R (controls)", cell: (r) => fmt(r.c, "mean_r"), align: "right" },
      ]} />
      <div className="grid gap-3 md:grid-cols-2">
        <DataTable rows={breakdown(s.by_year)} rowKey={(r) => r.k} dense columns={[
          { key: "k", header: "Year", cell: (r) => r.k },
          { key: "n", header: "n", cell: (r) => r.v?.n ?? "–", align: "right" },
          { key: "m", header: "Mean R", cell: (r) => fmt(r.v, "mean_r"), align: "right" },
          { key: "pf", header: "PF", cell: (r) => fmt(r.v, "profit_factor", 2), align: "right" },
        ]} />
        <DataTable rows={breakdown(s.by_kind)} rowKey={(r) => r.k} dense columns={[
          { key: "k", header: "Release", cell: (r) => r.k },
          { key: "n", header: "n", cell: (r) => r.v?.n ?? "–", align: "right" },
          { key: "m", header: "Mean R", cell: (r) => fmt(r.v, "mean_r"), align: "right" },
          { key: "pf", header: "PF", cell: (r) => fmt(r.v, "profit_factor", 2), align: "right" },
        ]} />
      </div>
      <p className="text-xs text-ink-3"><T>{s.notice}</T></p>
    </div>
  );
}

function ActivationCard({ v, ask }: { v: ConfirmatoryView; ask: Ask }) {
  const t = useT();
  const a = v.acceptance;
  return (
    <Card title="G4-C activation" subtitle={`${a.rule} · ${short(a.sha256)}`}>
      <KeyValue items={[
        [t("Status"), v.binding_active ? t("active (binding)") : t("inactive (advisory)")],
        [t("Statistical acceptance"), a.evidence],
        [t("DSR threshold / lifetime alpha"), `${a.dsr_threshold} / ${a.lifetime_alpha}`],
        [t("HAC method"), a.hac_method],
        [t("Activated"), v.activation?.activated_at ? `${v.activation.activated_at.slice(0, 16)} · ${v.activation.activated_by ?? DASH}` : DASH],
      ]} />
      <p className="mt-2 text-xs text-ink-3"><T>Activation is the operator's decision: it needs a new password and authenticator code. Its only effect: a confirmed claim makes a version eligible for formal PAPER after every other gate and the operator's approval.</T></p>
      <div className="mt-3 flex flex-wrap gap-2">
        {!v.binding_active && <Button tone="primary" onClick={() => ask({ title: t("Activate G4-C (binding confirmatory decisions)"), confirmLabel: "Activate", fresh: true, run: (r) => researchApi.confirmatoryActivation(r, "activate", "operator activation") })}><T>Activate</T></Button>}
        {v.binding_active && <Button tone="danger" onClick={() => ask({ title: t("Deactivate G4-C"), confirmLabel: "Deactivate", danger: true, run: (r) => researchApi.confirmatoryActivation(r, "deactivate", "operator deactivation") })}><T>Deactivate</T></Button>}
      </div>
    </Card>
  );
}

function LedgerCard({ v }: { v: ConfirmatoryView }) {
  const t = useT();
  const l = v.ledger;
  return (
    <Card title="Confirmatory ledger (N_conf)" subtitle={l.rule}>
      <KeyValue items={[
        [t("N_conf (cumulative, never reset)"), String(l.n_conf)],
        [t("Counted claims"), String(l.claims_counted)],
        [t("Alpha spent / lifetime"), `${l.alpha_spent.toFixed(4)} / ${l.lifetime_alpha}`],
        [t("Burned windows"), String(l.burned_windows.length)],
      ]} />
      {l.families.length > 0 && (
        <DataTable rows={l.families} rowKey={(f) => f.family} dense columns={[
          { key: "k", header: "k", cell: (f) => f.index, align: "right" },
          { key: "f", header: "Family", cell: (f) => <code>{f.family}</code> },
          { key: "a", header: "alpha_k", cell: (f) => f.alpha.toFixed(4), align: "right" },
          { key: "u", header: "Units", cell: (f) => f.units, align: "right" },
        ]} />
      )}
    </Card>
  );
}

function Claims({ v, ask, onOpen }: { v: ConfirmatoryView; ask: Ask; onOpen: (key: string) => void }) {
  const t = useT();
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const loadFrozen = () => {
    setError(null);
    void api.confirmatoryFrozen().then((f) => setText(JSON.stringify(f.claim_body, null, 1)))
      .catch(() => setError(t("The frozen claim body could not be loaded.")));
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    let body: Record<string, unknown>;
    try {
      body = JSON.parse(text) as Record<string, unknown>;
    } catch {
      setError(t("Not valid JSON."));
      return;
    }
    setError(null);
    ask({ title: t("Create a confirmatory claim draft (counts nothing yet)"), confirmLabel: "Create draft", run: (r) => researchApi.createConfirmatoryClaim(r, body) });
  };
  const act = (c: ConfirmatoryClaim, action: "register" | "approve" | "cancel") => ask({
    title: action === "approve" ? t("Approve {key}: it counts in N_conf from now and allows its one look", { key: c.key })
      : action === "register" ? t("Register {key}: the pre-registration is sealed", { key: c.key }) : t("Cancel {key}", { key: c.key }),
    confirmLabel: action === "approve" ? "Approve" : action === "register" ? "Register" : "Cancel claim",
    fresh: action === "approve", danger: action === "cancel",
    run: (r) => researchApi.confirmatoryAction(r, c.key, action),
  });
  return (
    <Card title="Confirmatory claims">
      {v.claims.length === 0 ? <p className="text-xs text-ink-3"><T>No confirmatory claim yet.</T></p> : (
        <DataTable rows={v.claims} rowKey={(c) => c.key} dense columns={[
          { key: "k", header: "Claim", cell: (c) => <code>{c.key}</code> },
          { key: "f", header: "Family", cell: (c) => <code>{c.family}</code> },
          { key: "s", header: "Status", cell: (c) => <Badge tone={c.status === "approved" ? "accent" : c.verdict ? verdictTone(c.verdict) : "neutral"}>{c.verdict ? `${c.status} · ${c.verdict}` : c.status}</Badge> },
          { key: "p", header: "Pre-registration", cell: (c) => <code>{short(c.preregistration_sha256)}</code> },
          { key: "h", header: "Hypothesis", cell: (c) => c.hypothesis, wrap: true },
          { key: "a", header: "", cell: (c) => (
            <div className="flex gap-1">
              {c.status === "draft" && <Button onClick={() => act(c, "register")}><T>Register</T></Button>}
              {c.status === "registered" && <Button tone="primary" onClick={() => act(c, "approve")}><T>Approve</T></Button>}
              {EXECUTABLE.includes(c.status) && <Button onClick={() => onOpen(c.key)}><T>Execution</T></Button>}
              {["draft", "registered", "approved"].includes(c.status) && <Button tone="danger" onClick={() => act(c, "cancel")}><T>Cancel</T></Button>}
            </div>
          ) },
        ]} />
      )}
      <form className="mt-3 space-y-2" onSubmit={submit}>
        <label className="block text-xs text-ink-3"><T>Claim body (the prepared, frozen JSON; never edited here)</T>
          <textarea className={`${FIELD} h-28 font-mono text-xs`} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        {error && <p className="text-xs text-red-500">{error}</p>}
        <div className="flex gap-2">
          <Button type="button" onClick={loadFrozen}><T>Load the frozen R013-EV claim</T></Button>
          <Button type="submit" disabled={!text.trim()}><T>Create draft</T></Button>
        </div>
      </form>
    </Card>
  );
}
