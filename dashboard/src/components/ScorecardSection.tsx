// Controls, section B: the recorded OD-07 measurement of the agents. The scheduled host run writes the figures; this page shows them and computes no result.
// A key the server leaves out is not known: a dash, never 0 and never a loss.
import { useState, type ReactNode } from "react";
import { useOnScreen, useScorecard } from "../api/hooks";
import type { ScorecardAgent, ScorecardBin, ScorecardFigures, ScorecardInterval, ScorecardPeriod, ScorecardPeriodName, ScorecardSkill, ScorecardSubject, ScorecardVersion, ScorecardView } from "../api/types";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { T, useT, type Vars } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { useWidth } from "./CandleChart";
import { Pick } from "./controlSections";
import { TechDetails } from "./kit";
import { agentColor } from "./market";
import { Badge, cx, DataTable, EmptyState, KeyValue, Notice, QueryView, Timestamp, type Column } from "./ui";

type Translate = (text: string, vars?: Vars) => string;
const AGENTS: readonly ScorecardAgent[] = ["deepseek", "gemini", "claude", "gpt", "nvidia"];
const NAMES: Record<ScorecardAgent, string> = { deepseek: "DeepSeek", gemini: "Gemini", claude: "Claude", gpt: "GPT", nvidia: "NVIDIA" };
const NOT_ENOUGH = "Insufficient evidence";
/** The server gives a count and no figure for a group of fewer than 10. */
const TOO_FEW = "too few to show";
/** Every verdict of the measurement (server: intelligence/scorecard.py). An unknown one is shown as written. */
const VERDICT: Record<string, [Tone, string]> = {
  too_few_sessions: ["warn", NOT_ENOUGH], not_known_yet: ["warn", NOT_ENOUGH],
  knows_direction: ["ok", "Knows direction"], wrong_direction: ["bad", "Wrong direction"],
  carries_information: ["ok", "Calls pay their costs"], does_not_pay: ["bad", "Calls do not pay their costs"],
};
const UNREADABLE: Record<string, string> = {
  no_usable_bars: "no usable bars", no_broker_server: "broker server not recorded", no_pip_size: "pip size not recorded", fusion_rules_not_replayable: "fusion rules cannot be repeated",
};
const VIEWS = [["", "Cumulative"], ["month", "Month"], ["week", "Week"], ["day", "Day"]] as const;

const known = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);
const count = (v: number | null | undefined) => (known(v) ? formatNumber(v, 0) : DASH);
const score = (v: number | null | undefined) => (known(v) ? formatNumber(v, 4) : DASH);
const share = (v: number | null | undefined) => formatPercent(v, 1);
const added = (o: Record<string, number | null>) => Object.entries(o).filter((x): x is [string, number] => known(x[1]) && x[1] > 0);
/** Why there is no report: nothing written yet, or figures that exist and cannot be shown now (an unreadable file, a closed or unregistered measurement). */
type Missing = null | "nothing_yet" | "not_available";
const missing = (view: ScorecardView): Missing => (view.report ? null : view.reason === "not_written" ? "nothing_yet" : "not_available");
const NOT_NOW = "not available now";
/** The server names a session by its date; a failure of the whole run is no session ("all"). */
const isSession = (name: string) => /^\d{4}-\d{2}-\d{2}$/.test(name);
const Sub = ({ children }: { children: ReactNode }) => <span className="block text-xs font-normal text-ink-3">{children}</span>;

export function ScorecardSection() {
  const t = useT();
  const [ref, seen] = useOnScreen<HTMLElement>();
  const query = useScorecard(seen);
  return (
    <section ref={ref} aria-label={t("Decision Intelligence · OD-07")} className="min-w-0 rounded-xl border border-line bg-surface p-4">
      <header className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[21px] font-semibold leading-8 text-ink">{t("Decision Intelligence · OD-07")}</h2>
        <div className="flex flex-wrap gap-2"><Badge tone="accent">{t("Forecast evaluation")}</Badge><Badge>{t("Read only")}</Badge></div>
      </header>
      <QueryView query={query}>{(view) => <Scorecard view={view} />}</QueryView>
    </section>
  );
}

