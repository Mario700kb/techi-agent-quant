// Estimated AI spend: tokens reported by each provider x a list price per model (USD).
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { aiConfig } from "../api/client";
import { useAiCosts } from "../api/hooks";
import type { AiCostSummary, AiCostTotals } from "../api/types";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { FIELD, errorText } from "./reauth";
import { Badge, Button, Card, DataTable, Grid, Notice, QueryView, Stat, Timestamp } from "./ui";

/** USD with enough decimals to show a cent fraction (a single call often costs < $0.01). */
export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH;
  if (value === 0) return "$0.00";
  return value < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

const tokens = (n: number | null | undefined) => (n === null || n === undefined ? DASH : formatNumber(n, 0));

export function AiCostsCard() {
  const costs = useAiCosts();
  return (
    <Card title="AI costs (estimate)" subtitle="Tokens reported by each provider × the list price per model. The invoice in each provider's console is the real figure.">
      <QueryView query={costs}>{(data) => <CostsBody data={data} />}</QueryView>
    </Card>
  );
}

function CostsBody({ data }: { data: AiCostSummary }) {
  const t = useT();
  const unpriced = data.totals.all_time.unpriced_calls;
  const unknown = data.totals.all_time.unknown_cost_calls ?? 0;
  // P-03: a window with unpriced or unknown-cost calls shows its sum as a lower bound, never as the total
  const total = (w: AiCostTotals) => (w.complete === false ? `≥ ${usd(w.usd)}` : usd(w.usd));
  return (
    <div className="space-y-4">
      <Grid className="grid-cols-2 lg:grid-cols-4">
        <Stat label="Today (UTC)" value={total(data.totals.today)} hint={t("{n} calls", { n: data.totals.today.calls })} tone="neutral" />
        <Stat label="Last 7 days" value={total(data.totals.last_7_days)} hint={t("{n} calls", { n: data.totals.last_7_days.calls })} tone="neutral" />
        <Stat label="Last 30 days" value={total(data.totals.last_30_days)} hint={t("{n} calls", { n: data.totals.last_30_days.calls })} tone="neutral" />
        <Stat label="Total" value={total(data.totals.all_time)} hint={t("{n} analyses", { n: data.totals.all_time.analyses })} tone="neutral" />
      </Grid>
      {unpriced > 0 && (
        <Notice tone="warn" title={t("{n} call(s) have no price yet", { n: unpriced })}>
          {data.unpriced_models.length > 0 ? t("Set a price for these models below: {list}", { list: data.unpriced_models.join(", ") }) : t("The provider did not report the model of these calls, so they cannot be priced.")}
        </Notice>
      )}
      {unknown > 0 && (
        <Notice tone="info" title={t("{n} call(s) reported no usage", { n: unknown })}>
          {t("Mostly failed or timed-out calls: the provider reported no tokens, so their cost is unknown (not zero). Totals marked ≥ exclude them.")}
        </Notice>
      )}
      <DataTable
        dense
        rows={data.by_model}
        rowKey={(r) => `${r.agent_id}/${r.model}`}
        empty={<T>No real AI call recorded yet.</T>}
        columns={[
          { key: "agent", header: "Agent", cell: (r) => <span className="font-mono text-xs">{r.agent_id}</span> },
          { key: "model", header: "Model", cell: (r) => <span className="font-mono text-xs">{r.model}</span> },
          { key: "calls", header: "Calls", align: "right", cell: (r) => <span className="num text-xs">{r.calls}</span> },
          { key: "in", header: "Tokens in", align: "right", cell: (r) => <span className="num text-xs">{tokens(r.tokens_in)}</span>, hideBelow: "md" },
          { key: "out", header: "Tokens out", align: "right", cell: (r) => <span className="num text-xs">{tokens(r.tokens_out)}</span>, hideBelow: "md" },
          { key: "usd", header: "Cost", align: "right", cell: (r) => r.priced ? <span className="num text-xs">{usd(r.usd)}</span> : <Badge tone="warn">{t("no price")}</Badge> },
        ]}
      />
      <details className="rounded-md border border-line">
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-ink"><T>Latest analyses</T></summary>
        <DataTable
          dense
          rows={data.latest}
          rowKey={(r) => r.run_id}
          columns={[
            { key: "when", header: "When", cell: (r) => <Timestamp iso={r.started_at} /> },
            { key: "what", header: "Instrument", cell: (r) => <span className="text-xs">{r.instrument} · {r.timeframe ?? DASH}</span> },
            { key: "agents", header: "Per agent", wrap: true, hideBelow: "md",
              cell: (r) => <span className="font-mono text-[11px] text-ink-3">{Object.entries(r.agents).map(([a, c]) => `${a} ${usd(c)}`).join(" · ")}</span> },
            { key: "usd", header: "Cost", align: "right", cell: (r) => <span className="num text-xs">{usd(r.usd)}</span> },
            { key: "open", header: "", cell: (r) => <Link to={`/runs/${r.run_id}`} className="text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink">{t("Open →")}</Link> },
          ]}
        />
      </details>
      <PricesEditor data={data} />
    </div>
  );
}

