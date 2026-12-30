// What a decision is about, laid out for reading: a value under its name, a rule as a line. The server sends every part; a part that is missing is not
// shown, and nothing here is computed. Text of the model is marked, and it stays text.
import type { ReactNode } from "react";
import type { AssistantCard, AssistantStudy, AssistantTask, FactoryCondition } from "../../api/types";
import { conditionText } from "../../lib/conditions";
import { DASH } from "../../lib/format";
import { useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Badge, cx, StatusDot } from "../ui";
import { CAMPAIGN_ACTION, DIVERSITY, FIELD_NAME, STAGE, TASK_REASON } from "./text";

export function Row({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <div className="grid grid-cols-[minmax(6.5rem,9rem)_minmax(0,1fr)] gap-x-3 border-t border-line py-1.5 first:border-t-0"><dt className="text-ink-3 [overflow-wrap:anywhere]">{label}</dt><dd className="min-w-0 text-ink [overflow-wrap:anywhere]">{children}</dd></div>;
}

/** The mark of a text the model wrote. */
export function ByAi({ className }: { className?: string }) {
  const t = useT();
  return <span className={cx("inline-block whitespace-nowrap rounded border border-line px-1.5 text-[11px] font-normal leading-4 text-ink-3", className)}>{t("Written by the assistant")}</span>;
}
/** The title of a task: the model's words as they are, the server's in the operator's language. The title of a campaign's action is only a word and a key, so it is said here. */
export function useTitle(): (task: AssistantTask) => string {
  const t = useT();
  const st = useServerText();
  return (task) => (written(task, "title") ? task.title : task.kind === "campaign_action" && task.card?.action ? `${t(CAMPAIGN_ACTION[task.card.action.action] ?? task.card.action.action)}: ${task.card.action.campaign}` : st(task.title));
}
export const written = (task: AssistantTask, field: string) => task.ai_text.some((name) => name === field || name.endsWith(`.${field}`));

const words = (name: string) => name.replaceAll("_", " ");
const isCondition = (x: unknown): x is FactoryCondition => typeof x === "object" && x !== null && "op" in x && "left" in x;
const isRecord = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
/** What a part does not lay out itself. Whoever approves sees every recorded field: one this page does not know is named as the record names it. */
const others = (from: object, shown: readonly string[]) => Object.entries(from).filter(([name, x]) => x !== null && x !== undefined && !shown.includes(name));
/** Recorded as a share of the balance (``spec.Risk``), read as a percentage. */
const SHARES = ["risk_per_trade", "max_daily_loss"];

function Others({ from, shown }: { from: object; shown: readonly string[] }) {
  const rest = others(from, shown);
  return rest.length === 0 ? null : <Tree value={Object.fromEntries(rest)} />;
}

function Condition({ of: c }: { of: FactoryCondition }) {
  return <><span className="font-mono text-xs">{conditionText(c)}</span><Others from={c} shown={["op", "left", "right", "low", "high", "bounds"]} />{isRecord(c.right) && <Others from={c.right} shown={["factor", "of"]} />}</>;
}

/** Any recorded value as names and lines, never as code. */
export function Tree({ value, marks }: { value: unknown; marks?: (name: string) => boolean }) {
  const t = useT();
  if (value === null || value === undefined || value === "") return <>{DASH}</>;
  if (typeof value === "boolean") return <>{t(value ? "Yes" : "No")}</>;
  if (typeof value !== "object") return <span className="whitespace-pre-wrap">{String(value)}</span>;
  if (isCondition(value)) return <Condition of={value} />;
  if (Array.isArray(value)) {
    if (value.length === 0) return <>{DASH}</>;
    if (value.every((x) => typeof x !== "object" || x === null)) return <>{value.map(String).join(" · ")}</>;
    return <ul className="space-y-1.5">{value.map((x, i) => <li key={i}><Tree value={x} /></li>)}</ul>;
  }
  const entries = others(value, []);
  if (entries.length === 0) return <>{DASH}</>;
  if (entries.length === 2 && "factor" in value && "of" in value) return <>{`${String(value.factor)} × ${String(value.of)}`}</>;
  return (
    <dl className="text-[13px]">
      {entries.map(([name, x]) => (isRecord(x) || (Array.isArray(x) && x.some((y) => typeof y === "object"))
        ? <div key={name} className="border-t border-line py-1.5 first:border-t-0"><dt className="text-ink-3">{t(FIELD_NAME[name] ?? words(name))}</dt><dd className="mt-1 border-l border-line pl-3 text-ink [overflow-wrap:anywhere]"><Tree value={x} /></dd></div>
        : <Row key={name} label={<>{t(FIELD_NAME[name] ?? words(name))}{marks?.(name) && <ByAi className="block w-fit" />}</>}>{SHARES.includes(name) && typeof x === "number" ? `${Number((x * 100).toPrecision(10))} %` : <Tree value={x} />}</Row>))}
    </dl>
  );
}

function Part({ title, children, side }: { title: string; children: ReactNode; side?: ReactNode }) {
  const t = useT();
  return <section className="border-t border-line pt-2.5"><h5 className="mb-1 flex flex-wrap items-center gap-2 text-xs font-semibold text-ink-2">{t(title)}{side}</h5>{children}</section>;
}

export function Studies({ studies }: { studies: AssistantStudy[] }) {
  const t = useT();
  return <ul className="mt-1 space-y-1 text-[13px]">{studies.map((x) => <li key={x.id} className="[overflow-wrap:anywhere]"><span className="text-ink">{x.title}</span> <span className="text-ink-3">{[x.id, x.tested ? x.status : t("Not measured yet"), x.date?.slice(0, 10),
    x.same_instrument === false && t("another instrument"), x.same_timeframe === false && t("another timeframe")].filter(Boolean).join(" · ")}</span></li>)}</ul>;
}

function Rules({ rules }: { rules: NonNullable<AssistantCard["rules"]> }) {
  const t = useT();
  const entries = Array.isArray(rules.entries) && rules.entries.every((e) => isRecord(e) && Array.isArray(e.all)) ? rules.entries as Array<{ side?: string; all: unknown[] }> : null;
  const indicators = isRecord(rules.indicators) && Object.values(rules.indicators).every((x) => isRecord(x) && "kind" in x) ? Object.entries(rules.indicators as Record<string, Record<string, unknown>>) : null;
  return (
    <Part title="Rules">
      <dl className="text-[13px]">
        {rules.entries !== undefined && (entries
          ? entries.map((e, i) => <Row key={i} label={e.side ? `${t("Entry")} ${e.side.toUpperCase()}` : t("Entry")}><ul className="space-y-0.5">{e.all.map((c, j) => <li key={j}><Tree value={c} /></li>)}</ul><Others from={e} shown={["side", "all"]} /></Row>)
          : <Row label={t("Entries")}><Tree value={rules.entries} /></Row>)}
        {rules.exits !== undefined && <Row label={t("Exits")}><Tree value={rules.exits} /></Row>}
        {rules.filters !== undefined && <Row label={t("Filters")}><Tree value={rules.filters} /></Row>}
        {rules.indicators !== undefined && <Row label={t("Indicators")}>{indicators
          ? <ul className="space-y-1.5">{indicators.map(([name, x]) => <li key={name}><span className="font-mono text-xs">{`${name} = ${String(x.kind)}(${[x.period, x.source].filter((y) => y !== undefined && y !== null).join(", ")})`}</span>
            {typeof x.exclude_current === "boolean" && <span className="text-xs text-ink-3"> · {t(x.exclude_current ? "without the current bar" : "with the current bar")}</span>}
            <Others from={x} shown={["kind", "period", "source", ...(typeof x.exclude_current === "boolean" ? ["exclude_current"] : [])]} /></li>)}</ul>
          : <Tree value={rules.indicators} />}</Row>}
      </dl>
      <Others from={rules} shown={["entries", "exits", "filters", "indicators"]} />
    </Part>
  );
}

const TEMPLATE = ["instrument", "timeframe", "mechanism", "template"];
const pair = (x: { strategy_id?: string; version?: string } | undefined) => (x?.strategy_id ? `${x.strategy_id}${x.version ? ` v${x.version}` : ""}` : null);

const PARTS = ["brief", "strategy", "rules", "risk", "plan", "trials", "diversity", "evidence", "feasibility", "action", "base"];
/** Everything the operator decides on. */
export function CardDetails({ task }: { task: AssistantTask }) {
  const t = useT();
  const st = useServerText();
  const { card } = task;
  if (!card) return null;
  const { brief, strategy, rules, risk, plan, trials, diversity, evidence, feasibility, action, base } = card;
  const about = { ...brief, ...strategy };
  const count = (x: { n_raw: number; n_sel: number } | null | undefined) => (x ? `${x.n_sel} (N_sel) · ${x.n_raw} (N_raw)` : DASH);
  return (
    <div className="mt-2 space-y-2.5" data-testid="task-card">
      {action && <Part title="Campaign"><dl className="text-[13px]"><Row label={t("Campaign")}>{action.campaign}</Row><Row label={t("Action")}>{t(CAMPAIGN_ACTION[action.action] ?? action.action)}{action.action === "cancel" && <span className="block text-xs text-amber-300">{t("A stopped campaign cannot be resumed.")}</span>}</Row></dl><Others from={action} shown={["campaign", "action"]} /></Part>}
      {(brief || strategy) && (
        <Part title={strategy ? "Strategy" : "What the session works on"}>
          <dl className="text-[13px]">
            {pair(strategy) && <Row label={t("Strategy")}>{pair(strategy)}</Row>}
            {(about.instrument || about.timeframe) && <Row label={t("Market")}>{[about.instrument, about.timeframe].filter(Boolean).join(" · ")}</Row>}
            {brief?.style && <Row label={t("Style")}>{t(brief.style)}</Row>}
            {about.mechanism && <Row label={t("Mechanism")}>{words(about.mechanism)}{brief?.mechanism_means && <span className="block text-xs text-ink-2">{st(brief.mechanism_means)}</span>}</Row>}
            {pair(about.template) && <Row label={t("Template")}>{pair(about.template)}</Row>}
            {strategy?.hypothesis && <Row label={<>{t("Hypothesis")}{written(task, "hypothesis") && <ByAi className="block w-fit" />}</>}><span className="whitespace-pre-wrap">{strategy.hypothesis}</span></Row>}
          </dl>
          {strategy && <Others from={strategy} shown={["strategy_id", "version", "hypothesis", ...TEMPLATE]} />}
          {brief && <Others from={brief} shown={["style", "mechanism_means", ...TEMPLATE, ...(brief.source === "informed_chat" ? ["source"] : [])]} />}
          {brief?.source === "informed_chat" && <p className="mt-1 text-xs text-ink-3">{t("The mechanism was chosen in a chat that has seen results. This is recorded, and every test is counted.")}</p>}
        </Part>
      )}
      {rules && <Rules rules={rules} />}
      {risk && <Part title="Risk of the strategy"><Tree value={risk} /></Part>}
      {diversity && (
        <Part title="Compared with earlier research" side={<Badge tone={DIVERSITY[diversity.level]?.tone ?? "neutral"}>{DIVERSITY[diversity.level]?.label ?? diversity.level}</Badge>}>
          {diversity.same_mechanism ? <p className="text-[13px] text-ink-2">{t("Versions with the same mechanism: {n}", { n: diversity.same_mechanism })}</p> : null}
          {(diversity.records?.length ?? 0) > 0 && <Studies studies={diversity.records!} />}
          <Others from={diversity} shown={["level", "mechanism", "same_mechanism", "records"]} />
        </Part>
      )}
      {evidence && (
        <Part title="Before anything is tested">
          <dl className="text-[13px]">
            {evidence.closed_family && <Row label={t("Ended family")}>{st(evidence.closed_family)}</Row>}
            {evidence.near_family && <Row label={t("Close to an ended family")}>{st(evidence.near_family)}</Row>}
            {evidence.new_information !== undefined && <Row label={<>{t("What is new")}{evidence.new_information && written(task, "new_information") && <ByAi className="block w-fit" />}</>}><span className="whitespace-pre-wrap">{evidence.new_information ?? DASH}</span></Row>}
            {evidence.reason && <Row label={<>{t("Why this test")}{written(task, "evidence.reason") && <ByAi className="block w-fit" />}</>}><span className="whitespace-pre-wrap">{evidence.reason}</span></Row>}
            <Row label={t("Measured against")}>{st(evidence.baseline)}</Row>
            <Row label={t("Standing")}>{st(evidence.standing)}</Row>
          </dl>
          <Others from={evidence} shown={["standing", "baseline", "closed_family", "near_family", "new_information", "reason"]} />
        </Part>
      )}
      {feasibility && (
        <Part title="Can it be tested?" side={<Badge tone={feasibility.possible ? "ok" : "bad"}>{feasibility.possible ? "Yes" : "No"}</Badge>}>
          <ul className="space-y-0.5 text-[13px]">
            {Object.entries(feasibility.stages ?? {}).map(([name, stage]) => <li key={name} className="flex flex-wrap items-baseline gap-x-2"><StatusDot tone={stage.can_run ? "ok" : "warn"} /><span className="text-ink">{t(STAGE[name] ?? words(name))}</span>
              <span className="text-ink-3">{t(stage.can_run ? "can run" : "cannot run")}{stage.reason && ` · ${TASK_REASON[stage.reason] ? t(TASK_REASON[stage.reason]!) : st(stage.reason)}`}</span></li>)}
          </ul>
        </Part>
      )}
      {(plan || trials) && (
        <Part title="Plan, costs and counted trials">
          <dl className="text-[13px]">
            {plan?.runs !== undefined && <Row label={t("Backtest runs")}>{plan.runs}</Row>}
            {plan?.trials !== undefined && <Row label={t("New counted trials")}>{plan.trials}</Row>}
            {plan?.scenarios && <Row label={t("Scenarios")}>{plan.scenarios.map(words).join(" · ")}</Row>}
            {plan?.cost_profile && <Row label={t("Cost profile")}>{plan.cost_profile}</Row>}
            {plan?.ai_usd !== undefined && <Row label={t("AI cost")}>{plan.ai_usd === 0 ? t("None") : `${plan.ai_usd} USD`}</Row>}
            {plan?.max_duration_hours !== undefined && <Row label={t("Hours at most")}>{plan.max_duration_hours}</Row>}
            {trials && <><Row label={t("Trials before")}>{count(trials.before)}</Row><Row label={t("Trials after")}>{count(trials.after)}</Row></>}
          </dl>
          {plan && <Others from={plan} shown={["runs", "trials", "scenarios", "cost_profile", "ai_usd", "max_duration_hours"]} />}
        </Part>
      )}
      {others(card, PARTS).length > 0 && <Part title="Also recorded"><Others from={card} shown={PARTS} /></Part>}
      {base && <p className="border-t border-line pt-2 text-xs text-ink-3">{t("Prepared on release {release}, settings version {n}. If either changes, it has to be prepared again.", { release: base.release ?? DASH, n: base.settings_version ?? DASH })}</p>}
    </div>
  );
}

/** The complete record behind the card, and the hash the approval is bound to. */
export function Exactly({ task, open }: { task: AssistantTask; open?: boolean }) {
  const t = useT();
  const { card: _, ...params } = task.params; // the card is what stands above
  return (
    <details open={open} className="mt-2 text-xs">
      <summary className="cursor-pointer py-1 text-ink-2 max-sm:py-3">{t("Recorded parameters")}</summary>
      <div role="group" aria-label={t("Recorded parameters")}><Tree value={params} marks={(name) => written(task, name)} /></div>
      <p className="mt-1.5 border-t border-line pt-1.5 font-mono text-[11px] text-ink-3 [overflow-wrap:anywhere]">{`sha256 ${task.params_sha256}`}</p>
    </details>
  );
}