function Scorecard({ view }: { view: ScorecardView }) {
  const t = useT();
  return (
    <div className="space-y-4">
      <p className="rounded-md bg-surface-2 px-3 py-2 text-sm text-ink-3">
        {t("Did the price rise as often as each agent said, 60 minutes later? {n} sessions are a minimum, not a guarantee of a conclusion. No result changes a weight, the quorum, a prompt or a strategy by itself.", { n: view.min_sessions })}
      </p>
      {!view.available && (view.reason === "unreadable"
        ? <Notice tone="warn" title="The figures could not be read"><T>The recorded sessions are not affected. The next scheduled run writes the figures again.</T></Notice>
        : <Notice tone="info" title="No figures yet"><T>The first record appears after the scheduled run.</T></Notice>)}
      <Tiles view={view} />
      <Problems view={view} />
      <Agents view={view} />
      <div className="grid gap-4 2xl:grid-cols-2"><SessionStrip view={view} /><Calibration view={view} /></div>
      {view.status && <TechDetails summary="Coverage and protocol"><Coverage view={view} status={view.status} /></TechDetails>}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ progress and faults
function Tile({ label, value, note }: { label: string; value: ReactNode; note: ReactNode }) {
  const t = useT();
  return (
    <div className="min-w-0 rounded-lg border border-line p-3">
      <div className="text-[13px] text-ink-3">{t(label)}</div>
      <div className="num mt-1.5 flex min-h-8 flex-wrap items-center gap-2 whitespace-nowrap text-2xl font-semibold leading-8 max-sm:text-xl text-ink">{value}</div>
      <div className="mt-1 text-xs text-ink-3">{note}</div>
    </div>
  );
}

function Tiles({ view }: { view: ScorecardView }) {
  const t = useT();
  const { status, run } = view;
  const now = (empty: string) => t(missing(view) === "not_available" && !status ? NOT_NOW : empty);
  const goes = status?.registered && status.protocol_unchanged; // sessions are still being recorded
  const said = status ? Object.values(status.last_7_days.probability) : [];
  const answers = said.reduce((n, x) => n + x.answers, 0), given = said.reduce((n, x) => n + x.given, 0);
  const [tone, word]: [Tone, string] = view.overdue ? ["warn", "Overdue"] : run && run.failed.length > 0 ? ["bad", "Failed"] : ["ok", "OK"];
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Tile label="Registered sessions" value={status ? count(status.sessions_recorded) : DASH}
        note={status && !goes ? t("No further session is recorded") : status ? t(status.sessions_recorded < view.min_sessions ? "of the {n} needed before any conclusion" : "The minimum of {n} is reached: no guarantee of a conclusion", { n: view.min_sessions }) : now("No session count yet")} />
      <Tile label="Pending sessions" value={status ? count(status.sessions_waiting.length) : DASH} note={status && !goes ? t("Completed, not recorded") : status || missing(view) === "nothing_yet" ? t("Completed, waiting for record") : t(NOT_NOW)} />
      <Tile label="Valid probabilities" value={answers > 0 ? `${count(given)} / ${count(answers)}` : DASH}
        note={answers > 0 ? t("{n} missing · five agents, last 7 days", { n: answers - given }) : now("No answer in the last 7 days")} />
      <Tile label="Last registration" value={status?.last_session ?? DASH}
        note={run ? <span className="flex flex-wrap items-center gap-x-2 gap-y-1"><span>{t("Last scheduled run")} <Timestamp iso={run.at} /></span><Badge tone={tone}>{t(word)}</Badge></span> : now("No scheduled run yet")} />
    </div>
  );
}

/** Only what is wrong or missing, in plain words. */
function Problems({ view }: { view: ScorecardView }) {
  const t = useT();
  const { status, report, run } = view;
  const list: ReactNode[] = [];
  if (view.overdue) list.push(<>{t("The figures should be renewed every hour. The server's timer has not run since:")} <Timestamp iso={view.written_at} relative={false} /></>);
  if (status && !status.registered) list.push(t("The measurement is not registered. No session is recorded until it is registered."));
  if (status?.registered && !status.protocol_unchanged) list.push(t("The measurement is closed: its rules differ from the registered ones. No further session is recorded until there is a new decision."));
  if (status && !status.retention_is_enough) list.push(t("The quote history is kept too briefly for this measurement."));
  const running = status?.registered && status.protocol_unchanged;
  for (const f of run?.failed ?? []) if (!isSession(f.session)) { if (running) list.push(<>{t("The last scheduled run recorded nothing.")} <span className="font-mono text-xs">{f.error}</span></>); }
    else list.push(<>{t("Session {day} could not be recorded; it is tried again at the next run.", { day: f.session })} <span className="font-mono text-xs">{f.error}</span></>);
  if (status?.waiting_beyond_the_quote_history.length) list.push(t("Waiting longer than the quotes are kept, so results are lost: {days}", { days: status.waiting_beyond_the_quote_history.join(", ") }));
  if (report?.sessions_with_pruned_quotes.length) list.push(t("Recorded after part of the quotes had been deleted: {days}", { days: report.sessions_with_pruned_quotes.join(", ") }));
  if (report && report.runs_without_result > 0) list.push(t("Scheduled analyses without any result: {n}", { n: report.runs_without_result }));
  const unreadable = added(report?.unreadable_runs ?? status?.last_7_days.unreadable_runs ?? {});
  if (unreadable.length) list.push(t("Analyses that could not be measured in full: {list}", { list: unreadable.map(([k, n]) => `${t(UNREADABLE[k] ?? k)} ${n}`).join(", ") }));
  if (!list.length) return null;
  return <Notice tone={run?.failed.length || (status?.registered && !status.protocol_unchanged) ? "bad" : "warn"} title="Failures and gaps"><ul className="list-disc space-y-1 pl-4">{list.map((x, i) => <li key={i}>{x}</li>)}</ul></Notice>;
}

function leftOut(key: string, t: Translate): string {
  const [kind, value] = [key.split(" ")[0], key.slice(key.indexOf(" ") + 1)];
  return kind === "trigger" ? t("not started by the schedule ({x})", { x: value }) : kind === "timeframe" ? t("timeframe {x}", { x: value }) : t(key);
}

function Coverage({ view, status }: { view: ScorecardView; status: NonNullable<ScorecardView["status"]> }) {
  const t = useT();
  const r = view.report;
  const left = added(r?.runs_left_out ?? status.last_7_days.runs_left_out);
  return (
    <div className="grid gap-x-8 gap-y-2 lg:grid-cols-2">
      <KeyValue items={[
        ["Analyses in the recorded sessions", count(r?.decisions)],
        ["Without a price 60 minutes later", count(r?.without_outcome["60"])],
        ["Too early to compare with earlier sessions", count(r?.warming_up)],
        [r ? "Not measured, by reason" : "Not measured in the last 7 days, by reason", left.length ? left.map(([k, n]) => `${leftOut(k, t)} ${n}`).join(", ") : DASH],
      ]} />
      <KeyValue items={[
        ["Measured from", <Timestamp key="f" iso={status.from} relative={false} />],
        ["Last recorded session", status.last_session ?? DASH],
        ["Last analysis seen", <Timestamp key="l" iso={status.last_decision_at} relative={false} />],
        [status.registered && status.protocol_unchanged ? "Registered protocol" : "Protocol of this release (not the registered one)", <span key="p" className="font-mono text-xs">{status.protocol_sha256.slice(0, 12)}</span>],
      ]} />
    </div>
  );
}

// ------------------------------------------------------------------------------------------ the agents
/** Every version of a subject once: those of the recorded sessions, then the ones only seen since. Oldest first. */
function versionsOf(view: ScorecardView, subject: ScorecardSubject): ScorecardVersion[] {
  const found = new Map<string, ScorecardVersion>();
  for (const v of [...(view.report?.versions_seen[subject] ?? []), ...(view.status?.last_7_days.versions[subject] ?? [])]) {
    const same = found.get(v.version); // recorded earlier and in use again: one version, over its whole life
    found.set(v.version, same ? { ...same, first: at(v.first) < at(same.first) ? v.first : same.first, last: at(v.last) > at(same.last) ? v.last : same.last } : v);
  }
  return [...found.values()].sort((a, b) => at(a.last) - at(b.last));
}
const at = (iso: string) => Date.parse(iso);
const NEW_YORK = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" });
/** The start of the day, week (its Monday) or month a moment belongs to, as the server names it: a session has the date of its 17:00 close in New York. */
function periodOf(iso: string, period: ScorecardPeriodName): string {
  const day = NEW_YORK.format(at(iso) + 7 * 3_600_000);
  if (period !== "week") return period === "day" ? day : day.slice(0, 7);
  const date = new Date(`${day}T00:00:00Z`);
  return new Date(date.getTime() - ((date.getUTCDay() + 6) % 7) * 86_400_000).toISOString().slice(0, 10);
}
const NO_VALUE = "not recorded";
const contextOf = (v: ScorecardVersion) => [v.context ?? NO_VALUE, v.context_fields].filter(Boolean).join(" · ");
const partsOf = (v: ScorecardVersion) => (v.fusion !== undefined || v.epoch !== undefined ? [v.fusion ?? NO_VALUE, v.epoch ?? NO_VALUE] : [v.model ?? NO_VALUE, v.prompt ?? NO_VALUE, contextOf(v)]);

function VersionName({ v, more = 0 }: { v: ScorecardVersion | undefined; more?: number }) {
  const t = useT();
  if (!v) return <>{DASH}</>;
  return <span className="font-mono text-xs">{partsOf(v).map((x) => t(x)).join(" · ")}{more > 0 && <Sub>{t("Earlier versions: {n}", { n: more })}</Sub>}</span>;
}

function Accuracy({ hit, votes, sessions }: { hit: ScorecardInterval | undefined; votes: number | undefined; sessions?: number }) {
  const t = useT();
  if (!votes) return <>{DASH}</>;
  const n = known(sessions) ? t("{n} signals in {s} sessions", { n: votes, s: sessions }) : t("{n} BUY or SELL signals", { n: votes });
  if (!known(hit?.estimate)) return <>{DASH}<Sub>{t(TOO_FEW)} · {n}</Sub></>;
  const range = known(hit.ci_low) && known(hit.ci_high) ? `${share(hit.ci_low)} … ${share(hit.ci_high)}` : t(NOT_ENOUGH);
  return <span title={t("Of its BUY and SELL calls, how often the price had moved that way after 60 minutes")}>{share(hit.estimate)}<Sub>{range} · {n}</Sub></span>;
}

function Verdict({ verdict, sessions, since, min, gone }: { verdict: string | undefined; sessions: number | undefined; since: string | null | undefined; min: number; gone?: boolean }) {
  const t = useT();
  if (gone) return <>{DASH}<Sub>{t(NOT_NOW)}</Sub></>;
  const [tone, word] = VERDICT[verdict ?? "too_few_sessions"] ?? ["neutral", verdict!];
  const colour = tone === "ok" ? "text-emerald-600 dark:text-emerald-400" : tone === "bad" ? "text-rose-700 dark:text-rose-300" : tone === "warn" ? "text-amber-700 dark:text-amber-300" : "text-ink";
  const why = verdict === undefined ? t("nothing recorded yet") : verdict === "too_few_sessions" ? t("{n} of {m} sessions", { n: count(sessions), m: min })
    : verdict === "not_known_yet" ? t("{n} sessions, no conclusion yet", { n: count(sessions) }) : since ? t("since session {day}", { day: since }) : null;
  return <span className={cx("font-medium", colour)}>{t(word)}{why && <Sub>{why}</Sub>}</span>;
}

function Agents({ view }: { view: ScorecardView }) {
  const t = useT();
  const [period, setPeriod] = useState("");
  const [from, setFrom] = useState("");
  const [filter, setFilter] = useState({ model: "", prompt: "", context: "" });
  const all = AGENTS.flatMap((agent) => versionsOf(view, agent).map((v) => ({ agent, v })));
  const options = (value: (v: ScorecardVersion) => string) => [...new Set(all.map((x) => value(x.v)))].sort().map((x) => [x, x] as const);
  const model = (v: ScorecardVersion) => v.model ?? NO_VALUE, prompt = (v: ScorecardVersion) => v.prompt ?? NO_VALUE;
  const byVersion = Boolean(filter.model || filter.prompt || filter.context);
  const buckets = period ? [...(view.report?.views[period as ScorecardPeriodName] ?? [])].reverse() : [];
  const bucket = buckets.find((b) => b.from === from) ?? buckets[0];
  // a version is described over its whole life and a period over all versions: the server gives no figure for both at once
  const choose = (part: Partial<typeof filter>) => { setPeriod(""); setFilter({ ...filter, ...part }); };
  const choosePeriod = (value: string) => { setPeriod(value); setFrom(""); setFilter({ model: "", prompt: "", context: "" }); };
  const help = period ? "A period has calls, sessions and accuracy only. Probabilities, the Brier score and the evidence are judged over all sessions together."
    : byVersion ? "Two versions met different markets: their difference is no test of the change. A version never gets a verdict of its own." : null;
  return (
    <div className="min-w-0">
      <div className="mb-2 flex flex-wrap items-center gap-2" role="group" aria-label={t("Evaluation filters")}>
        <span className="text-[13px] text-ink-3 max-sm:hidden">{t("View")}</span>
        <Pick label="Evaluation period" value={period} onChange={choosePeriod} options={VIEWS} />
        {period && buckets.length > 0 && <Pick label="Period start" value={bucket?.from ?? ""} onChange={setFrom} options={buckets.map((b) => [b.from, b.from] as const)} />}
        <Pick label="Model" first="All models" value={filter.model} onChange={(x) => choose({ model: x })} options={options(model)} />
        <Pick label="Prompt version" first="All prompt versions" value={filter.prompt} onChange={(x) => choose({ prompt: x })} options={options(prompt)} />
        <Pick label="Context version" first="All context versions" value={filter.context} onChange={(x) => choose({ context: x })} options={options(contextOf)} />
        <span className="text-[13px] text-ink-3">{t("Descriptive versions only")}</span>
      </div>
      {help && <p className="mb-2 text-xs text-ink-3">{t(help)}</p>}
      {byVersion ? (
        <Versions view={view} empty="No version matches these filters" rows={all.filter(({ v }) => (!filter.model || model(v) === filter.model) && (!filter.prompt || prompt(v) === filter.prompt) && (!filter.context || contextOf(v) === filter.context))} />
      ) : <Subjects view={view} bucket={bucket} period={period as ScorecardPeriodName | ""} />}
    </div>
  );
}

function useSubjectName(): (subject: ScorecardSubject) => string {
  const t = useT();
  return (subject) => (subject === "fusion" ? t("Fused decision") : NAMES[subject]);
}

function Subjects({ view, bucket, period }: { view: ScorecardView; bucket: ScorecardPeriod | undefined; period: ScorecardPeriodName | "" }) {
  const t = useT();
  const name = useSubjectName();
  const rows = [...AGENTS, "fusion" as const].map((subject) => ({ subject, f: view.report?.subjects[subject], of: bucket?.subjects[subject],
    versions: versionsOf(view, subject).filter((v) => !period || (bucket && periodOf(v.first, period) <= bucket.from && bucket.from <= periodOf(v.last, period))) }));
  type Row = (typeof rows)[number];
  const cumulative = (value: (skill: ScorecardSkill) => ReactNode) => ({ subject, f }: Row) =>
    period ? <span title={t("Not given for a period")}>{DASH}</span> : subject === "fusion" ? <span title={t("The fused decision states no probability")}>{DASH}</span> : f?.skill ? value(f.skill) : DASH;
  const columns: Column<Row>[] = [
    { key: "agent", header: "Agent", cell: (x) => <span className="text-sm font-semibold text-ink">{name(x.subject)}</span> },
    { key: "version", header: "Model / prompt / context", wrap: true, cell: (x) => (period && !x.versions.length ? <span title={t("Not given for a period")}>{DASH}</span> : <VersionName v={x.versions.at(-1)} more={x.versions.length - 1} />) },
    { key: "given", header: "Probabilities", cell: cumulative((s) => (known(s.with_probability) && known(s.answers) ? `${count(s.with_probability)} / ${count(s.answers)}` : DASH)) },
    { key: "resolved", header: "Resolved · 60m", cell: cumulative((s) => count(s.measured)) },
    { key: "brier", header: "Brier score ↓", cell: cumulative((s) => score(s.brier)) },
    { key: "base", header: "Brier baseline ↓", cell: cumulative((s) => score(s.brier_of_the_base_probability)) },
    { key: "hit", header: "Direction accuracy", cell: (x) => (period
      ? x.of && x.of.calls > 0 ? <>{share(x.of.hit_rate)}<Sub>{!known(x.of.hit_rate) && `${t(TOO_FEW)} · `}{t("{n} signals in {s} sessions", { n: x.of.calls, s: x.of.sessions })}</Sub></> : DASH
      : <Accuracy hit={x.f?.direction_60.hit_rate} votes={x.f?.direction_60.votes} />) },
    { key: "evidence", header: "Cumulative evidence", cell: (x) => {
      const v = x.subject === "fusion" ? x.f?.calls : x.f?.skill;
      return <Verdict verdict={v?.verdict} sessions={v?.sessions} since={v?.since} min={view.min_sessions} gone={missing(view) === "not_available"} />;
    } },
  ];
  return <DataTable rows={rows} rowKey={(x) => x.subject} columns={columns} expand={(x) => <SubjectDetails view={view} subject={x.subject} f={x.f} />} />;
}

/** What each version did: a description, never a verdict. */
function Versions({ view, rows, empty }: { view: ScorecardView; empty?: string; rows: Array<{ agent: ScorecardSubject; v: ScorecardVersion }> }) {
  const name = useSubjectName();
  const figures = ({ agent, v }: { agent: ScorecardSubject; v: ScorecardVersion }) => view.report?.subjects[agent]?.versions.find((x) => x.version === v.version);
  return (
    <DataTable rows={rows} rowKey={(x) => `${x.agent}:${x.v.version}`} empty={empty && <EmptyState compact title={empty} />}
      columns={[
        { key: "agent", header: "Agent", cell: (x) => <span className="text-sm font-semibold text-ink">{name(x.agent)}</span> },
        { key: "version", header: rows.some((x) => x.agent === "fusion") ? "Fusion rules / epoch" : "Model / prompt / context", wrap: true, cell: (x) => <VersionName v={x.v} /> },
        { key: "first", header: "First answer", cell: (x) => <Timestamp iso={x.v.first} relative={false} /> },
        { key: "last", header: "Last answer", cell: (x) => <Timestamp iso={x.v.last} relative={false} /> },
        { key: "answers", header: "Measured answers", align: "right", cell: (x) => count(figures(x)?.answers) },
        { key: "calls", header: "Calls measured", align: "right", cell: (x) => count(figures(x)?.votes) },
        { key: "sessions", header: "Sessions", align: "right", cell: (x) => count(figures(x)?.sessions) },
        { key: "hit", header: "Direction accuracy", align: "right", cell: (x) => { const f = figures(x); return <Accuracy hit={f?.hit_rate} votes={f?.votes} />; } },
      ]} />
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  const t = useT();
  return <div className="min-w-0"><h3 className="mb-2 text-sm font-semibold text-ink-2">{t(title)}</h3>{children}</div>;
}

function SubjectDetails({ view, subject, f }: { view: ScorecardView; subject: ScorecardSubject; f: ScorecardFigures | undefined }) {
  const t = useT();
  if (!f) return <p className="text-sm">{t(missing(view) === "not_available" ? NOT_NOW : "Nothing is recorded for it yet.")}</p>;
  const s = f.skill, c = f.calls, side = s?.calls_on_the_stated_side, better = s?.better_than_the_base_by;
  const distance = (v: number | null | undefined) => (known(v) ? `${formatPercent(Math.min(1, Math.abs(v)), 0)}${v < 0 ? ` (${t("on the wrong side")})` : ""}` : DASH);
  const need = f.direction_60.hit_rate_to_pay_costs;
  return (
    <div className="space-y-4">
      <div className="grid gap-6 lg:grid-cols-2 min-[137.5rem]:grid-cols-4">
        {s && <Part title="Stated probability">
          <KeyValue items={[
            ["Evidence", <Verdict key="v" verdict={s.verdict} sessions={s.sessions} since={s.since} min={view.min_sessions} />],
            ["Way to a conclusion", distance(s.strength)],
            ["Valid answers", count(s.answers)],
            ["Without a probability", known(s.answers) && known(s.with_probability) ? count(s.answers - s.with_probability) : DASH],
            ["Different values stated", count(s.distinct_values)],
            ["Calls on the side it stated", side ? `${count(side[0])} / ${count(side[1])}` : DASH],
          ]} />
        </Part>}
        {s && <Part title="Brier score (lower is better)">
          <KeyValue items={[
            ["This agent", score(s.brier)],
            ["Always the usual share of rises", score(s.brier_of_the_base_probability)],
            ["Better than that by", known(better?.estimate) ? <>{formatSigned(better.estimate, 4)}<Sub>{known(better.ci_low) && known(better.ci_high) ? `${formatSigned(better.ci_low, 4)} … ${formatSigned(better.ci_high, 4)}` : t(NOT_ENOUGH)}</Sub></> : DASH],
            ["Always 50 %", score(s.brier_of_one_half)],
            ["Better than 50 % by", known(s.brier) && known(s.brier_of_one_half) ? formatSigned(s.brier_of_one_half - s.brier, 4) : DASH],
          ]} />
        </Part>}
        <Part title="BUY and SELL calls">
          <KeyValue items={[
            ["Evidence", <Verdict key="v" verdict={c.verdict} sessions={c.sessions} since={c.since} min={view.min_sessions} />],
            ["Way to a conclusion", distance(c.strength)],
            ["Calls measured", count(c.calls)],
            ["Average after costs", known(c.edge_net_atr) ? `${formatSigned(c.edge_net_atr, 3)} ATR` : DASH],
            ["Accuracy needed to pay the costs", share(need)],
          ]} />
        </Part>
        {s && <Part title="Calibration · 60 min">
          {s.calibration?.length ? (
            <DataTable dense rows={s.calibration} rowKey={(b) => String(b.from)} columns={[
              { key: "bin", header: "Stated", cell: (b: ScorecardBin) => `${formatPercent(b.from, 0)}–${formatPercent(b.to, 0)}` },
              { key: "stated", header: "On average", align: "right", cell: (b: ScorecardBin) => (known(b.stated) ? share(b.stated) : t(TOO_FEW)) },
              { key: "rose", header: "Price rose", align: "right", cell: (b: ScorecardBin) => share(b.rose) },
              { key: "n", header: "Answers", align: "right", cell: (b: ScorecardBin) => count(b.answers) },
            ]} />
          ) : <p className="text-sm">{t("No measured probability yet.")}</p>}
        </Part>}
      </div>
      {subject === "fusion" && <Part title="Versions"><Versions view={view} rows={versionsOf(view, "fusion").map((v) => ({ agent: "fusion" as const, v }))} /></Part>}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ charts
function ChartCard({ title, note, actions, children }: { title: string; note: string; actions?: ReactNode; children: ReactNode }) {
  const t = useT();
  return (
    <section aria-label={t(title)} className="min-w-0 rounded-lg border border-line p-3">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2"><div className="min-w-0"><h3 className="text-base font-semibold text-ink">{t(title)}</h3><p className="text-[13px] text-ink-3">{t(note)}</p></div>{actions}</div>
      {children}
    </section>
  );
}

const CELLS = 120;
function SessionStrip({ view }: { view: ScorecardView }) {
  const t = useT();
  if (missing(view) === "not_available" && !view.status) return <ChartCard title="Session coverage" note="One field per trading session, oldest first."><p className="py-2 text-base text-ink-3">{t(NOT_NOW)}</p></ChartCard>;
  const failed = new Set(view.run?.failed.map((f) => f.session).filter(isSession));
  const waiting = new Set([...(view.status?.sessions_waiting ?? []), ...failed]);
  const recorded = (view.report?.sessions_recorded ?? []).filter((day) => !waiting.has(day));
  // without a report the status still says how many were recorded, not which days
  const undated = view.report ? 0 : view.status?.sessions_recorded ?? 0;
  const days = [...Array.from({ length: undated }, () => ""), ...[...recorded, ...waiting].sort()];
  const state = (day: string) => (failed.has(day) ? "failed" : waiting.has(day) ? "waiting" : "recorded");
  const kinds = [["recorded", "Recorded", "bg-emerald-500"], ["waiting", "Waiting", "border border-dashed border-amber-400 bg-amber-500/12"], ["failed", "Failed", "bg-rose-500"]] as const;
  const shown = days.slice(-CELLS), empty = Math.max(0, view.min_sessions - days.length);
  const total = (kind: string) => days.filter((d) => state(d) === kind).length;
  return (
    <ChartCard title="Session coverage" note="One field per trading session, oldest first.">
      <div className="flex flex-wrap gap-1.5" role="img" aria-label={`${t("Session coverage")}: ${kinds.map(([k, word]) => `${t(word)} ${total(k)}`).join(", ")}`}>
        {shown.map((day, i) => <i key={day || i} title={`${day && `${day} · `}${t(kinds.find(([k]) => k === state(day))![1])}`} className={cx("h-3 w-6 rounded-sm sm:w-9 2xl:w-12", kinds.find(([k]) => k === state(day))![2])} />)}
        {Array.from({ length: empty }, (_, i) => <i key={i} className="h-3 w-6 rounded-sm bg-line sm:w-9 2xl:w-12" />)}
      </div>
      <div className="mt-3 flex flex-wrap gap-4 text-xs text-ink-3">
        {kinds.map(([k, word, cls]) => <span key={k} className="inline-flex items-center gap-2"><i className={cx("h-2 w-3 rounded-sm", cls)} aria-hidden />{t(word)} {total(k)}</span>)}
        {days.length > CELLS && <span>{t("the latest {n} are drawn", { n: CELLS })}</span>}
      </div>
      <p className="mt-2 text-xs text-ink-3">{t("At least {n} sessions before the evidence is judged; the effect must still be large enough to be seen.", { n: view.min_sessions })}</p>
    </ChartCard>
  );
}

function Calibration({ view }: { view: ScorecardView }) {
  const t = useT();
  const [agent, setAgent] = useState<ScorecardAgent>("deepseek");
  const bins = view.report?.subjects[agent]?.skill?.calibration ?? [];
  const drawn = bins.filter((b): b is DrawnBin => known(b.stated) && known(b.rose));
  const hidden = bins.reduce((n, b) => n + b.answers, 0) - drawn.reduce((n, b) => n + b.answers, 0);
  return (
    <ChartCard title="Calibration · 60 min" note="Stated probability against how often the price rose. Not the win rate of the PAPER trades."
      actions={<Pick label="Agent" value={agent} onChange={(x) => setAgent(x as ScorecardAgent)} options={AGENTS.map((a) => [a, NAMES[a]] as const)} />}>
      {drawn.length > 0 ? <CalibrationPlot bins={drawn} name={NAMES[agent]} color={agentColor(agent)} /> : <p className="py-2 text-base text-ink-3">{t(hidden > 0 ? "Too few answers in every range to draw a point." : missing(view) === "not_available" ? NOT_NOW : "No measured probability yet.")}</p>}
      {hidden > 0 && <p className="mt-1 text-xs text-ink-3">{t("{n} answers are in ranges with too few to show.", { n: hidden })}</p>}
      <p className="mt-2 text-xs text-ink-3">{t("The number above a point is how many answers it stands for: a point of few answers says little. No automatic weight change.")}</p>
    </ChartCard>
  );
}

type DrawnBin = ScorecardBin & { stated: number; rose: number };
function CalibrationPlot({ bins, name, color }: { bins: DrawnBin[]; name: string; color: string }) {
  const t = useT();
  const [box, measured] = useWidth<HTMLDivElement>();
  const width = Math.min(measured || 440, 560), height = 220, left = 44, bottom = 36, right = 40, top = 10;
  const x = (v: number) => left + v * (width - left - right), y = (v: number) => top + (1 - v) * (height - top - bottom);
  const most = Math.max(...bins.map((b) => b.answers));
  const marks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <div ref={box}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="block max-w-full" role="img"
        aria-label={`${name}: ${bins.map((b) => t("stated {p}, rose {r}, {n} answers", { p: share(b.stated), r: share(b.rose), n: b.answers })).join("; ")}`}>
        {marks.map((v) => <g key={v}>
          <line x1={left} x2={x(1)} y1={y(v)} y2={y(v)} className="stroke-grid" />
          <text x={left - 6} y={y(v) + 4} textAnchor="end" className="num fill-ink-3 text-[11px]">{formatPercent(v, 0)}</text>
          <text x={x(v)} y={height - bottom + 14} textAnchor="middle" className="num fill-ink-3 text-[11px]">{formatPercent(v, 0)}</text>
        </g>)}
        <line x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} className="stroke-ink-3" strokeDasharray="4 4" />
        <text x={x(0.5)} y={height - 4} textAnchor="middle" className="fill-ink-3 text-[11px]">{t("stated probability of a rise")}</text>
        {bins.map((b) => <g key={b.from}>
          <title>{t("stated {p}, rose {r}, {n} answers", { p: share(b.stated), r: share(b.rose), n: b.answers })}</title>
          <circle cx={x(b.stated)} cy={y(b.rose)} r={3 + 5 * Math.sqrt(b.answers / most)} fill={color} />
          <text x={x(b.stated)} y={y(b.rose) - 14} textAnchor="middle" className="num fill-ink-2 text-[11px]">{count(b.answers)}</text>
        </g>)}
      </svg>
      <div className="mt-1 flex flex-wrap gap-4 text-xs text-ink-3">
        <span className="inline-flex items-center gap-2"><i className="size-2 rounded-full" style={{ background: color }} aria-hidden />{name}: {t("how often the price rose")}</span>
        <span className="inline-flex items-center gap-2"><i className="w-4 border-t border-dashed border-ink-3" aria-hidden />{t("perfectly calibrated")}</span>
      </div>
    </div>
  );
}
