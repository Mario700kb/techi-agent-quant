// Trading charts (CH-2): the Intraday PAPER and the Scalping Experimental PAPER portfolios, each on its own terminal and its own tab
// (/charts/intraday, /charts/scalping). The two views share nothing: not their bars, quotes, timeframe, zoom or selection.
import { Link, Navigate, useParams } from "react-router";
import { CHART_VIEWS, TradeChartView } from "../components/tradeCharts";
import { cx, PageHeader } from "../components/ui";
import { useT } from "../lib/i18n";

export function ChartsPage() {
  const t = useT();
  const { portfolio } = useParams();
  if (portfolio !== "intraday" && portfolio !== "scalping") return <Navigate to="/charts/intraday" replace />;
  return (
    <>
      <PageHeader
        title="Trading charts"
        description="XAUUSD candles of each PAPER portfolio from its own MT5 terminal, with entries, exits and levels. Read-only: nothing here can send an order."
      />
      <div className="mb-4 inline-flex rounded-lg border border-line bg-surface-2 p-0.5" role="tablist" aria-label={t("PAPER portfolio")}>
        {(["intraday", "scalping"] as const).map((key) => (
          <Link key={key} to={`/charts/${key}`} role="tab" id={`charts-tab-${key}`} aria-selected={portfolio === key} aria-controls={`charts-panel-${key}`}
            className={cx("inline-flex min-h-9 items-center rounded-md px-3 text-sm font-semibold", portfolio === key ? "bg-surface text-ink shadow-sm ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
            {t(CHART_VIEWS[key].title)}
          </Link>
        ))}
      </div>
      <div role="tabpanel" id={`charts-panel-${portfolio}`} aria-labelledby={`charts-tab-${portfolio}`}>
        <TradeChartView key={portfolio} portfolio={portfolio} />
      </div>
    </>
  );
}
