import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { ContextItem } from "../api/types";
import { DASH, formatNumber, formatSigned } from "../lib/format";
import { useT } from "../lib/i18n";
import { Badge, Card, Grid, KeyValue, Notice, QueryView, Timestamp } from "./ui";

const CITY: Record<string, string> = { asia: "Asia", london: "London", new_york: "New York" };
const EVENT: Record<string, string> = {
  CPI: "US consumer prices", NFP: "US employment report", FOMC: "Federal Reserve decision", PPI: "US producer prices",
  PCE: "US personal income and PCE prices", GDP: "US gross domestic product", RETAIL: "US retail sales",
};
const TREND: Record<string, string> = { trend_up: "Rising", trend_down: "Falling", range: "No clear trend", transition: "Changing" };

function duration(minutes: number): string {
  const h = Math.floor(minutes / 60);
  return h >= 48 ? `${Math.round(h / 24)} d` : h > 0 ? `${h} h ${minutes % 60} min` : `${minutes} min`;
}

function State({ item }: { item: ContextItem | null | undefined }) {
  const t = useT();
  if (!item) return <>{DASH}</>;
  if (item.status === "ok") return <Badge tone="ok">{t("Fresh")}</Badge>;
  return <span title={item.reason}><Badge tone="warn">{t(item.status === "stale" ? "Too old, left out" : "Not known")}</Badge></span>;
}

/** Sessions, scheduled releases, and the trend, dollar and silver the latest analysis was given. Context only. */
export function MarketContext() {
  const t = useT();
  const refresh = useRefresh();
  const query = useQuery({ queryKey: ["market-context"], queryFn: api.marketContext, refetchInterval: Math.max(refresh || 0, 60_000) });
  return (
    <QueryView query={query}>
      {(view) => {
        const s = view.sessions, e = view.events, last = view.latest_analysis;
        const active = Object.entries(s.active ?? {});
        return (
          <div className="space-y-4">
            {!view.sent_to_agents && <Notice tone="info" title="The agents do not get this context yet">{t("It is switched on at an installation, with the operator's approval.")}</Notice>}
            <Grid className="lg:grid-cols-3">
              <Card title="Trading sessions">
                <KeyValue items={[
                  [t("Open now"), active.length ? active.map(([k, v]) => `${t(CITY[k] ?? k)} (${duration(v.minutes_to_close)})`).join(", ") : t("None")],
                  [t("Next"), s.next ? `${t(CITY[s.next.session] ?? s.next.session)} · ${duration(s.next.opens_in_minutes)}` : DASH],
                  [t("Gold market"), t(s.market === "open" ? "Open" : "Closed")],
                  ...(s.market_closes ? [[t("Next break in"), duration(s.market_closes.in_minutes)] as [string, string]] : []),
                ]} />
              </Card>
              <Card title="Scheduled US releases" subtitle={<>{t("Dates checked on {d}", { d: e.collected_at ?? DASH })}</>}>
                {e.status !== "ok" ? <p className="text-sm text-ink-3">{t("The calendar does not cover this date.")}</p>
                  : (e.upcoming ?? []).length === 0 ? <p className="text-sm text-ink-3">{t("None of the seven US releases followed here in the next 7 days. Other events are not covered.")}</p>
                    : <KeyValue items={(e.upcoming ?? []).map((x) => [t(EVENT[x.kind] ?? x.kind), <Timestamp key={x.at + x.kind} iso={x.at} />])} />}
                {(e.recent ?? []).map((x) => <p key={x.at + x.kind} className="mt-2 text-xs text-ink-3">{t(EVENT[x.kind] ?? x.kind)}: <Timestamp iso={x.at} /></p>)}
              </Card>
              <Card title="COMEX futures">
                <p className="text-sm text-ink-3">{t("No data: the licence is not confirmed and nothing was bought. The calculations are ready and tested on synthetic trades.")}</p>
              </Card>
            </Grid>
            <Card title="Context of the latest gold analysis" subtitle={last ? <Timestamp iso={last.started_at} /> : undefined}>
              {!last?.with_context ? <p className="text-sm text-ink-3">{t("The latest analysis was made without this context.")}</p> : (
                <KeyValue items={[
                  ...["M15", "H1", "H4"].map((tf): [string, React.ReactNode] => {
                    const x = last.trend?.[tf];
                    return [`${t("Trend")} ${tf}`, <span key={tf} className="inline-flex items-center gap-2">{x?.status === "ok" && t(TREND[x.state ?? ""] ?? x.state ?? DASH)}<State item={x} /></span>];
                  }),
                  [t("Dollar, last 24 hours"), <span key="usd" className="inline-flex items-center gap-2">{last.dollar?.status === "ok" && `${formatSigned(last.dollar.change_24_bars_pct ?? null, 2)}%`}<State item={last.dollar} /></span>],
                  [t("Silver, last 24 hours"), <span key="xag" className="inline-flex items-center gap-2">{last.silver?.status === "ok" && `${formatSigned(last.silver.change_24_bars_pct ?? null, 2)}% · ${t("correlation")} ${formatNumber(last.silver.correlation_120_bars ?? null, 2)}`}<State item={last.silver} /></span>],
                ]} />
              )}
            </Card>
          </div>
        );
      }}
    </QueryView>
  );
}
