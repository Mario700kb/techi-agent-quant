// v03.4.4 (R-6): the recorded in-sample market-research snapshot, read-only. Every value comes from the
// recorded snapshot (GET /factory/research, identity re-verified by the API); an absent value is shown as such.
import type { MarketResearchSnapshot } from "../../api/types";
import { DASH } from "../../lib/format";
import { T, TN, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Badge, Card, DataTable, EmptyState, Grid, Notice, Stat } from "../ui";

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {});
const n = (v: unknown, digits = 2): string => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : DASH);
const pct = (v: unknown): string => (typeof v === "number" ? `${(v * 100).toFixed(1)} %` : DASH);
const list = (v: unknown, digits = 2): string => (Array.isArray(v) && v.length ? v.map((x) => n(x, digits)).join(" / ") : DASH);
const short = (h: string | null | undefined) => (h ? `${h.slice(0, 12)}…` : DASH);
const day = (iso: string | undefined) => (iso ? iso.slice(0, 16).replace("T", " ") : DASH);
// fixed display orders (stored JSON objects carry no key order)
const BUCKETS = ["asia", "asia_london", "london", "london_new_york", "new_york", "off_hours"];
// v03.4.7 (SF-MTF): statistic keys carry the snapshot's timeframe (m5_ / m15_ / h1_; lag_<k>_bar(s))
const timeframeOf = (s: MarketResearchSnapshot): string => s.source?.timeframe?.replace("PERIOD_", "") ?? "M5";
const aggregationOf = (s: MarketResearchSnapshot): Obj => obj((s.source as unknown as Obj | null)?.aggregation);
const lagEntries = (ac: Obj) =>
  Object.entries(ac).map(([k, v]) => ({ lag: Number(k.replace(/^lag_(\d+)_bars?$/, "$1")), v }))
    .filter((e) => Number.isFinite(e.lag)).sort((a, b) => a.lag - b.lag);

/** A derived (M15/H1) snapshot: bars aggregated from the M5 export, never presented as broker data. */
function DerivedBadge({ s }: { s: MarketResearchSnapshot }) {
  const t = useT();
  const agg = aggregationOf(s);
  if (!agg.method) return null;
  return (
    <Badge tone="warn" title={t("bars derived from the M5 export by {method}", { method: String(agg.method) })}>
      {t("DERIVED {timeframe} · NOT BROKER-VERIFIED", { timeframe: timeframeOf(s) })}
    </Badge>
  );
}

function Identity({ s }: { s: MarketResearchSnapshot }) {
  const t = useT();
  const src = s.source;
  return (
    <Card title="Market research snapshot (in-sample only)" subtitle="Descriptive statistics of the registered dataset; not a strategy evaluation">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={s.verified ? "ok" : "bad"}>{s.verified ? "sha256 verified" : "sha256 MISMATCH"}</Badge>
        <Badge tone="info">{s.window === "is_only" ? "IN-SAMPLE ONLY" : s.window ?? DASH}</Badge>
        <Badge tone="neutral">{s.format ?? DASH}</Badge>
        <DerivedBadge s={s} />
        <span className="num text-xs text-ink-3">{t("snapshot {sha} · row {row} · recorded {at} by {by}", { sha: short(s.sha256), row: s.row, at: day(s.created_at), by: s.recorded_by ?? DASH })}</span>
      </div>
      {src ? (
        <Grid className="sm:grid-cols-2 xl:grid-cols-4">
          <Stat label="Dataset" value={`${src.instrument ?? DASH} ${src.timeframe?.replace("PERIOD_", "") ?? ""}`} hint={`${short(src.dataset_sha256)} · ${src.server} · ${src.rule}`} />
          <Stat label="In-sample window (UTC)" value={`${day(src.is_first_bar_utc)} → ${day(src.is_last_bar_utc)}`} hint={t("out-of-sample from {oos}; hold-out from {holdout} (never read)", { oos: day(src.oos_from_utc), holdout: day(src.holdout_from_utc) })} />
          <Stat label="Bars" value={src.is_bars.toLocaleString("en-US")} hint={t("{days} complete days · warm-up {warmup} bars", { days: src.complete_days, warmup: src.warmup_bars })} />
          <Stat label="Cost profile" value={<Badge tone="warn">{src.cost_profile.label.toUpperCase()}</Badge>} hint={t("row {row} · {sha} · trials {trials}", { row: src.cost_profile.row, sha: short(src.cost_profile.profile_sha256), trials: src.trial_rows.map((r) => r.row).join(", ") || DASH })} />
        </Grid>
      ) : <EmptyState compact title="Snapshot source not available" />}
    </Card>
  );
}

