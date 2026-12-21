// How far the registered versions got (V3.1). Counted from the version list; a version is in exactly one lifecycle state, and a research result next to
// it is evidence, never a state.
import { useCallback, useRef, useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useManagerList } from "../api/hooks";
import type { ManagerRow } from "../api/types";
import { T, useT } from "../lib/i18n";
import { ShareRow } from "./Columns";
import { LINK } from "./enginePanels";
import { Card, NoRows } from "./ui";

/** True once the element has been on the screen: what stands below the fold is not read before it is seen. */
function useSeen(always: boolean): [(el: HTMLElement | null) => void, boolean] {
  const [seen, setSeen] = useState(always || typeof IntersectionObserver === "undefined");
  const watch = useRef<IntersectionObserver | null>(null);
  const ref = useCallback((el: HTMLElement | null) => {
    watch.current?.disconnect();
    if (!el || typeof IntersectionObserver === "undefined") return;
    watch.current = new IntersectionObserver((rows) => { if (rows.some((r) => r.isIntersecting)) { setSeen(true); watch.current?.disconnect(); } });
    watch.current.observe(el);
  }, []);
  return [ref, seen];
}

/** How far the registered versions got: each row with its own denominator (Figma "Research pipeline"). ``compact``: two columns, on the overview. */
export function ResearchPipeline({ compact = false }: { compact?: boolean }) {
  const t = useT();
  const [box, seen] = useSeen(!compact);
  const registry = useManagerList({ view: "active" }, seen);
  const versions = registry.data?.versions;
  const program = useQuery({ queryKey: ["program-summary"], queryFn: api.programSummary, staleTime: 60_000 }).data;
  const n = (match: (r: ManagerRow) => boolean) => (versions ?? []).filter(match).length;
  const total = versions?.length ?? 0;
  const stressed = n((r) => r.research?.development === "pass");
  const robust = n((r) => r.research?.robustness === "pass");
  const later: ManagerRow["state"][] = ["qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed", "demo_eligible"];
  const reached = (states: ManagerRow["state"][]) => n((r) => states.includes(r.state));
  const qualified = reached(["qualification_passed", "holdout_pending", "holdout_validated", ...later]);
  const validated = reached(["holdout_validated", ...later]);
  const share = (x: number) => (total ? x / total : 0);
  const rows: Array<[string, number, string, string, boolean?]> = [
    ["Campaigns", program ? share(program.campaigns.total) : 0, String(program?.campaigns.total ?? "—"), program ? t("campaigns · {r} running", { r: program.campaigns.by_status.running ?? 0 }) : ""],
    ["Development", share(total), String(total), t("versions in the strategy registry")],
    ["Combined stress", share(stressed), String(stressed), t("of {n} versions", { n: total })],
    ["Robustness", share(robust), String(robust), t("of {n} after stress", { n: stressed })],
    ["Candidate", share(robust), String(robust), t("of {n} robust", { n: robust })],
    ["Qualification", share(qualified), String(qualified), t("of {n} candidates passed", { n: robust })],
    ["Validation (hold-out)", share(validated), String(validated), t("sealed")],
    ["Native acceptance", 0, "—", t("not recorded per version")],
    ["PAPER eligible", share(reached(later)), String(reached(later)), t("needs operator approval")],
    ["DEMO", 0, "—", t("locked in code"), true],
  ];
  return (
    <div ref={box} className="grid min-w-0"><Card title="Research pipeline" subtitle={compact ? "Units and denominators on each row. Research does not feed Intraday or Scalping." : "versions unless noted"} actions={compact ? <Link to="/research" className={LINK}><T>Open</T></Link> : undefined}>
      {versions ? (
        <div className={compact ? "grid gap-x-8 gap-y-2 xl:grid-flow-row xl:grid-cols-2" : "grid gap-2"}>
          {(compact ? rows.slice(1, 9) : rows).map(([label, part, value, note, locked]) => <ShareRow key={label} label={t(label)} share={part} value={value} note={note} locked={locked} />)}
        </div>
      ) : <NoRows reads={[registry]} title="No strategy version recorded" />}
    </Card></div>
  );
}
