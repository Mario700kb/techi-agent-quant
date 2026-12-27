import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { A7Experiment } from "../api/types";
import { useT } from "../lib/i18n";
import { DASH, formatMoney, formatPercent, formatSigned } from "../lib/format";
import { Badge, Card, DataTable, QueryView, Timestamp } from "./ui";

// A7: recorded V1 / V2 / V3 shadow experiments (offline; metrics only). Never validation, tuning or learning.
const HORIZONS = ["5", "15", "30", "60", "120", "240"];
const ARMS: Record<string, string> = {
  A: "V1: current prompts + live fusion",
  B: "V2: specialist roles + role fusion",
  C: "V3: specialist roles + Adaptive Fusion",
};
const r = (v: number | null | undefined) => (v === null || v === undefined ? DASH : `${formatSigned(v, 2)} R`);

export function ShadowExperiments() {
  const t = useT();
  const query = useQuery({ queryKey: ["ai-experiments"], queryFn: api.aiExperiments });
  const experiments = query.data?.experiments ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const exp: A7Experiment | undefined = experiments.find((e) => e.key === selected) ?? experiments[0];
  if (query.data === undefined) return <QueryView query={query}>{() => null}</QueryView>;
  return (
    <section aria-label={t("Recorded V1 / V2 / V3 comparisons")}>
      <Card
        title="Recorded V1 / V2 / V3 comparisons"
        subtitle={exp ? <>{t("Recorded")} <Timestamp iso={exp.created_at} /> · {exp.content.calls ?? DASH} {t("calls")} · {formatMoney(exp.content.spent_usd)}</> : "Offline, on identical snapshots."}
        actions={
          <>
            <Badge tone="warn">{t("Engineering diagnostic: not validation, not for tuning")}</Badge>
            {experiments.length > 1 && (
              <select aria-label={t("Experiment")} className="rounded-md border border-line bg-surface px-2 py-1 text-sm" value={exp?.key ?? ""} onChange={(e) => setSelected(e.target.value)}>
                {experiments.map((e) => <option key={e.key} value={e.key}>{e.key}</option>)}
              </select>
            )}
          </>
        }
        padded={false}
      >
        {!exp ? (
          <p className="p-4 text-sm text-ink-3">{t("No shadow experiment has been recorded yet.")}</p>
        ) : (
          <>
            <DataTable
              rows={Object.entries(exp.content.arms).map(([key, arm]) => ({ key, ...arm }))}
              rowKey={(a) => a.key}
              columns={[
                { key: "arm", header: "Arm", wrap: true, cell: (a) => t(ARMS[a.key] ?? a.key) },
                { key: "rate", header: "Trade rate", align: "right", cell: (a) => formatPercent(a.trade_rate, 0) },
                ...HORIZONS.map((h) => ({
                  key: `h${h}`, header: `${h} min`, align: "right" as const,
                  cell: (a: { by_horizon: A7Experiment["content"]["arms"][string]["by_horizon"] }) => {
                    const x = a.by_horizon[h];
                    return <span title={t("trades / missed HOLD moves")}>{r(x?.avg_net_r)}<span className="ml-1 text-xs text-ink-3">{x?.trades ?? 0}/{x?.missed ?? 0}</span></span>;
                  },
                })),
              ]}
            />
            <DataTable
              rows={Object.entries(exp.content.agents).map(([key, a]) => ({ key, ...a }))}
              rowKey={(a) => a.key}
              columns={[
                { key: "agent", header: "Agent or role", cell: (a) => <span className="font-mono text-xs">{a.key}</span> },
                { key: "hold", header: "HOLD rate", align: "right", cell: (a) => formatPercent(a.hold_rate, 0) },
                { key: "r60", header: "Average R at 60 min", align: "right", cell: (a) => r(a.by_horizon["60"]?.avg_net_r) },
                { key: "dir60", header: "Direction right at 60 min", align: "right", cell: (a) => formatPercent(a.by_horizon["60"]?.direction_rate, 0) },
                { key: "brier", header: "Brier at 60 min", align: "right", cell: (a) => a.by_horizon["60"]?.brier?.toFixed(2) ?? DASH },
              ]}
            />
            <p className="border-t border-line p-3 text-xs text-ink-3">{(exp.content.caveats ?? []).join(" · ")}</p>
          </>
        )}
      </Card>
    </section>
  );
}
