import { T, TN, translate, useT, type Vars } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bot, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError, api } from "../api/client";
import { useAnalysisConfig, useAnalysisRequests } from "../api/hooks";
import type { AnalysisConfigView, AnalysisMode, AnalysisRequestCreated, AnalysisRequestView } from "../api/types";
import { formatDuration, formatNumber, titleCase } from "../lib/format";
import { Badge, Button, Card, cx, DataTable, EmptyState, Modal, Notice, QueryView, StatusPill, Timestamp } from "./ui";

const ACTIVE = new Set(["queued", "running"]);

const STATUS_HINT: Record<number, string> = {
  403: "Not allowed by the server configuration.",
  404: "The request no longer exists.",
  409: "Not possible right now.",
  410: "The confirmation code expired; create a new request.",
  422: "The request was not valid.",
  500: "The API failed; see System Health for the error.",
};

export function errorMessage(error: unknown, t: (text: string, vars?: Vars) => string = (text, vars) => translate("en", text, vars),
  st: (text: string) => string = (text) => text): string {
  if (error instanceof ApiError) {
    const detail = error.detail as { detail?: { message?: string } | Array<{ msg?: string }> } | null;
    const inner = detail?.detail;
    if (inner && !Array.isArray(inner) && inner.message) return st(inner.message);
    if (Array.isArray(inner) && inner[0]?.msg) return inner[0].msg;
    const hint = STATUS_HINT[error.status];
    return hint ? t(hint) : t("The API answered HTTP {status}.", { status: error.status });
  }
  return t("The API is not reachable. Is maq-api running?");
}

function newKey(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
  return `ui-${random.replace(/[^A-Za-z0-9_-]/g, "")}`.slice(0, 64);
}

/** Operator-controlled AI analysis. Analysis is not trading authorization. */
export function AnalysisPanel() {
  const config = useAnalysisConfig();
  return (
    <Card
      title="Operator analysis"
      subtitle="Run the research agents on demand. Results are recorded; nothing is sent to a broker."
      actions={<Bot className="size-4 text-sky-400" aria-hidden />}
    >
      <QueryView query={config}>{(data) => <AnalysisForm config={data} />}</QueryView>
    </Card>
  );
}

