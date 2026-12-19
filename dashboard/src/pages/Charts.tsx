// Trading charts (CH-2): the Intraday PAPER and the Scalping Experimental PAPER portfolios, each on its own terminal and its own tab
// (/charts/intraday, /charts/scalping). The two views share nothing: not their bars, quotes, timeframe, zoom or selection.
import { useEffect, type KeyboardEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router";
import { IntradayStopCard } from "../components/intradayStop";
import { CHART_VIEWS, TradeChartView } from "../components/tradeCharts";
import { cx, PageHeader } from "../components/ui";
import { useT } from "../lib/i18n";

export function ChartsPage() {
  const t = useT();
  const navigate = useNavigate();
  const { state } = useLocation();
  const { portfolio } = useParams();
  // the page is built anew for every path: a tab opened with the keyboard takes the focus once it exists
  useEffect(() => {
    if ((state as { focusTab?: boolean } | null)?.focusTab) document.getElementById(`charts-tab-${portfolio}`)?.focus();
  }, [state, portfolio]);
  if (portfolio !== "intraday" && portfolio !== "scalping") return <Navigate to="/charts/intraday" replace />;
  const keys = Object.keys(CHART_VIEWS) as Array<keyof typeof CHART_VIEWS>;
  // arrow keys, Home and End move between the tabs (the tab opens at once and takes the focus)
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return; // Alt+Left is the browser's "back"
    const at = keys.indexOf(portfolio);
    const next = event.key === "ArrowRight" ? (at + 1) % keys.length : event.key === "ArrowLeft" ? (at + keys.length - 1) % keys.length : event.key === "Home" ? 0 : event.key === "End" ? keys.length - 1 : -1;
    if (next < 0) return;
    event.preventDefault();
    navigate(`/charts/${keys[next]}`, { state: { focusTab: true } });
  };
  return (
    <>
      <PageHeader
        title="Trading charts"
        description="XAUUSD candles of each PAPER portfolio from its own MT5 terminal, with entries, exits and levels. Nothing here can send an order."
      />
      <div className="mb-4 inline-flex rounded-lg border border-line bg-surface-2 p-0.5" role="tablist" aria-label={t("PAPER portfolio")} onKeyDown={onKeyDown}>
        {keys.map((key) => (
          <Link key={key} to={`/charts/${key}`} role="tab" id={`charts-tab-${key}`} aria-selected={portfolio === key} tabIndex={portfolio === key ? 0 : -1}
            aria-controls={portfolio === key ? `charts-panel-${key}` : undefined} /* only the open panel exists */
            className={cx("inline-flex min-h-9 items-center rounded-md px-3 text-sm font-semibold", portfolio === key ? "bg-surface text-ink shadow-sm ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
            {t(CHART_VIEWS[key].title)}
          </Link>
        ))}
      </div>
      <div role="tabpanel" id={`charts-panel-${portfolio}`} aria-labelledby={`charts-tab-${portfolio}`}>
        {portfolio === "intraday" && <div className="mb-4"><IntradayStopCard /></div>}
        <TradeChartView key={portfolio} portfolio={portfolio} />
      </div>
    </>
  );
}
