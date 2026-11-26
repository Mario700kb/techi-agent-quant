// Strategy Factory SF-1: declarative strategy versions, their open decisions and spread profiles.
// Research only: no backtest, no PAPER, no order is started from this page.
// v03.4.5: seven linkable tabs (?tab=); every panel reuses the existing cards and recorded data only.
import { useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { aiConfig } from "../api/client";
import { useFactoryCostProfile, useFactoryCostProfiles, useFactoryResearch, useFactoryStrategies, useFactoryVersion, useOverview } from "../api/hooks";
import type { FactoryBundled, FactoryCondition, FactoryRegistered, FactoryServerStatus, FactorySpec, ResearchOverview } from "../api/types";
import { CostProfilesPanel, ResearchLabPanel } from "../components/factory/Lab";
import { MarketCostEfficiency } from "../components/factory/MarketResearch";
import { BacktestsPanel, CampaignsPanel, EvidencePanel, OverviewPanel, ResearchPanel, type Go } from "../components/factory/Panels";
import { LifecycleCard, ManagerNotice, ManagerPanel } from "../components/factory/Manager";
import { CostProfiles, StatusTriple, VersionStatuses } from "../components/factory/Research";
import { TabBar, TabPanels, useSearchParam, useTab, type TabDef } from "../components/factory/Tabs";
import { errorText } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, Grid, KeyValue, Notice, PageHeader, QueryView, Stat, Timestamp } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";

const INSTRUMENTS = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY"];

/** A fraction as a percent with as many decimals as the value has (0.0025 -> "0.25%", 0.02 ->
 * "2%"), up to 4; never rounds a small risk to "0%" (SF-1 review, 2026-11-23). */
export function exactPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  const pct = value * 100;
  for (let digits = 0; digits <= 4; digits++) {
    const text = pct.toFixed(digits);
    if (Math.abs(Number(text) - pct) < 1e-9) return `${text}%`;
  }
  return `${pct.toFixed(4)}%`;
}

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "research", label: "Research" },
  { id: "campaigns", label: "Campaigns" },
  { id: "lab", label: "Research Lab" },
  { id: "cost-profiles", label: "Cost Profiles" },
  { id: "strategies", label: "Strategies" },
  { id: "manager", label: "Strategy Manager" },
  { id: "backtests", label: "Backtests" },
  { id: "market-costs", label: "Market Costs" },
  { id: "evidence", label: "Evidence" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];

/** A panel that needs GET /factory/research (one shared query, refreshed every minute). */
function WithResearch({ children }: { children: (data: ResearchOverview) => ReactNode }) {
  const query = useFactoryResearch();
  return <QueryView query={query}>{children}</QueryView>;
}

export function FactoryPage() {
  const [tab, setTab] = useTab(TABS);
  const go: Go = (id, extra) => setTab(TABS.find((t) => t.id === id)?.id ?? "overview", extra);
  return (
    <>
      <PageHeader title="Strategy Factory" description="Research only: strategy versions, their open decisions and real costs. Nothing here backtests, opens a PAPER position or sends an order." />
      <TabBar tabs={TABS} selected={tab} onSelect={(id) => setTab(id)} label="Strategy Factory sections" idPrefix="factory" />
      <TabPanels tabs={TABS} selected={tab} idPrefix="factory" render={(id: TabId) => {
        switch (id) {
          case "overview": return <WithResearch>{(data) => <OverviewPanel data={data} go={go} />}</WithResearch>;
          case "research": return <WithResearch>{(data) => <ResearchPanel data={data} go={go} />}</WithResearch>;
          case "campaigns": return <WithResearch>{(data) => <CampaignsPanel data={data} />}</WithResearch>;
          case "lab": return <WithResearch>{(data) => <ResearchLabPanel data={data} />}</WithResearch>;
          case "cost-profiles": return <CostProfilesPanel />;
          case "strategies": return <StrategiesPanel go={go} />;
          case "manager": return <div className="space-y-3"><ManagerNotice /><ManagerPanel /></div>;
          case "backtests": return <WithResearch>{(data) => <BacktestsPanel data={data} />}</WithResearch>;
          case "market-costs": return <MarketCostsPanel />;
          case "evidence": return <WithResearch>{(data) => <EvidencePanel data={data} />}</WithResearch>;
        }
      }} />
    </>
  );
}

