// v03.22.0 (U1): the compact active-execution indicator in the header (cheap endpoint, every 30 s).
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "../api/client";
import { Badge } from "./ui";
import { useT } from "../lib/i18n";

/** v03.22.0: the compact header indicator (cheap endpoint, 30 s). */
export function ActiveExecutionsIndicator() {
  const t = useT();
  const q = useQuery({ queryKey: ["executions-active"], queryFn: api.executionsActive, refetchInterval: 30_000 });
  const n = q.data?.active;
  const title = q.data ? t("{running} running · {queued} queued · {ai} AI PAPER · {looks} confirmatory", {
    running: q.data.jobs_running + q.data.campaigns_running + q.data.studies_running, queued: q.data.jobs_queued,
    ai: q.data.analysis, looks: q.data.confirmatory_looks.length }) : t("Execution Monitor");
  return (
    <Link to="/executions" className="inline-flex shrink-0" title={title} data-testid="active-executions">
      <Badge tone={n ? "info" : "neutral"}>{n == null ? t("Executions") : n ? t("{n} executing", { n }) : t("Idle")}</Badge>
    </Link>
  );
}

