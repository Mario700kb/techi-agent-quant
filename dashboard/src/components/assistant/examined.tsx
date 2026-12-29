// What became of a recommendation: the audit of its claims, the change, its release and what the platform recorded since. Reviewed text and counts of the
// server, never the assistant's own word. "Enough cases" is no success: how it ended is recorded by the operator, in its own section.
import type { ReactNode } from "react";
import { useAssistantTask } from "../../api/hooks";
import type { AssistantExamined, AssistantTask } from "../../api/types";
import { useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Badge, Timestamp } from "../ui";
import { Row } from "./card";
import { CAUSE, EXAMINED_STAGE, VERDICT } from "./text";

/** The counts worth a line, in the order they are read. A list is shown as "name: number". */
const FIGURES: Record<string, string> = {
  directional_decisions: "Decisions to buy or sell", refused: "Refused entries", refused_without_a_reason: "Refused without a reason", closed_trades: "Closed trades",
  closed_without_exit_evidence: "Closed without evidence of the exit", without_a_named_limit: "Without a named limit", positions_opened: "Positions opened",
  partial_runs: "Partial analyses", runs: "Analyses", entries: "Entries", days_with_runs: "Days with analyses",
};

export function Examined({ task }: { task: AssistantTask }) {
  const t = useT();
  const st = useServerText();
  const listed = task.examined;
  const single = useAssistantTask(task.id, Boolean(listed?.measurement && listed.installed_since)); // the counts are read for one entry, never for the list
  if (!listed) return null;
  const x: AssistantExamined = single.data?.examined ?? listed;
  const points = (label: string, items: ReactNode[]) => items.length > 0 && <Row label={t(label)}><ul className="space-y-1.5">{items.map((item, i) => <li key={i}>{item}</li>)}</ul></Row>;
  const m = x.measured;
  const word = (code: string) => t(CAUSE[code] ?? code.replaceAll("_", " "));
  const rows = [...(m?.by_cause ?? []).map((c) => [`${word(c.code)}: ${word(c.cause)}`, c.n] as const), ...(m?.failures ?? []).map((f) => [`${f.agent}: ${word(f.kind)}`, f.n] as const),
    ...(m?.experiments ?? []).map((e) => [e.key, `${e.pairs_started} / ${e.pairs_needed}`] as const)];
  return (
    <section aria-label={t("What was found and changed")} data-testid="examined" className="rounded-lg border border-line bg-surface-2/60 p-3">
      <h4 className="flex flex-wrap items-center gap-2 font-semibold text-ink">{t("What was found and changed")}
        <Badge tone={VERDICT[x.verdict]?.tone ?? "neutral"}>{VERDICT[x.verdict]?.label ?? x.verdict}</Badge><Badge tone={EXAMINED_STAGE[x.stage]?.tone ?? "neutral"}>{EXAMINED_STAGE[x.stage]?.label ?? x.stage}</Badge></h4>
      {x.waits_for_operator && <p className="mt-2 rounded-lg border border-amber-500 px-3 py-2 text-ink"><strong className="font-semibold text-amber-300">{t("Waits for you")}.</strong> {st(x.waits_for_operator)}</p>}
      <dl className="mt-2">
        {points("Its claims", x.findings.map((f) => <><span className="font-medium">{st(f.claim)}</span> <Badge tone={VERDICT[f.verdict]?.tone ?? "neutral"}>{VERDICT[f.verdict]?.label ?? f.verdict}</Badge><span className="block text-ink-2">{st(f.found)}</span></>))}
        {points("Changed", x.changes.map((c) => st(c)))}
        {points("Not done, and why", x.not_done.map((c) => st(c)))}
        {x.measurement && <Row label={t("Measured after the installation")}><span className="block">{st(x.measurement.question)}</span>
          <span className="block text-ink-2">{t("Before")}: {st(x.measurement.baseline)}</span>
          {m ? <><span className="mt-1 block text-ink-2">{t(m.enough ? "{n} cases recorded, enough to read them" : "{n} of {needs} cases recorded, too few to conclude anything", { n: m.cases, needs: x.measurement.needs })}</span>
            <ul className="tabular-nums">{Object.entries(FIGURES).filter(([k]) => typeof m[k] === "number").map(([k, label]) => <li key={k}>{t(label)}: {String(m[k])}</li>)}
              {rows.slice(0, 12).map(([name, n]) => <li key={name}>{name}: {n}</li>)}</ul></>
            : <span className="mt-1 block text-ink-3">{t(x.installed_since && (single.isError || single.data) ? "The counts could not be read." : x.installed_since ? "Loading" : "It begins when the release is installed.")}</span>}</Row>}
        {x.release && <Row label={t("Release")}>{x.release} · {x.installed_since ? <>{t("installed since")} <Timestamp iso={x.installed_since} /></> : t("not installed")}</Row>}
        <Row label={t("Evidence of the work")}><span className="block">{x.issue}{x.commits.length > 0 && <> · {t("commits")} {x.commits.map((c) => c.slice(0, 8)).join(", ")}</>} · {t("examined on")} {x.reviewed}</span>
          {x.tests.length > 0 && <details><summary className="cursor-pointer text-ink-3">{t("Tests: {n}", { n: x.tests.length })}</summary><ul className="text-xs text-ink-2">{x.tests.map((name) => <li key={name}>{name}</li>)}</ul></details>}</Row>
      </dl>
      <p className="mt-2 text-xs text-ink-3">{t("Written code is no success. How it ended is recorded by you.")}</p>
    </section>
  );
}