// ------------------------------------------------------------------------------------------ Strategies
/** Version statuses (research), the registry of bundled files and one selected version (?version=). */
function StrategiesPanel({ go }: { go: Go }) {
  const [selected, setSelected] = useSearchParam("version");
  const research = useFactoryResearch();
  return (
    <div className="space-y-4">
      <Notice tone="info" title="SF-1: research records only">
        <T>A version is immutable: its id is the hash of its content. A version with an open decision cannot be backtested; each decision makes a new version.</T>
      </Notice>
      <Grid className="xl:grid-cols-3">
        <div className="min-w-0 xl:col-span-2">
          <QueryView query={research}>{(data) => <VersionStatuses versions={data.versions} selected={selected} onSelect={(id) => setSelected(id)} />}</QueryView>
        </div>
        <VersionSummary id={selected} data={research.data} go={go} />
      </Grid>
      {selected && <LifecycleCard id={selected} registered={Boolean(research.data?.versions.some((v) => v.version_id === selected))} />}
      <VersionsCard selected={selected} onSelect={(id) => setSelected(id)} />
      {selected && <VersionDetail id={selected} />}
    </div>
  );
}

/** The selected version's identity and its three statuses, kept apart (never one merged status). */
function VersionSummary({ id, data, go }: { id: string | null; data: ResearchOverview | undefined; go: Go }) {
  const t = useT();
  const detail = useFactoryVersion(id);
  if (!id) {
    return <Card title="Version detail"><EmptyState compact title="No version selected">{t("Select a version to see its rules and open decisions.")}</EmptyState></Card>;
  }
  const v = data?.versions.find((x) => x.version_id === id);
  const d = detail.data;
  const trials = data?.backtests.filter((b) => b.version_id === id) ?? [];
  const campaign = v?.campaign ?? trials.find((b) => b.campaign)?.campaign ?? null;
  const instrument = v?.instrument ?? d?.instrument;
  const timeframe = v?.timeframe ?? d?.timeframe;
  const servers = Object.entries(v?.readiness.by_server ?? {}).sort(([a], [b]) => a.localeCompare(b));
  const name = v ? `${v.strategy_id} v${v.version}` : d ? `${d.strategy_id} v${d.version}` : id.slice(0, 12);
  return (
    <Card title="Version detail" subtitle={name}
      actions={v?.outcome.trial_row ? <Button onClick={() => go("backtests", { trial: String(v.outcome.trial_row) })}>{t("Trial row {n}", { n: v.outcome.trial_row })}</Button> : undefined}>
      <div className="space-y-3">
        {v && <StatusTriple v={v} />}
        <KeyValue items={[
          ["Version id", <span className="font-mono text-[11px]" title={id}>{id.slice(0, 16)}…</span>],
          ["Source", v?.source ?? (d?.source_file?.startsWith("generated:") ? "generated" : d ? "bundled" : DASH)],
          ["Source campaign", campaign ?? <span className="text-ink-3">{v?.source === "bundled" ? t("none (bundled file)") : DASH}</span>],
          ["Market", instrument && timeframe ? `${instrument} · ${timeframe}` : DASH],
          ["Status", v?.status ?? d?.status ?? DASH],
          ["Eligibility reason", v ? <span className="text-xs">{v.eligibility.reason}</span> : DASH],
          ["Backtest trials", trials.length ? trials.map((b) => `#${b.row} ${b.verdict}`).join(", ") : t("none recorded")],
        ]} />
        {servers.length > 0 && (
          <div className="flex flex-wrap gap-1.5" aria-label={t("Readiness per broker server")}>
            {servers.map(([server, ready]) => <Badge key={server} tone={ready ? "info" : "neutral"}>{t(ready ? "{server}: ready" : "{server}: not ready", { server })}</Badge>)}
          </div>
        )}
        {!v && data && <p className="text-xs text-ink-3">{t("This version has no research status row yet.")}</p>}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ Market costs
/** Modeled (frozen) profiles a backtest pays, and the live quotes this system records, never mixed. */
function MarketCostsPanel() {
  const t = useT();
  const overview = useOverview();
  const server = overview.data?.broker.account?.server ?? null;
  return (
    <div className="space-y-4">
      <Notice tone="info" title="Two cost sources, kept apart">
        <T>Modeled profiles are frozen evidence rows; backtests pay them. Live observations are the gateway quotes this system records; they are shown for comparison and are never used by a backtest.</T>
      </Notice>
      <WithResearch>
        {(data) => (
          <div className="space-y-4">
            <CostProfiles data={data} />
            <MarketCostEfficiency items={data.market_research ?? []} />
          </div>
        )}
      </WithResearch>
      <CostProfileCard liveLabel={server ? t("gateway live observations (now {server}; quotes are not recorded per server)", { server }) : t("gateway live observations (server unknown)")} />
    </div>
  );
}

/** IC-2a audit: with evidence of several broker servers the count is per server (never one merged
 * number, never "0 needed" while nothing is ready). */
export function ReadyBadge({ ready, open, evidence, perServer, readyServers }: { ready: boolean | undefined; open: number | undefined; evidence?: number | null; perServer?: Record<string, number>; readyServers?: string[] }) {
  const t = useT();
  const servers = Object.keys(perServer ?? {}).sort();
  if (ready) return <Badge tone="ok">{t("ready for a backtest")}</Badge>;
  if (open) return <Badge tone="warn">{t("{n} open decisions", { n: open })}</Badge>;
  if (servers.length > 1) {
    if (readyServers?.length) return <Badge tone="ok">{t("ready for a backtest on {servers}", { servers: readyServers.join(", ") })}</Badge>;
    return <Badge tone="info">{t("decided · evidence needed per server: {list}", { list: servers.map((s) => `${s} ${perServer![s]}`).join(" · ") })}</Badge>;
  }
  return <Badge tone="info">{t("decided · {n} evidence item(s) needed", { n: evidence ?? 0 })}</Badge>;
}

function VersionsCard({ selected, onSelect: setSelected }: { selected: string | null; onSelect: (id: string) => void }) {
  const t = useT();
  const strategies = useFactoryStrategies();
  const client = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const register = async (file: string) => {
    setError(null);
    setBusy(file);
    try {
      const row = await aiConfig.registerStrategy(file);
      await client.invalidateQueries({ queryKey: ["factory-strategies"] });
      setSelected(row.version_id);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(null);
    }
  };
  return (
    <Card title="Strategy versions" subtitle="Bundled specification files (config/strategies) and the versions registered from them">
      <QueryView query={strategies}>
        {(data) => {
          const unregistered = data.bundled.filter((b) => !b.registered);
          return (
            <div className="space-y-4">
              <DataTable<FactoryRegistered>
                dense
                rows={data.versions}
                rowKey={(r) => r.version_id}
                onRowClick={(r) => setSelected(r.version_id)}
                empty={<T>No version registered yet.</T>}
                columns={[
                  { key: "id", header: "Strategy", cell: (r) => <span className={`font-mono text-xs ${r.version_id === selected ? "font-semibold text-accent underline" : "text-ink"}`} aria-current={r.version_id === selected ? "true" : undefined}>{r.strategy_id}</span> },
                  { key: "v", header: "Version", cell: (r) => <span className="font-mono text-xs">{r.version}</span> },
                  { key: "status", header: "Status", cell: (r) => <Badge tone="neutral">{r.status}</Badge> },
                  { key: "market", header: "Market", cell: (r) => <span className="text-xs">{r.instrument} · {r.timeframe}</span> },
                  { key: "hash", header: "Version id", hideBelow: "md", cell: (r) => <span className="font-mono text-[11px] text-ink-3" title={r.version_id}>{r.version_id.slice(0, 12)}</span> },
                  { key: "ready", header: "Backtest", cell: (r) => r.readable === false
                    ? <Badge tone="warn">{t("newer format: not readable by this build")}</Badge>
                    : <ReadyBadge ready={r.backtest_ready} open={r.open_conventions} evidence={r.evidence_needed} perServer={r.evidence_needed_by_server} readyServers={r.ready_servers} /> },
                  { key: "when", header: "Registered", hideBelow: "lg", cell: (r) => <Timestamp iso={r.registered_at} /> },
                ]}
              />
              {unregistered.length > 0 && (
                <div className="space-y-2">
                  <div className="text-xs font-medium text-ink-3"><T>Not registered yet</T></div>
                  {unregistered.map((b) => <BundledRow key={b.file} file={b} busy={busy === b.file} onRegister={() => void register(b.file)} />)}
                </div>
              )}
              {error && <p className="text-xs text-rose-500">{error}</p>}
            </div>
          );
        }}
      </QueryView>
    </Card>
  );
}

function BundledRow({ file, busy, onRegister }: { file: FactoryBundled; busy: boolean; onRegister: () => void }) {
  const t = useT();
  if (!file.valid) {
    return <Notice tone="bad" title={t("{file} is not a valid specification", { file: file.file })}>{file.error}</Notice>;
  }
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-line px-3 py-2 text-sm">
      <span className="font-mono text-xs text-ink">{file.file}</span>
      <span className="text-xs text-ink-3">{file.instrument} · {file.timeframe}</span>
      <ReadyBadge ready={file.backtest_ready} open={file.open_conventions} evidence={file.evidence_needed} />
      <span className="ml-auto"><Button onClick={onRegister} disabled={busy}>{t("Register version")}</Button></span>
    </div>
  );
}

function operand(right: FactoryCondition["right"]): string {
  if (right === null || right === undefined) return DASH;
  if (typeof right === "object") return `${right.factor} × ${right.of}`;
  return String(right);
}

const OPS: Record<string, string> = { gt: ">", lt: "<", ge: "≥", le: "≤" };

export function conditionText(c: FactoryCondition): string {
  if (c.op === "between") {
    const s = c.bounds === "inclusive" ? "≤" : "<";
    return `${c.low} ${s} ${c.left} ${s} ${c.high}`;
  }
  return `${c.left} ${OPS[c.op] ?? c.op} ${operand(c.right)}`;
}

function VersionDetail({ id }: { id: string }) {
  const version = useFactoryVersion(id);
  return (
    <Card title="Rules and decisions" subtitle="Entry and exit rules, risk and open decisions of the selected version (GET /factory/versions/:id)">
      <QueryView query={version}>{(v) => <SpecView key={v.version_id} spec={v.spec} versionId={v.version_id} satisfied={v.satisfied ?? {}} defaultServer={v.server ?? null} byServer={v.by_server ?? {}} />}</QueryView>
    </Card>
  );
}

/** IC-2a: evidence belongs to one broker server; a requirement is met only by evidence of the
 * selected server (never merged across brokers). */
export function ServerEvidence({ byServer, selected, onSelect }: { byServer: Record<string, FactoryServerStatus>; selected: string | null; onSelect: (server: string) => void }) {
  const t = useT();
  const servers = Object.keys(byServer).sort();
  if (!servers.length) return null;
  return (
    <div>
      <div className="mb-2 text-sm font-medium text-ink"><T>Evidence per broker server</T></div>
      <DataTable
        dense
        rows={servers}
        rowKey={(s) => s}
        columns={[
          { key: "s", header: "Server", cell: (s) => (
            <button type="button" onClick={() => onSelect(s)} aria-pressed={s === selected}
              className={`font-mono text-xs ${s === selected ? "font-semibold text-ink underline" : "text-ink-2"}`}>{s}</button>
          ) },
          { key: "ok", header: "Met", cell: (s) => <span className="text-xs">{Object.keys(byServer[s]!.satisfied).sort().join(" · ") || DASH}</span> },
          { key: "tz", header: "Time zone", cell: (s) => byServer[s]!.timezone.status === "TIMEZONE_VERIFIED"
            ? <Badge tone="ok">{byServer[s]!.timezone.rule ?? t("verified")}</Badge> : <Badge tone="warn">{t("unverified")}</Badge> },
          { key: "r", header: "Backtest", cell: (s) => byServer[s]!.backtest_ready
            ? <Badge tone="ok">{t("ready for a backtest")}</Badge>
            : <Badge tone="info">{t("{n} open", { n: byServer[s]!.open.length })}</Badge> },
        ]}
      />
      {servers.length > 1 && <p className="mt-1 text-xs text-ink-3">{t("The decisions table shows the evidence of {server}. Select another server to see its evidence.", { server: selected ?? DASH })}</p>}
    </div>
  );
}

function SpecView({ spec, versionId, satisfied: overall, defaultServer, byServer }: { spec: FactorySpec; versionId: string; satisfied: Record<string, { verdict: string; trial: number }>; defaultServer: string | null; byServer: Record<string, FactoryServerStatus> }) {
  const t = useT();
  const [server, setServer] = useState<string | null>(defaultServer ?? Object.keys(byServer).sort()[0] ?? null);
  const satisfied = server && byServer[server] ? byServer[server]!.satisfied : overall;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-semibold text-ink">{spec.strategy_id} v{spec.version}</span>
        <Badge tone="neutral">{spec.status}</Badge>
        <span className="font-mono text-[11px] text-ink-3 [overflow-wrap:anywhere]">{versionId}</span>
      </div>
      {spec.description && <p className="text-sm text-ink-2">{spec.description}</p>}
      <Grid className="lg:grid-cols-2">
        {spec.entries.map((e) => (
          <div key={e.side} className="rounded-md border border-line p-3">
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-3">{e.side === "buy" ? "BUY" : "SELL"} · {t("all of")}</div>
            <ul className="space-y-1">{e.all.map((c, i) => <li key={i} className="font-mono text-xs text-ink">{conditionText(c)}</li>)}</ul>
          </div>
        ))}
      </Grid>
      <Grid className="lg:grid-cols-2">
        <KeyValue items={[
          ["Stop loss", `${spec.exits.stop_loss_atr} × ${spec.exits.atr}`],
          ["Take profit", spec.exits.take_profit_atr === null ? DASH : `${spec.exits.take_profit_atr} × ${spec.exits.atr}`],
          ["Time limit", spec.exits.max_bars === null ? DASH : t("{n} bars", { n: spec.exits.max_bars })],
          ["Trailing stop", spec.exits.trailing],
          ["If SL and TP are hit in one bar", spec.execution.intrabar_conflict === "sl_first" ? t("stop loss first") : spec.execution.intrabar_conflict],
        ]} />
        <KeyValue items={[
          ["Risk per trade", exactPercent(spec.risk.risk_per_trade)],
          ["Max positions", String(spec.risk.max_positions)],
          ["Max trades per day", spec.risk.max_trades_per_day === null ? DASH : String(spec.risk.max_trades_per_day)],
          ["Max daily loss", spec.risk.max_daily_loss === null ? DASH : exactPercent(spec.risk.max_daily_loss)],
          ["Cooldown", t("{n} bars", { n: spec.risk.cooldown_bars })],
          ["Prices", `BUY ${spec.execution.buy.entry}→${spec.execution.buy.exit} · SELL ${spec.execution.sell.entry}→${spec.execution.sell.exit}`],
          ["Optimisation", spec.optimisation],
        ]} />
      </Grid>
      <ServerEvidence byServer={byServer} selected={server} onSelect={setServer} />
      <div>
        <div className="mb-2 text-sm font-medium text-ink"><T>Decisions</T>{server && <span className="ml-2 font-mono text-xs text-ink-3">{server}</span>}</div>
        <DataTable
          dense
          rows={spec.conventions}
          rowKey={(c) => c.id}
          columns={[
            { key: "id", header: "ID", cell: (c) => <span className="font-mono text-xs">{c.id}</span> },
            { key: "topic", header: "Topic", cell: (c) => <span className="text-xs font-medium text-ink">{c.topic}</span> },
            { key: "q", header: "Question", wrap: true, hideBelow: "lg", cell: (c) => <span className="text-xs">{c.question}</span> },
            { key: "p", header: "Decision", wrap: true, cell: (c) => <span className="text-xs">{c.decision ?? c.proposal ?? DASH}{c.status !== "resolved" && c.proposal ? ` (${t("proposal")})` : ""}</span> },
            { key: "e", header: "Evidence needed", wrap: true, hideBelow: "md", cell: (c) => !(c.requires ?? []).length ? DASH
              : satisfied[c.id] ? <Badge tone="ok">{t("evidence {verdict} (trial {n})", { verdict: satisfied[c.id]!.verdict, n: satisfied[c.id]!.trial })}</Badge>
              : <span className="text-xs text-amber-600 dark:text-amber-400">{(c.requires ?? []).join(" · ")}</span> },
            { key: "s", header: "State", cell: (c) => c.status === "resolved" ? <Badge tone="ok">{t("decided")}</Badge> : <Badge tone="warn">{t("open")}</Badge> },
          ]}
        />
      </div>
    </div>
  );
}