function Regimes({ sec }: { sec: Obj }) {
  const t = useT();
  const st = useServerText();
  const trend = obj(sec.trend_state_share), vol = obj(sec.volatility_regime_day_share), slope = obj(sec.ema50_slope_atr_per_hour_share);
  return (
    <Card title="Market regimes" subtitle={st(String(sec.volatility_regime_definition ?? ""))}>
      <Grid className="grid-cols-2 xl:grid-cols-4">
        <Stat label="EMA20 above EMA50" value={pct(trend.up)} hint={t("median run {n} bars", { n: n(obj(sec.trend_state_median_run_bars).up, 0) })} />
        <Stat label="EMA20 below EMA50" value={pct(trend.down)} hint={t("median run {n} bars", { n: n(obj(sec.trend_state_median_run_bars).down, 0) })} />
        <Stat label="Volatility days low / normal / high" value={`${pct(vol.low)} · ${pct(vol.normal)} · ${pct(vol.high)}`} />
        <Stat label="EMA50 slope (ATR per hour)" value={`↓↓ ${pct(slope.down_strong)} · ↑↑ ${pct(slope.up_strong)}`} hint={t("flat {p}", { p: pct(slope.flat) })} />
      </Grid>
    </Card>
  );
}

function Sessions({ sec, costs, tf }: { sec: Obj; costs: Obj; tf: string }) {
  const st = useServerText();
  const by = obj(sec.by_bucket), costBy = obj(costs.round_trip_atr_median_by_bucket);
  const sd = `${tf.toLowerCase()}_return_stdev_bps`;
  const rows = BUCKETS.filter((k) => k in by).map((k) => ({ k, v: obj(by[k]) }));
  return (
    <Card title="Trading sessions (UTC, DST-aware)" subtitle={st(String(sec.buckets ?? ""))}>
      <DataTable rows={rows} rowKey={(r) => r.k} dense columns={[
        { key: "b", header: "Session", cell: (r) => r.k.replaceAll("_", " ") },
        { key: "s", header: "Bars", cell: (r) => pct(r.v.bar_share), align: "right" },
        { key: "r", header: "Median bar range USD", cell: (r) => n(r.v.median_bar_range_usd), align: "right" },
        { key: "m", header: "Share of movement", cell: (r) => pct(r.v.share_of_total_abs_movement), align: "right" },
        { key: "sd", header: `${tf} σ bps`, cell: (r) => n(r.v[sd]), align: "right" },
        { key: "c", header: "Round trip / ATR", cell: (r) => n(costBy[r.k], 3), align: "right" },
      ]} />
    </Card>
  );
}

function Volatility({ sec }: { sec: Obj }) {
  const t = useT();
  const ac = obj(sec.abs_return_autocorrelation), exp = obj(sec.expansion_after_compression);
  return (
    <Card title="Volatility and range" subtitle="Quantiles p10 / p25 / p50 / p75 / p90">
      <Grid className="sm:grid-cols-2">
        <Stat label="ATR14 USD" value={list(sec.atr14_usd_quantiles_p10_p25_p50_p75_p90)} />
        <Stat label="Daily range USD" value={list(sec.daily_range_usd_quantiles_p10_p25_p50_p75_p90, 1)} />
        <Stat label="|return| autocorrelation" value={lagEntries(ac).map((e) => t("lag {k}: {v}", { k: e.lag, v: n(e.v, 3) })).join(" · ") || DASH}
          hint={sec.autocorrelation_definition ? <T>lags in bars of the snapshot timeframe, time-based</T> : undefined} />
        <Stat label="Expansion after compression" value={t("{a} vs {b} unconditional", { a: pct(exp.next_block_expansion_share), b: pct(exp.unconditional_expansion_share) })} hint={t("{c} compressed of {n} one-hour blocks", { c: String(exp.compressed_blocks ?? DASH), n: String(exp.blocks ?? DASH) })} />
      </Grid>
    </Card>
  );
}