function PricesEditor({ data }: { data: AiCostSummary }) {
  const t = useT();
  const client = useQueryClient();
  const rows = [
    ...data.prices.filter((p) => p.used || p.source === "operator"),
    ...data.unpriced_models.map((model) => ({ model, input_per_mtok: NaN, output_per_mtok: NaN, source: "default" as const, used: true })),
  ];
  const [edits, setEdits] = useState<Record<string, { input: string; output: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const value = (model: string, side: "input" | "output", base: number) =>
    edits[model]?.[side] ?? (Number.isNaN(base) ? "" : String(base));
  const change = (model: string, side: "input" | "output", text: string, row: (typeof rows)[number]) => {
    setSaved(false);
    setEdits((all) => ({
      ...all,
      [model]: { input: value(model, "input", row.input_per_mtok), output: value(model, "output", row.output_per_mtok), [side]: text },
    }));
  };
  const save = async () => {
    setError(null);
    const prices: Record<string, { input_per_mtok: number; output_per_mtok: number }> = {};
    for (const row of rows) {
      const edit = edits[row.model];
      if (!edit && row.source !== "operator") continue;  // defaults stay defaults
      const blank = edit !== undefined && (edit.input.trim() === "" || edit.output.trim() === "");
      const input = Number(edit?.input ?? row.input_per_mtok);
      const output = Number(edit?.output ?? row.output_per_mtok);
      if (blank || !Number.isFinite(input) || !Number.isFinite(output) || input < 0 || output < 0) {
        setError(t("Enter a price of 0 or more for {model}", { model: row.model }));
        return;
      }
      prices[row.model] = { input_per_mtok: input, output_per_mtok: output };
    }
    setBusy(true);
    try {
      const fresh = await aiConfig.setAiPrices(prices);
      client.setQueryData(["ai-costs"], fresh);
      void client.invalidateQueries({ queryKey: ["analysis-runs"] });
      setEdits({});
      setSaved(true);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className="rounded-md border border-line">
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-ink">
        <T>Prices per model (USD per 1M tokens)</T>
      </summary>
      <div className="space-y-3 px-3 pb-3">
        <p className="text-xs text-ink-3">
          {t("Defaults are public list prices on {date} (standard tier, no cache or batch discount); check them on each provider's pricing page. Saving re-estimates every past call at the new prices.", { date: data.prices_as_of })}
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-3">
                <th className="py-1 pr-2 font-medium">{t("Model")}</th>
                <th className="py-1 pr-2 font-medium">{t("Input")}</th>
                <th className="py-1 pr-2 font-medium">{t("Output")}</th>
                <th className="py-1 font-medium">{t("Source")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.model} className="border-t border-line">
                  <td className="py-1.5 pr-2 font-mono text-xs">{row.model}</td>
                  {(["input", "output"] as const).map((side) => (
                    <td key={side} className="py-1.5 pr-2">
                      <input
                        aria-label={t(side === "input" ? "{model} input price" : "{model} output price", { model: row.model })}
                        inputMode="decimal"
                        className={`${FIELD} w-24`}
                        value={value(row.model, side, side === "input" ? row.input_per_mtok : row.output_per_mtok)}
                        onChange={(e) => change(row.model, side, e.target.value, row)}
                      />
                    </td>
                  ))}
                  <td className="py-1.5 text-xs text-ink-3">
                    {Number.isNaN(row.input_per_mtok) ? <Badge tone="warn">{t("no price")}</Badge> : row.source === "operator" ? t("set by you") : t("list price")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {error && <p className="text-xs text-rose-500">{error}</p>}
        <div className="flex items-center gap-2">
          <Button onClick={() => void save()} disabled={busy || Object.keys(edits).length === 0}>{t("Save prices")}</Button>
          {saved && <span className="text-xs text-emerald-500">{t("Saved; every past call was re-estimated.")}</span>}
        </div>
      </div>
    </details>
  );
}