function AnalysisForm({ config }: { config: AnalysisConfigView }) {
  const st = useServerText();
  const t = useT();
  const client = useQueryClient();
  const prefs = config.preferences;
  const [instrument, setInstrument] = useState(config.instruments[0] ?? "EURUSD");
  const [timeframe, setTimeframe] = useState(prefs.default_timeframe);
  const [mode, setMode] = useState<AnalysisMode>(prefs.default_mode);
  const [agents, setAgents] = useState<string[]>(prefs.default_agents.length ? prefs.default_agents : ["gpt", "claude", "gemini", "deepseek"]);
  const [pending, setPending] = useState<AnalysisRequestCreated | null>(null);
  const [replayed, setReplayed] = useState(false);
  // One key per submission: a double click or a network retry returns the same request.
  const submissionKey = useRef(newKey());
  useEffect(() => {
    if (!config.instruments.includes(instrument) && config.instruments[0]) setInstrument(config.instruments[0]);
  }, [config.instruments, instrument]);

  const selected = config.modes.find((m) => m.id === mode);
  const paid = Boolean(selected?.paid);
  const usable = (id: string) => !paid || Boolean(config.agents.find((a) => a.id === id)?.selectable);
  const chosen = agents.filter((a) => a !== "trading" && usable(a));
  const create = useMutation({
    mutationFn: () => api.createAnalysis({ instrument, timeframe, mode, agents: chosen }, submissionKey.current),
    onSuccess: (request) => {
      setReplayed(request.replayed);
      if (request.state === "awaiting_confirmation" && request.confirmation_code) setPending(request);
      submissionKey.current = newKey(); // the next submission is a new request
      void client.invalidateQueries();
    },
  });
  const busy = config.active_request !== null;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate();
  };
  const field = "mt-1 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-sky-500 focus:outline-none";
  return (
    <div className="space-y-3">
      <Notice tone="warn" title="AI analysis is not trading authorization">{st(config.notice)}</Notice>
      {!config.paid_enabled && (
        <Notice tone="neutral" title="Paid analysis is disabled">
          <TN text="Research runs call real AI providers and can cost money. The operator enables them on the API server with {env}. The free offline simulation is always available."
            nodes={{ env: <code>MAQ_API_ENABLE_PAID_ANALYSIS=1</code> }} />
        </Notice>
      )}
      <form onSubmit={submit} aria-label={t("Analysis request")} className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        <label className="text-xs text-ink-3"><T>Instrument</T>
          <select className={field} value={instrument} onChange={(e) => setInstrument(e.target.value)}>
            {config.instruments.map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Timeframe</T>
          <select className={field} value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
            {config.timeframes.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <fieldset className="text-xs text-ink-3 md:col-span-2">
          <legend><T>Mode</T></legend>
          <div className="mt-1 grid gap-2 sm:grid-cols-2">
            {config.modes.map((m) => (
              <label key={m.id} className={cx("flex cursor-pointer gap-2 rounded-md border p-2", mode === m.id ? "border-sky-500/60 bg-sky-500/5" : "border-line", !m.available && "opacity-60")}>
                <input type="radio" name="mode" value={m.id} checked={mode === m.id} onChange={() => setMode(m.id)} disabled={!m.available} className="mt-0.5" />
                <span>
                  <span className="flex flex-wrap items-center gap-1 text-sm text-ink">{m.label} {m.paid ? <Badge tone="warn"><T>MAY COST MONEY</T></Badge> : <Badge tone="ok"><T>FREE</T></Badge>}</span>
                  <span className="block text-[11px] text-ink-3">{st(m.available ? m.description : m.reason)}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="text-xs text-ink-3 md:col-span-2 xl:col-span-4">
          <legend><T>Agents</T></legend>
          <div className="mt-1 flex flex-wrap gap-2">
            {config.agents.map((a) => {
              const disabled = a.id === "trading" || (paid && !a.selectable);
              return (
                <label key={a.id} title={a.reason ? st(a.reason) : undefined} className={cx("flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-sm", disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer text-ink")}>
                  <input
                    type="checkbox"
                    disabled={disabled}
                    checked={!disabled && agents.includes(a.id)}
                    onChange={(e) => setAgents(e.target.checked ? [...agents, a.id] : agents.filter((x) => x !== a.id))}
                  />
                  {a.display_name}
                </label>
              );
            })}
          </div>
          {paid && config.agents.some((a) => a.id !== "trading" && !a.selectable) && (
            <p className="mt-1 text-[11px] text-ink-3"><T>Greyed-out agents are not configured on the API server (hover for the reason).</T></p>
          )}
        </fieldset>
        <div className="flex flex-wrap items-center gap-3 md:col-span-2 xl:col-span-4">
          <Button type="submit" tone="primary" disabled={create.isPending || busy || chosen.length === 0 || !selected?.available}>
            {paid ? "Request paid analysis…" : "Run offline simulation"}
          </Button>
          <span className="text-[11px] text-ink-3">{t("Market data: {data}", { data: config.market_data })}</span>
          {busy && <Badge tone="info">{t("A run is {state}", { state: t(config.active_request?.state ?? "") })}</Badge>}
          {create.isError && <span className="text-xs text-rose-500" role="alert">{errorMessage(create.error, t, st)}</span>}
          {replayed && <span className="text-xs text-amber-500" role="status"><T>Already submitted: the existing request was returned and nothing new was started.</T></span>}
        </div>
      </form>
      {config.active_request && <RunProgress request={config.active_request} />}
      {pending && <ConfirmDialog request={pending} onClose={() => setPending(null)} />}
    </div>
  );
}

function RunProgress({ request }: { request: AnalysisRequestView }) {
  const agents = Object.entries(request.progress?.agents ?? {});
  return (
    <div className="rounded-lg border border-sky-500/30 bg-sky-500/5 p-3" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2 text-sm text-ink">
        <StatusPill state={request.state} /> {titleCase(request.mode)} · {request.instrument} {request.timeframe}
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {agents.map(([agent, state]) => (
          <span key={agent} className="inline-flex items-center gap-1 rounded bg-surface px-2 py-0.5 text-xs">
            <span className="font-mono">{agent}</span> <StatusPill state={state} />
          </span>
        ))}
      </div>
    </div>
  );
}

function ConfirmDialog({ request, onClose }: { request: AnalysisRequestCreated; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const [code, setCode] = useState("");
  const [ack, setAck] = useState(false);
  const confirm = useMutation({
    mutationFn: () => api.confirmAnalysis(request.id, code.trim().toUpperCase(), ack),
    onSuccess: () => {
      void client.invalidateQueries();
      onClose();
    },
  });
  const discard = useMutation({
    mutationFn: () => api.discardAnalysis(request.id),
    onSuccess: () => {
      void client.invalidateQueries();
      onClose();
    },
  });
  const agents = request.agents.ids ?? [];
  return (
    <Modal title="Confirm a paid AI analysis" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <div className="flex gap-2 rounded-md bg-amber-500/10 p-2 text-xs text-amber-700 ring-1 ring-amber-500/30 dark:text-amber-200">
          <ShieldAlert className="size-4 shrink-0" aria-hidden />
          <span>
            <TN text="This calls {n} AI provider(s) once each ({agents}) and may cost money. There are no automatic retries; each call has its own timeout. Market data must be FRESH at confirmation or nothing is sent. The result is analysis only — it cannot place an order."
              nodes={{ n: <strong>{request.paid_calls}</strong>, agents: agents.join(", ") }} />
          </span>
        </div>
        <dl className="grid grid-cols-2 gap-1 text-xs">
          <dt className="text-ink-3"><T>Instrument</T></dt><dd className="text-ink">{request.instrument} · {request.timeframe}</dd>
          <dt className="text-ink-3"><T>Estimated cost</T></dt>
          <dd className="text-ink">{request.estimated_cost_usd === null ? t("unknown (set per-call estimates in Settings)") : t("~{cost} (operator estimate)", { cost: `$${formatNumber(request.estimated_cost_usd, 3)}` })}</dd>
          <dt className="text-ink-3"><T>Code expires</T></dt><dd className="text-ink"><Timestamp iso={request.confirmation_expires_at} relative={false} /></dd>
          {request.provenance?.agents?.map((a) => (
            <span key={a.agent} className="contents"><dt className="text-ink-3">{t("Timeout · {agent}", { agent: a.agent })}</dt><dd className="text-ink">{a.timeout_seconds}s</dd></span>
          ))}
        </dl>
        <div className="rounded-md border border-line p-2 text-center">
          <div className="text-[11px] uppercase tracking-wider text-ink-3"><T>One-time confirmation code</T></div>
          <div className="font-mono text-2xl font-bold tracking-[0.3em] text-ink" data-testid="confirmation-code">{request.confirmation_code}</div>
        </div>
        <label className="block text-xs text-ink-3"><T>Type the code to confirm</T>
          <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" className="mt-1 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 font-mono text-sm uppercase tracking-widest text-ink" />
        </label>
        <label className="flex items-start gap-2 text-xs text-ink-2">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5" />
          <T>I understand this run may incur AI provider costs and is not a trading authorization.</T>
        </label>
        {confirm.isError && <p className="text-xs text-rose-500" role="alert">{errorMessage(confirm.error, t, st)}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <Button onClick={() => discard.mutate()} disabled={discard.isPending}><T>Discard request</T></Button>
          <Button tone="danger" onClick={() => confirm.mutate()} disabled={!ack || code.trim().length < 6 || confirm.isPending}>
            <T>Confirm and run</T>
          </Button>
        </div>
      </div>
    </Modal>
  );
}

const filterSelect = "rounded-md border border-line bg-surface-2 px-2 py-1 text-xs";

export function AnalysisHistory({ limit }: { limit?: number }) {
  const t = useT();
  const config = useAnalysisConfig();
  const requests = useAnalysisRequests(Boolean(config.data?.active_request));
  const [modeFilter, setModeFilter] = useState("");
  const [stateFilter, setStateFilter] = useState("");
  return (
    <Card
      title="Analysis history"
      subtitle="Every operator request and its lifecycle (results are never overwritten)"
      padded={false}
      actions={
        <div className="flex gap-1.5">
          <select aria-label={t("History mode")} className={filterSelect} value={modeFilter} onChange={(e) => setModeFilter(e.target.value)}>
            <option value="">{t("All modes")}</option>
            <option value="research">{t("Research (real AI)")}</option>
            <option value="offline_simulation">{t("Simulation")}</option>
          </select>
          <select aria-label={t("History state")} className={filterSelect} value={stateFilter} onChange={(e) => setStateFilter(e.target.value)}>
            <option value="">{t("Any state")}</option>
            {["completed", "partial", "failed", "interrupted", "awaiting_confirmation", "discarded", "expired"].map((s) => <option key={s} value={s}>{t(titleCase(s))}</option>)}
          </select>
        </div>
      }
    >
      <QueryView query={requests}>
        {(all) => {
          const rows = all.filter((r) => (!modeFilter || r.mode === modeFilter) && (!stateFilter || r.state === stateFilter));
          return (
          <DataTable
            rows={limit ? rows.slice(0, limit) : rows}
            rowKey={(r) => r.id}
            empty={<EmptyState title="No operator analysis yet"><T>Start an offline simulation or, once enabled, a paid research run.</T></EmptyState>}
            columns={[
              { key: "when", header: "Requested", cell: (r) => <Timestamp iso={r.created_at} /> },
              { key: "what", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument} <span className="text-ink-3">{r.timeframe}</span></span> },
              { key: "mode", header: "Mode", cell: (r) => <Badge tone={r.mode === "research" ? "warn" : "ok"}>{r.mode === "research" ? t("RESEARCH") : t("SIMULATION")}</Badge> },
              { key: "state", header: "State", cell: (r) => <StatusPill state={r.state} /> },
              { key: "agents", header: "Agents", cell: (r) => <span className="font-mono text-xs">{(r.agents.ids ?? []).join(", ")}</span>, hideBelow: "md" },
              { key: "duration", header: "Duration", align: "right", cell: (r) => <span className="num text-xs">{r.duration_ms === null ? "—" : formatDuration(r.duration_ms / 1000)}</span>, hideBelow: "sm" },
              { key: "data", header: "Data", cell: (r) => <span className="text-xs" title={r.provenance?.market_data?.label}>{dataLabel(r, t)}</span>, hideBelow: "lg" },
              { key: "error", header: "Errors", wrap: true, cell: (r) => <span className="text-xs text-rose-500">{r.error ?? ""}</span>, hideBelow: "lg" },
              { key: "run", header: "Result", cell: (r) => (r.run_id ? <Link to={`/runs/${r.run_id}`} className="text-xs text-accent hover:underline"><T>Open →</T></Link> : <span className="text-xs text-ink-3">—</span>) },
            ]}
          />
          );
        }}
      </QueryView>
    </Card>
  );
}

function dataLabel(request: AnalysisRequestView, t: (text: string) => string): string {
  const kind = request.provenance?.market_data?.kind;
  if (kind === "live_demo") return t("Live DEMO");
  if (kind === "historical_demo") return t("Historical DEMO");
  if (kind === "synthetic" || request.data_source === "synthetic" || request.data_source === "simulated") return t("Synthetic");
  return request.data_source ?? "—";
}

export function isActive(request: AnalysisRequestView | null | undefined): boolean {
  return Boolean(request && ACTIVE.has(request.state));
}