function CostEfficiency({ sec, basis }: { sec: Obj; basis?: string }) {
  const st = useServerText();
  const usd = obj(sec.round_trip_usd_per_oz_median), atr = obj(sec.round_trip_atr_median), bps = obj(sec.round_trip_bps_median);
  const rows = Object.keys(usd).map((k) => ({ k }));
  const hours = Object.entries(obj(sec.by_utc_hour)).map(([h, v]) => ({ h, v: obj(v) })).sort((a, b) => a.h.localeCompare(b.h));
  const conv = obj(sec.conventions);
  return (
    <Card title="Cost efficiency (modeled)" subtitle={st(String(conv.units ?? ""))} actions={basis ? <Badge tone="warn">{basis}</Badge> : undefined}>
      <Notice tone="warn" title="Modeled cost profile">
        <span className="block"><TN text="Spread: {v}." nodes={{ v: st(String(conv.spread ?? DASH)) }} /></span>
        <span className="block"><TN text="Slippage: {v}." nodes={{ v: st(String(conv.slippage ?? DASH)) }} /></span>
        <span className="block"><TN text="Entry: {entry}; swap {swap}." nodes={{ entry: st(String(conv.entry ?? DASH)), swap: st(String(conv.swap ?? DASH)) }} /></span>
      </Notice>
      <Grid className="mt-3 xl:grid-cols-2">
        <DataTable rows={rows} rowKey={(r) => r.k} dense columns={[
          { key: "s", header: "Scenario / slippage", cell: (r) => r.k.replace(/_s(?=\d)/, " / ") },
          { key: "u", header: "Round trip USD/oz", cell: (r) => n(usd[r.k]), align: "right" },
          { key: "a", header: "In ATR14", cell: (r) => n(atr[r.k], 3), align: "right" },
          { key: "b", header: "bps", cell: (r) => n(bps[r.k]), align: "right" },
        ]} />
        <DataTable rows={hours} rowKey={(r) => r.h} dense columns={[
          { key: "h", header: "UTC hour", cell: (r) => r.h },
          { key: "sb", header: "Spread p50", cell: (r) => n(r.v.spread_base_usd), align: "right" },
          { key: "ss", header: "p95", cell: (r) => n(r.v.spread_stress_usd), align: "right" },
          { key: "ra", header: "Round trip / ATR", cell: (r) => n(r.v.round_trip_atr_median, 3), align: "right" },
          { key: "m", header: "Missing hour", cell: (r) => pct(r.v.missing_bucket_share), align: "right" },
        ]} />
      </Grid>
      <p className="mt-2 text-xs text-ink-3">{st(String(sec.break_even ?? ""))}</p>
    </Card>
  );
}

function Horizons({ sec }: { sec: Obj }) {
  const st = useServerText();
  const rows = Object.entries(obj(sec.by_horizon)).map(([k, v]) => ({ k, v: obj(v) }))
    .sort((a, b) => Number(a.v.bars_ahead) - Number(b.v.bars_ahead));
  return (
    <Card title="Price behaviour by horizon" subtitle={st(String(sec.overlap ?? ""))}>
      <DataTable rows={rows} rowKey={(r) => r.k} dense columns={[
        { key: "h", header: "Horizon", cell: (r) => r.k },
        { key: "n", header: "Samples / independent", cell: (r) => `${r.v.samples ?? DASH} / ${r.v.independent_blocks ?? DASH}`, align: "right" },
        { key: "a", header: "|move| USD p25/p50/p75/p90", cell: (r) => list(r.v.abs_move_usd_quantiles_p25_p50_p75_p90), align: "right" },
        { key: "u", header: "Up share", cell: (r) => pct(r.v.up_share), align: "right" },
        { key: "r", header: "|move| > round trip", cell: (r) => pct(r.v.share_abs_move_above_round_trip), align: "right" },
      ]} />
    </Card>
  );
}

