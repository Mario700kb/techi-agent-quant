// Strategies (Figma V3.1): the versions of the registry with their lifecycle state and what their stored backtests say. A backtest figure is research
// evidence of one version, never a PAPER result; the worst of a version's records is shown, never the best.
import { useQueries } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { oneByOne, useApprovals, useEaOverview, useManagerList, useStrategyRouter } from "../api/hooks";
import type { LifecycleState, ManagerRow } from "../api/types";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { ColumnChart } from "./Columns";
import { LINK } from "./enginePanels";
import { LifecycleCard, STATE_LABEL } from "./factory/Manager";
import { Pairs } from "./kitV31";
import { BacktestEquity, useBacktests } from "./researchViews";
import { chipClass, ToolTable } from "./ToolTable";
import { Badge, Card, cx, DataTable, EmptyState, NoRows, QueryView } from "./ui";

const name = (r: Pick<ManagerRow, "strategy_id" | "version">) => `${r.strategy_id} v${r.version}`;

interface Stored { version: string; evidence_id: string; profit_factor: number | null; max_drawdown: number }
const figure = (v: unknown) => (typeof v === "number" ? v : null);
/** The stored backtests of one version, from its evidence records. A record without a drawdown is left out, never counted as zero. */
async function storedOf(id: string): Promise<Stored[]> {
  const list = (await api.researchEvidence({ strategy_version: id, limit: 50 })).evidence.filter((e) => e.data_authorization !== "synthetic");
  const out: Stored[] = [];
  for (const e of list) {
    const m = (await api.researchEvidenceDetail(e.evidence_id)).metrics, dd = figure(m.max_drawdown);
    if (dd !== null) out.push({ version: id, evidence_id: e.evidence_id, profit_factor: figure(m.profit_factor), max_drawdown: dd });
  }
  return out;
}
/** Per version: the lowest profit factor and the deepest fall of its stored backtests. */
export function useWorst(passed: string[]) {
  const { learning, rows: everything } = useBacktests();
  // without the full record: the stored results of the versions that passed development, a few small reads each, one after another
  const stored = useQueries({ queries: (learning.data ? [] : passed).map((id) => ({ queryKey: ["research-stored", id], staleTime: 3_600_000, gcTime: 3_600_000, queryFn: ({ signal }: { signal: AbortSignal }) => oneByOne(() => storedOf(id), signal) })) });
  const few = stored.flatMap((q) => q.data ?? []), many = everything.length ? everything : null;
  const key = many ? `all ${many.length}` : few.map((r) => r.evidence_id).join();
  const rows: Stored[] = many ?? few;
  const worst = useMemo(() => {
    const worst = new Map<string, { pf: number | null; dd: number; n: number; evidence: string }>();
    for (const r of rows) {
      const w = worst.get(r.version);
      if (!w) worst.set(r.version, { pf: r.profit_factor, dd: r.max_drawdown, n: 1, evidence: r.evidence_id });
      else {
        const lower = r.profit_factor !== null && (w.pf === null || r.profit_factor < w.pf);
        worst.set(r.version, { pf: lower ? r.profit_factor : w.pf, dd: Math.max(w.dd, r.max_drawdown), n: w.n + 1, evidence: lower ? r.evidence_id : w.evidence });
      }
    }
    return worst;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the rows are made anew on every render; the key says when they changed
  }, [key]);
  return { worst, reads: stored, all: many !== null };
}

