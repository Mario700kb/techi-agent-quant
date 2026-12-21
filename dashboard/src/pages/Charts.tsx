// Trading charts (CH-2): the Intraday PAPER and the Scalping Experimental PAPER portfolios, each on its own terminal and its own tab
// (/charts/intraday, /charts/scalping). The two views share nothing: not their bars, quotes, timeframe, zoom or selection.
import { useEffect, type KeyboardEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router";
import { engineTab, OwnWindow, SWATCH } from "../components/enginePanels";
import { IntradayStopCard } from "../components/intradayStop";
import { CHART_VIEWS, TradeChartView } from "../components/tradeCharts";
import { cx, PageHeader } from "../components/ui";
import { useT } from "../lib/i18n";

export function ChartsPage() {
  const t = useT();
  const navigate = useNavigate();
  const { state, search } = useLocation();
  const own = new URLSearchParams(search).get("window") === "1"; // a window of its own shows one engine only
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
      {!own && <div className="mb-4 flex flex-wrap items-center justify-between gap-3"><div className="flex flex-wrap gap-2" role="tablist" aria-label={t("PAPER portfolio")} onKeyDown={onKeyDown}>
        {keys.map((key) => (
          <Link key={key} to={`/charts/${key}`} role="tab" id={`charts-tab-${key}`} aria-selected={portfolio === key} tabIndex={portfolio === key ? 0 : -1}
            aria-controls={portfolio === key ? `charts-panel-${key}` : undefined} /* only the open panel exists */
            className={engineTab(portfolio === key)}>
            <i className={cx("h-1 w-3 rounded-full", SWATCH[key])} aria-hidden />{t(CHART_VIEWS[key].title)}
          </Link>
        ))}
      </div><OwnWindow engine={portfolio} /></div>}
      <div role="tabpanel" id={`charts-panel-${portfolio}`} aria-labelledby={own ? undefined : `charts-tab-${portfolio}`} aria-label={own ? t(CHART_VIEWS[portfolio].title) : undefined}>
        {portfolio === "intraday" && <div className="mb-4"><IntradayStopCard /></div>}
        <TradeChartView key={portfolio} portfolio={portfolio} />
      </div>
    </>
  );
}
