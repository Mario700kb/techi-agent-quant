// Strategy Factory v03.5 research laboratory parts that stay in use after C2 (OD-45): the factory campaign history
// table and the cost-profile comparison (Advanced Tools). The laboratory's campaign creation is merged into Strategy
// Research (the research campaign form reuses the same model registry and the same /factory/lab/preview cost preview).
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import type { ReactNode } from "react";
import { useFactoryCostModels } from "../../api/hooks";
import type {
  CostModelsView, LabSpreadStats, RawCostDocument, ResearchCampaign, ResearchOverview, StandardCostView,
} from "../../api/types";
import { DASH } from "../../lib/format";
import { TN, useT } from "../../lib/i18n";
import { Badge, Card, DataTable, EmptyState, QueryView, cx } from "../ui";

const usd = (x: number | null | undefined, digits = 4) => (x === null || x === undefined ? DASH : x.toFixed(digits));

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