export function VersionsView() {
  const t = useT();
  const active = useManagerList({ view: "active" }), archived = useManagerList({ view: "archived" }).data?.versions ?? [];
  const approvals = useApprovals("pending").data?.approvals.length;
  const modes = new Map((useStrategyRouter().data?.strategies ?? []).map((s) => [s.version_id, s.assignment.mode]));
  const [picked, setPicked] = useState<string | null>(null);
  const live = active.data?.versions ?? [];
  const { worst, reads, all: complete } = useWorst(live.filter((r) => r.research?.development === "pass").slice(0, 8).map((r) => r.version_id));
  const all = [...live, ...archived.filter((a) => !live.some((r) => r.version_id === a.version_id))];
  const states = (Object.keys(STATE_LABEL) as LifecycleState[]).map((s) => ({ s, n: all.filter((r) => r.state === s).length })).filter((x) => x.n > 0);
  const compared = all.filter((r) => worst.get(r.version_id)?.pf != null).sort((a, b) => worst.get(b.version_id)!.pf! - worst.get(a.version_id)!.pf!).slice(0, 8);
  const shown = all.find((r) => r.version_id === picked) ?? compared[0];
  const evidence = shown && worst.get(shown.version_id);
  const labels = compared.map((r) => name(r).replace(/^SF-/, ""));
  return (
    <div className="space-y-4">
      <div className="grid gap-4 2xl:grid-cols-12">
        <Card className="2xl:col-span-4" title="Versions by lifecycle state" subtitle={active.data ? t("{n} versions", { n: all.length }) : undefined}>
          {states.length ? <ColumnChart whole height={198} label={t("Versions by lifecycle state")} bars={states.map(({ s, n }) => ({ label: t(STATE_LABEL[s]), parts: [{ value: n, fill: s === "qualification_passed" || s === "holdout_validated" ? "ok" : "neutral" }] }))} /> : <NoRows reads={[active]} title="No strategy version recorded" />}
        </Card>
        <Card className="2xl:col-span-8" title="Version comparison" subtitle={complete ? "lowest profit factor and deepest drawdown of each version's stored backtests, the best eight" : "lowest profit factor and deepest drawdown of the versions that passed development"} actions={complete ? undefined : <Link to="/research?view=backtests" className={LINK}><T>Every result</T></Link>}>
          {compared.length ? <ColumnChart height={198} format={(v) => v.toFixed(2)} label={t("Version comparison")} bars={compared.map((r, i) => {
            const w = worst.get(r.version_id)!;
            return { label: labels[i]!, title: `${name(r)}: ${t("profit factor")} ${formatNumber(w.pf, 2)} · ${t("max drawdown")} ${formatNumber(w.dd, 2)} USD`, parts: [{ value: w.pf!, fill: w.pf! >= 1.2 ? "ok" : w.pf! < 1 ? "bad" : "neutral" }] };
          })} /> : <NoRows reads={[active, ...reads]} title="No stored backtest to compare" />}
        </Card>
      </div>
      {shown && evidence && (
        <Card title="Version performance" subtitle={`${name(shown)} · ${t("backtest evidence only, never PAPER")}`}><BacktestEquity id={evidence.evidence} height={190} /></Card>
      )}
      <Card title="Strategy versions" subtitle="Assignment can only be recorded as DISABLED while broker writes are locked" padded={false}>
        <QueryView query={active}>{(data) => (
          <ToolTable id="strategy-versions" rows={all} rowKey={(r) => r.version_id} pageSize={8} search={(r) => `${name(r)} ${r.version_id} ${r.campaign ?? ""} ${r.state}`}
            chips={[{ id: "active", label: "Active", match: (r) => !r.archived }, { id: "archived", label: "Archived", match: (r) => r.archived }]}
            beside={<>
              <Link to="/strategies?tab=manager&mview=drafts" className={cx(chipClass(false), "inline-flex items-center")}>{t("Drafts")} · <span className="num ml-1">{data.drafts.length}</span></Link>
              <Link to="/strategies?tab=manager&mview=approvals" className={cx(chipClass(false), "inline-flex items-center")}>{t("Approvals")} · <span className="num ml-1">{approvals ?? DASH}</span></Link>
            </>}
            onRowClick={(r) => { if (worst.has(r.version_id)) setPicked(r.version_id); }} selected={shown?.version_id ?? null}
            expand={(r) => <div className="text-ink"><LifecycleCard id={r.version_id} registered /></div>}
            empty={<EmptyState compact title="No strategy version recorded" />} columns={[
              { key: "s", header: "Strategy", cell: (r) => <Link to={`/strategies/${r.version_id}`} onClick={(e) => e.stopPropagation()} className="underline decoration-field underline-offset-2 hover:decoration-ink">{r.strategy_id}</Link> },
              { key: "v", header: "Version", cell: (r) => `v${r.version}` },
              { key: "m", header: "Market", cell: (r) => `${r.instrument} ${r.timeframe}` },
              { key: "life", header: "Lifecycle state", cell: (r) => <span className="font-mono text-xs" title={t(STATE_LABEL[r.state])}>{r.state}</span> },
              { key: "pf", header: "Profit factor", align: "right", cell: (r) => <span className="num" title={worst.has(r.version_id) ? t("lowest of {n} stored backtests", { n: worst.get(r.version_id)!.n }) : undefined}>{formatNumber(worst.get(r.version_id)?.pf ?? null, 2)}</span> },
              { key: "dd", header: "Max drawdown USD", align: "right", cell: (r) => <span className="num">{formatNumber(worst.get(r.version_id)?.dd ?? null, 2)}</span> },
              { key: "a", header: "Assignment", cell: (r) => (modes.has(r.version_id) ? <Badge tone="neutral">{modes.get(r.version_id)!.toUpperCase()}</Badge> : <span className="text-ink-3">{DASH}</span>) },
            ]} />
        )}</QueryView>
      </Card>
      <div className="grid gap-4 2xl:grid-cols-2">
        <PortfolioCard />
        <AssignmentCard />
      </div>
    </div>
  );
}