function CostProfileCard({ liveLabel }: { liveLabel: string }) {
  const t = useT();
  const [instrument, setInstrument] = useState("XAUUSD");
  const live = useFactoryCostProfile(instrument);
  const stored = useFactoryCostProfiles(instrument);
  const client = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setError(null);
    try {
      await aiConfig.storeCostProfile(instrument);
      await client.invalidateQueries({ queryKey: ["factory-cost-profiles", instrument] });
    } catch (failure) {
      setError(errorText(failure));
    }
  };
  return (
    <Card
      title="Spread profile"
      subtitle="Measured from the broker quotes this system records (ask − bid, per UTC hour, last 4 weeks); a frozen quote counts once"
      actions={<>
        <Badge tone="info">{liveLabel}</Badge>
        <select aria-label={t("Instrument")} value={instrument} onChange={(e) => setInstrument(e.target.value)} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink">
          {INSTRUMENTS.map((i) => <option key={i} value={i}>{i}</option>)}
        </select>
      </>}
    >
      <QueryView query={live}>
        {(p) => (
          <div className="space-y-4">
            <Grid className="grid-cols-2 lg:grid-cols-4">
              <Stat label="Median spread" value={p.overall ? p.overall.median.toFixed(3) : DASH} hint={p.unit} tone="neutral" />
              <Stat label="p95 spread" value={p.overall ? p.overall.p95.toFixed(3) : DASH} tone="neutral" />
              <Stat label="Ticks" value={String(p.samples)} hint={t("{n} repeated quotes ignored", { n: p.repeated_ticks })} tone="neutral" />
              <Stat label="Trading weekdays" value={`${p.weekdays.length} / 5`} hint={p.days ? t("{n} days with data", { n: p.days }) : undefined} tone="neutral" />
            </Grid>
            {!p.representative && (
              <Notice tone="warn" title="Not representative yet">
                <T>A cost profile needs ticks on all five weekdays. Until then it is shown but must not be used for a backtest.</T>
              </Notice>
            )}
            <DataTable
              dense
              rows={Object.entries(p.by_hour).map(([hour, s]) => ({ hour, ...s }))}
              rowKey={(r) => r.hour}
              empty={<T>No recorded quotes for this instrument yet.</T>}
              columns={[
                { key: "h", header: "UTC hour", cell: (r) => <span className="font-mono text-xs">{r.hour}:00</span> },
                { key: "n", header: "Ticks", align: "right", cell: (r) => <span className="num text-xs">{r.n}</span> },
                { key: "m", header: "Median", align: "right", cell: (r) => <span className="num text-xs">{r.median.toFixed(3)}</span> },
                { key: "p95", header: "p95", align: "right", cell: (r) => <span className="num text-xs">{r.p95.toFixed(3)}</span> },
                { key: "max", header: "Max", align: "right", cell: (r) => <span className="num text-xs">{r.max.toFixed(3)}</span> },
              ]}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={() => void save()} disabled={p.samples === 0}>{t("Save this profile")}</Button>
              <span className="text-xs text-ink-3"><T>A saved profile is immutable; SF-2 refers to it by its id.</T></span>
            </div>
            {error && <p className="text-xs text-rose-500">{error}</p>}
            <QueryView query={stored}>
              {(rows) => rows.length === 0 ? null : (
                <DataTable
                  dense
                  rows={rows}
                  rowKey={(r) => r.id}
                  columns={[
                    { key: "when", header: "Saved", cell: (r) => <Timestamp iso={r.created_at} /> },
                    { key: "id", header: "Profile id", cell: (r) => <span className="font-mono text-[11px]" title={r.id}>{r.id.slice(0, 12)}</span> },
                    { key: "n", header: "Ticks", align: "right", cell: (r) => <span className="num text-xs">{r.samples}</span> },
                    { key: "m", header: "Median", align: "right", cell: (r) => <span className="num text-xs">{r.median === null ? DASH : r.median.toFixed(3)}</span> },
                    { key: "r", header: "Representative", cell: (r) => r.representative ? <Badge tone="ok">{t("yes")}</Badge> : <Badge tone="warn">{t("no")}</Badge> },
                  ]}
                />
              )}
            </QueryView>
          </div>
        )}
      </QueryView>
    </Card>
  );
}