function Lessons({ sec }: { sec: Obj }) {
  const st = useServerText();
  const trials = (Array.isArray(sec.trials) ? sec.trials : []).map((t) => obj(t));
  return (
    <Card title="Historical trial diagnostics (in-sample only)" subtitle={st(String(sec.source ?? ""))}>
      <DataTable rows={trials} rowKey={(t) => String(t.ref)} dense columns={[
        { key: "r", header: "Trial", cell: (t) => `${String(t.ref)} · ${String(t.strategy_id ?? DASH)}` },
        { key: "f", header: "Family", cell: (t) => String(t.family ?? DASH) },
        { key: "d", header: "Trades / day", cell: (t) => n(obj(t.in_sample).trades_per_day), align: "right" },
        { key: "g", header: "Gross before costs USD", cell: (t) => n(obj(t.in_sample).gross_before_costs_usd), align: "right" },
        { key: "c", header: "Costs USD", cell: (t) => n(obj(t.in_sample).costs_usd), align: "right" },
        { key: "nt", header: "Net USD", cell: (t) => n(obj(t.in_sample).net_usd), align: "right" },
        { key: "x", header: "Unavailable@items", cell: (t) => Object.keys(obj(t.unavailable)).join(", ") || DASH },
      ]} />
    </Card>
  );
}

/** The basis of the snapshot's modeled costs, from the recorded source (server and frozen profile row). */
function costBasis(s: MarketResearchSnapshot): string | undefined {
  const src = s.source;
  return src ? `${src.server} ${src.cost_profile.label} (frozen profile, row ${src.cost_profile.row})` : undefined;
}

function NoSnapshot({ title }: { title: string }) {
  return (
    <Card title={title}>
      <EmptyState compact title="No market-research snapshot recorded"><T>Host command: maq-api factory market-research (dry run unless --execute).</T></EmptyState>
    </Card>
  );
}

/** ``part="research"`` leaves the cost-efficiency section to the Market Costs tab (shown once, never twice). */
export function MarketResearch({ items, part = "all" }: { items: MarketResearchSnapshot[]; part?: "all" | "research" }) {
  const st = useServerText();
  const s = items[0];
  if (!s) return <NoSnapshot title="Market research snapshot (in-sample only)" />;
  const sec = s.sections ?? {};
  if (!s.verified) {
    // v03.4.6 review F-01: like the Market Costs tab, the figures of a snapshot whose sha256 does not verify are never shown
    return (
      <div className="space-y-4">
        <Identity s={s} />
        <Notice tone="bad" title="The latest market-research snapshot does not verify">
          <T>Its stored content does not match its recorded sha256, so none of its statistics or cost figures are shown.</T>
        </Notice>
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <Identity s={s} />
      <Grid className="xl:grid-cols-2">
        <Regimes sec={obj(sec.market_regimes)} />
        <Volatility sec={obj(sec.volatility)} />
      </Grid>
      <Sessions sec={obj(sec.sessions)} costs={obj(sec.cost_efficiency)} tf={timeframeOf(s)} />
      {part === "all" && <CostEfficiency sec={obj(sec.cost_efficiency)} basis={costBasis(s)} />}
      <Horizons sec={obj(sec.horizons)} />
      <Lessons sec={obj(sec.trial_lessons)} />
      <Notice tone="warn" title="Residual risks and limitations">
        <ul className="list-disc space-y-1 pl-5">{(s.limitations ?? []).map((l) => <li key={l}>{st(l)}</li>)}</ul>
      </Notice>
    </div>
  );
}

/** The cost-efficiency section of the latest snapshot (Market Costs tab). */
export function MarketCostEfficiency({ items }: { items: MarketResearchSnapshot[] }) {
  const s = items[0];
  if (!s) return <NoSnapshot title="Cost efficiency (modeled)" />;
  if (!s.verified) {
    // v03.4.6 (review LOW-3): numbers of a snapshot whose sha256 does not verify are never shown
    return (
      <Card title="Cost efficiency (modeled)" actions={<Badge tone="bad"><T>sha256 MISMATCH</T></Badge>}>
        <Notice tone="bad" title="The latest market-research snapshot does not verify">
          <T>Its stored content does not match its recorded sha256, so its cost figures are not shown (nor on the Research tab).</T>
        </Notice>
      </Card>
    );
  }
  return <CostEfficiency sec={obj((s.sections ?? {}).cost_efficiency)} basis={costBasis(s)} />;
}