function PortfolioCard() {
  const t = useT();
  const query = useEaOverview(60_000);
  return (
    <Card title="EA PAPER portfolios" subtitle="virtual accounts of the EA bridge" padded={false} actions={<Link to="/control" className={LINK}><T>Manage</T></Link>}>
      <QueryView query={query}>{(data) => <DataTable rows={data.portfolios} rowKey={(p) => p.id} empty={<EmptyState compact title="No EA PAPER portfolio" />} columns={[
        { key: "p", header: "Portfolio", cell: (p) => p.name },
        { key: "m", header: "Mode", cell: (p) => t(p.kind.replace(/_/g, " ")) },
        { key: "s", header: "Strategy", cell: (p) => (p.assignment ? <Link to={`/strategies/${p.assignment.version_id}`} className="font-mono text-xs hover:underline">{p.assignment.strategy_id ? `${p.assignment.strategy_id} v${p.assignment.version_label ?? ""}` : `${p.assignment.version_id.slice(0, 12)}…`}</Link> : DASH) },
        { key: "st", header: "State", cell: (p) => t(p.control.state.replace(/_/g, " ")) },
        { key: "eq", header: "Balance", align: "right", cell: (p) => <span className="num">{formatNumber(p.initial_capital + p.ledger.realized_pnl, 2)}</span> },
      ]} />}</QueryView>
    </Card>
  );
}

function AssignmentCard() {
  const t = useT();
  const locks = useStrategyRouter().data?.locks;
  const state = (on: boolean | undefined) => <span className="text-ink-3">{locks === undefined ? DASH : t(on ? "possible" : "locked · execution locks are on")}</span>;
  const open = locks ? !locks.broker_writes_locked : undefined;
  return (
    <Card title="Gateway assignment" subtitle="recorded per strategy version">
      <Pairs items={[["PAPER shadow", state(open)], ["DEMO manual", state(open && locks?.manual_demo_writes_enabled)], ["DEMO automatic", state(open && locks?.auto_demo_writes_enabled)]]} />
      <Link to="/router" className="mt-4 inline-flex h-8 items-center rounded-lg border border-field px-3 text-[13px] font-medium text-ink hover:bg-surface-2"><T>Record DISABLED assignment…</T></Link>
    </Card>
  );
}

/** What the research campaigns found, per version. It never moves a lifecycle state. */
export function ResultsTable() {
  const t = useT();
  const query = useManagerList({ view: "active" });
  const word = (v: string | null | undefined) => (v === "pass" ? <span className="text-emerald-400">{t("passed")}</span> : v === "fail" ? <span className="text-rose-400">{t("failed")}</span> : <span className="text-ink-3">{v ? t(v) : t("not run")}</span>);
  return (
    <Card title="Research results" subtitle="results of research campaigns per version, read only; they never move a lifecycle state" padded={false}>
      <QueryView query={query}>{(data) => (
        <ToolTable id="research-results" rows={data.versions.filter((r) => r.research)} rowKey={(r) => r.version_id} pageSize={8} search={(r) => `${name(r)} ${r.version_id} ${r.research?.campaigns.join(" ") ?? ""}`}
          chips={[{ id: "all", label: "All", match: () => true }, { id: "dev", label: "Development passed", match: (r) => r.research?.development === "pass" }, { id: "robust", label: "Robustness passed", match: (r) => r.research?.robustness === "pass" }]}
          empty={<EmptyState compact title="No research result recorded" />} columns={[
            { key: "v", header: "Version", cell: (r) => <Link to={`/strategies/${r.version_id}`} className="font-mono text-xs hover:underline">{name(r)}</Link> },
            { key: "c", header: "Campaign", cell: (r) => <span className="font-mono text-xs">{r.research?.campaigns.at(-1) ?? DASH}</span> },
            { key: "st", header: "Stage reached", cell: (r) => (r.research?.stage ? t(r.research.stage.replace(/_/g, " ")) : DASH) },
            { key: "d", header: "Development", cell: (r) => word(r.research?.development) },
            { key: "rob", header: "Robustness", cell: (r) => word(r.research?.robustness) },
            { key: "q", header: "Qualification", cell: (r) => (r.research?.qualification ? t(r.research.qualification.replace(/_/g, " ")) : DASH) },
          ]} />
      )}</QueryView>
    </Card>
  );
}
