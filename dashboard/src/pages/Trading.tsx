// Trading Terminal (Figma V3.1): one page, three workspaces. Each engine keeps its own prices, ledger, stops and records; they share only the frame.
// /trading opens the workspace used last; /charts/{intraday|scalping} (links in older records) open the same workspaces.
import { useEffect, type KeyboardEvent } from "react";
import { Navigate, useLocation, useNavigate, useParams } from "react-router";
import { Link } from "react-router";
import { CryptoWorkspace } from "../components/CryptoWorkspace";
import { OwnWindow, SWATCH, type Engine } from "../components/enginePanels";
import { IntradayWorkspace } from "../components/IntradayWorkspace";
import { ScalpingWorkspace } from "../components/ScalpingWorkspace";
import { cx, PageHeader } from "../components/ui";
import { useT } from "../lib/i18n";

const LAST = "techi.trading.workspace";
const WORKSPACES: Array<[Engine, string]> = [["intraday", "Intraday PAPER"], ["scalping", "Scalping Experimental PAPER"], ["crypto", "Crypto PAPER"]];
const known = (id: string | undefined): id is Engine => WORKSPACES.some(([k]) => k === id);

function last(): Engine {
  try {
    const stored = window.localStorage.getItem(LAST) ?? undefined;
    return known(stored) ? stored : "intraday";
  } catch {
    return "intraday";
  }
}

export function TradingPage() {
  const t = useT();
  const navigate = useNavigate();
  const { state, search } = useLocation();
  const { workspace } = useParams();
  const own = new URLSearchParams(search).get("window") === "1"; // a window of its own shows one engine only
  useEffect(() => {
    if (!known(workspace)) return;
    try {
      window.localStorage.setItem(LAST, workspace);
    } catch {
      /* private mode: the choice lasts for this page only */
    }
    if ((state as { focusTab?: boolean } | null)?.focusTab) document.getElementById(`workspace-tab-${workspace}`)?.focus();
  }, [workspace, state]);
  if (!known(workspace)) return <Navigate to={`/trading/${last()}${search}`} replace />;
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return; // Alt+Left is the browser's "back"
    const at = WORKSPACES.findIndex(([k]) => k === workspace), n = WORKSPACES.length;
    const next = event.key === "ArrowRight" ? (at + 1) % n : event.key === "ArrowLeft" ? (at + n - 1) % n : event.key === "Home" ? 0 : event.key === "End" ? n - 1 : -1;
    if (next < 0) return;
    event.preventDefault();
    navigate(`/trading/${WORKSPACES[next]![0]}`, { state: { focusTab: true } });
  };
  return (
    <>
      <PageHeader title="Trading terminal" />
      {!own && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <select className="h-11 w-full rounded-lg border border-field bg-surface px-3 text-sm font-medium text-ink sm:hidden" aria-label={t("Workspace")} value={workspace} onChange={(e) => navigate(`/trading/${e.target.value}`)}>
            {WORKSPACES.map(([key, label]) => <option key={key} value={key}>{t(label)}</option>)}
          </select>
          <div className="flex flex-wrap gap-2 max-sm:hidden" role="tablist" aria-label={t("Workspaces")} onKeyDown={onKeyDown}>
            {WORKSPACES.map(([key, label]) => (
              <Link key={key} to={`/trading/${key}`} role="tab" id={`workspace-tab-${key}`} aria-selected={workspace === key} tabIndex={workspace === key ? 0 : -1} aria-controls={workspace === key ? `workspace-${key}` : undefined}
                className={cx("inline-flex h-10 items-center gap-3 rounded-lg border px-4 text-sm font-medium", workspace === key ? "border-field bg-surface-2 text-ink" : "border-line bg-surface text-ink-3 hover:text-ink")}>
                <i className={cx("h-1 w-3 rounded-sm", SWATCH[key])} aria-hidden />{t(label)}
              </Link>
            ))}
          </div>
          {workspace !== "crypto" && <span className="ml-auto max-sm:hidden"><OwnWindow engine={workspace} /></span>}
        </div>
      )}
      <div role={own ? undefined : "tabpanel"} id={`workspace-${workspace}`} aria-labelledby={own ? undefined : `workspace-tab-${workspace}`} className="space-y-4">
        {workspace === "crypto" ? <CryptoWorkspace /> : workspace === "scalping" ? <ScalpingWorkspace /> : <IntradayWorkspace />}
      </div>
    </>
  );
}
