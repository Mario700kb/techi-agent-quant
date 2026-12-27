/** Controls, section B: the recorded measurement of the agents (OD-07). Synthetic figures only. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ScorecardFigures, ScorecardSkill, ScorecardVersion, ScorecardView } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const KEY = "ai-diagnostics/scorecard";
const NAME = "Decision Intelligence · OD-07";
const version = (model: string, over: Partial<ScorecardVersion> = {}): ScorecardVersion => ({
  version: `${model}-id`, first: "2026-12-28T00:15:00+00:00", last: "2027-01-05T10:00:00+00:00", answers: 40, came_back: 0, changed: [], model, prompt: "p1aaaaaa", context: "entry-rules/2", context_fields: "f1", ...over,
});
const days = (n: number) => Array.from({ length: n }, (_, i) => new Date(Date.UTC(2026, 11, 28 + i)).toISOString().slice(0, 10));
/** What the server sends below its smallest group: a verdict and counts, no other key. */
const little = (sessions: number): ScorecardFigures => ({
  calls: { verdict: "too_few_sessions", sessions, calls: 4 }, direction_60: { votes: 4, sessions },
  skill: { verdict: "too_few_sessions", sessions, answers: 9, with_probability: 7, measured: 6 }, versions: [],
});
const SKILL: ScorecardSkill = {
  verdict: "not_known_yet", since: null, sessions: 24, strength: 0.42, answers: 210, with_probability: 200, measured: 190, calls_on_the_stated_side: [88, 90], distinct_values: 31, rose: 0.52,
  brier: 0.2431, brier_of_the_base_probability: 0.2496, brier_of_one_half: 0.25, brier_skill: 0.026, better_than_the_base_by: { available: true, estimate: 0.0065, ci_low: -0.002, ci_high: 0.015, sessions: 24 }, calibration_gap: 0.03,
  calibration: [{ from: 0, to: 0.35, answers: 4 }, { from: 0.35, to: 0.45, answers: 60, stated: 0.41, rose: 0.44 }, { from: 0.55, to: 0.65, answers: 126, stated: 0.6, rose: 0.57 }],
};
const enough = (skill: Partial<ScorecardSkill> = {}, calls: Partial<ScorecardFigures["calls"]> = {}): ScorecardFigures => ({
  calls: { verdict: "not_known_yet", since: null, sessions: 24, strength: -0.3, calls: 90, edge_net_atr: -0.021, ...calls },
  direction_60: { votes: 90, sessions: 24, hit_rate: { available: true, estimate: 0.522, ci_low: 0.431, ci_high: 0.613, sessions: 24 }, hit_rate_to_pay_costs: 0.541 },
  skill: { ...SKILL, ...skill }, versions: [],
});
const empty = scenarios.empty[KEY] as ScorecardView;
type Report = NonNullable<ScorecardView["report"]>;
type Status = NonNullable<ScorecardView["status"]>;
function view(sessions: number, subjects: Report["subjects"], over: { view?: Partial<ScorecardView>; status?: Partial<Status>; report?: Partial<Report> } = {}): ScorecardView {
  const versions = { gpt: [version("gpt-a", { last: "2026-12-30T10:00:00+00:00" }), version("gpt-b", { prompt: "p2bbbbbb" })], claude: [version("claude-a")] };
  return {
    ...empty, available: true, reason: null, overdue: false, written_at: "2027-01-05T10:15:00+00:00", min_sessions: 20, authorization: "OD-07",
    run: { at: "2027-01-05T10:15:00+00:00", recorded: ["2027-01-04"], failed: [] },
    status: {
      registered: true, from: "2026-12-27T22:00:00+00:00", protocol_sha256: "ab".repeat(32), protocol_unchanged: true, sessions_recorded: sessions, last_session: days(sessions).at(-1) ?? null,
      sessions_waiting: [], waiting_beyond_the_quote_history: [], retention_is_enough: true, last_decision_at: "2027-01-05T10:00:00+00:00",
      last_7_days: { decisions: 50, unreadable_runs: {}, runs_left_out: {}, probability: { gpt: { answers: 50, given: 48, distinct: 12 }, claude: { answers: 50, given: 47, distinct: 9 } }, versions },
      ...over.status,
    },
    report: {
      decisions: 210, sessions, sessions_recorded: days(sessions), scheduled_runs: 210, runs_without_result: 0, warming_up: 0, without_outcome: { "60": 2 }, sessions_with_pruned_quotes: [], runs_left_out: {}, unreadable_runs: {},
      subjects, views: { day: [], week: [], month: [] }, versions_seen: versions, ...over.report,
    },
    ...over.view,
  };
}
async function open(data: unknown) {
  const mock = mockApi(scenarios.loaded, { [KEY]: data });
  renderApp("/diagnostics");
  const section = await screen.findByRole("region", { name: NAME });
  return { ...mock, section };
}
const row = async (section: HTMLElement, agent: string) => (await within(section).findAllByText(agent)).map((x) => x.closest("tr")).find(Boolean)!;
const tile = (section: HTMLElement, label: string) => within(section).getByText(label).parentElement!;

it("says that nothing is written yet: dashes, no zero and no verdict of an agent", async () => {
  const { section } = await open(empty);
  expect(await within(section).findByText("The first record appears after the scheduled run.")).toBeInTheDocument();
  for (const label of ["Registered sessions", "Pending sessions", "Valid probabilities", "Last registration"]) expect(tile(section, label)).toHaveTextContent("—");
  expect(within(section).getByText("No scheduled run yet")).toBeInTheDocument();
  expect(section).not.toHaveTextContent("not available now");
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("Insufficient evidence");
  expect(gpt).toHaveTextContent("nothing recorded yet");
  expect(gpt.textContent).not.toMatch(/\d/);
  expect(within(section).queryByText("Failures and gaps")).toBeNull();
});

it("names an unreadable file and a failed read, each as what it is", async () => {
  const { section } = await open({ ...empty, reason: "unreadable" });
  expect(await within(section).findByText("The figures could not be read")).toBeInTheDocument();
  expect(within(section).queryByText("No figures yet")).toBeNull();
  for (const label of ["Registered sessions", "Pending sessions", "Valid probabilities", "Last registration"]) expect(tile(section, label)).toHaveTextContent("—not available now");
  // the records exist and are not affected: nothing here may read as "there is none"
  for (const text of [/Recorded 0/, /Waiting 0/, /No session count yet/, /No answer in the last 7 days/, /No scheduled run yet/, /nothing recorded yet/, /Insufficient evidence/, /No measured probability yet/]) expect(section).not.toHaveTextContent(text);
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("not available now");
  fireEvent.click(within(gpt).getAllByRole("button")[0]!);
  expect(section).not.toHaveTextContent("Nothing is recorded for it yet");
});

const closed = (status: Partial<Status>) => view(26, {}, {
  view: { report: null, run: { at: "2027-02-05T10:15:00+00:00", recorded: [], failed: [{ session: "all", error: "ScorecardClosed" }] } }, status });

it("says that a closed measurement is closed, keeps its count and draws no session named all", async () => {
  const { section } = await open(closed({ protocol_unchanged: false }));
  expect(await within(section).findByText(/The measurement is closed: .* No further session is recorded until there is a new decision/)).toBeInTheDocument();
  expect(tile(section, "Registered sessions")).toHaveTextContent("26No further session is recorded");
  expect(within(section).getByRole("img", { name: "Session coverage: Recorded 26, Waiting 0, Failed 0" })).toBeInTheDocument();
  expect(section).not.toHaveTextContent(/Session all|tried again|nothing recorded yet|Insufficient evidence|No measured probability yet/);
  for (const agent of ["DeepSeek", "Gemini", "Claude", "GPT", "NVIDIA", "Fused decision"]) expect(await row(section, agent)).toHaveTextContent(/—not available now$/);
  expect(within(section).getByText("Protocol of this release (not the registered one)")).toBeInTheDocument();
  expect(within(section).queryByText("Registered protocol")).toBeNull();
});

it("says in its own words that a measurement is not registered", async () => {
  const { section } = await open(closed({ registered: false, protocol_unchanged: false, sessions_recorded: 0, last_session: null, from: null }));
  expect(await within(section).findByText("The measurement is not registered. No session is recorded until it is registered.")).toBeInTheDocument();
  expect(section).not.toHaveTextContent(/measurement is closed|Session all|nothing recorded yet|Failed 1/);
  expect(await row(section, "GPT")).toHaveTextContent("not available now");
});

it("never takes a failure of the whole run for a session", async () => {
  const { section } = await open(view(5, { gpt: little(5) }, { view: { run: { at: "2027-01-05T06:15:00+00:00", recorded: [], failed: [{ session: "all", error: "OperationalError" }] } } }));
  expect(await within(section).findByText(/The last scheduled run recorded nothing/)).toHaveTextContent("OperationalError");
  expect(within(section).getByRole("img", { name: "Session coverage: Recorded 5, Waiting 0, Failed 0" })).toBeInTheDocument();
  expect(section).not.toHaveTextContent("Session all");
});

it("shows the last recorded session as the last registration, and the hourly run as a run", async () => {
  const { section } = await open(view(3, { gpt: little(3) }, { status: { last_session: "2026-12-30" } }));
  await row(section, "GPT");
  expect(tile(section, "Last registration")).toHaveTextContent(/^Last registration2026-12-30Last scheduled run .+OK$/);
  expect(within(section).getByText("Registered protocol")).toBeInTheDocument();
});

it("names the newest version by its last use, also when an earlier one came back", async () => {
  const A = (last: string) => version("gpt-a", { first: "2026-12-28T10:00:00+00:00", last });
  const B = version("gpt-b", { first: "2026-12-30T10:00:00+00:00", last: "2026-12-31T10:00:00+00:00" });
  const v = view(4, { gpt: little(4) }, { report: { versions_seen: { gpt: [A("2026-12-29T10:00:00+00:00"), B] } } });
  v.status!.last_7_days.versions = { gpt: [B, { ...A("2027-01-04T10:00:00+00:00"), first: "2027-01-04T09:00:00+00:00" }] };
  const { section } = await open(v);
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("gpt-a");
  expect(gpt).toHaveTextContent("Earlier versions: 1");
  expect(gpt).not.toHaveTextContent("gpt-b");
});

it("shows an error instead of empty figures when the read fails", async () => {
  const { [KEY]: _gone, ...rest } = scenarios.loaded;
  mockApi(rest);
  renderApp("/diagnostics");
  const section = await screen.findByRole("region", { name: NAME });
  expect(await within(section).findByRole("alert")).toBeInTheDocument();
  expect(within(section).queryByText("Registered sessions")).toBeNull();
});

it("counts registered measurements without a session as 0 of 20", async () => {
  const { section } = await open(view(0, {}, { status: { sessions_waiting: ["2026-12-28"] } }));
  await within(section).findByText("Registered sessions");
  expect(tile(section, "Registered sessions")).toHaveTextContent(/Registered sessions0of the 20 needed/);
  expect(tile(section, "Pending sessions")).toHaveTextContent("1");
  expect(tile(section, "Valid probabilities")).toHaveTextContent("95 / 100");
  expect(tile(section, "Valid probabilities")).toHaveTextContent("5 missing");
  expect(within(section).getByRole("img", { name: "Session coverage: Recorded 0, Waiting 1, Failed 0" })).toBeInTheDocument();
});

it("shows counts without any figure while there is too little, never 0 or 50 %", async () => {
  const { section } = await open(view(3, { gpt: little(3), fusion: { ...little(3), skill: null } }));
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("7 / 9");
  expect(gpt).toHaveTextContent("too few to show · 4 BUY or SELL signals");
  expect(gpt).toHaveTextContent("Insufficient evidence3 of 20 sessions");
  expect(gpt.textContent).not.toMatch(/%|0\.\d/);
  expect(await row(section, "Fused decision")).toHaveTextContent("Insufficient evidence");
  expect(within(section).getAllByText(/are a minimum, not a guarantee/).length).toBe(1);
});

it("gives an estimate without a range as descriptive only", async () => {
  const f = enough({ verdict: "too_few_sessions", sessions: 12, better_than_the_base_by: { available: true, estimate: 0.0065, sessions: 12 } });
  f.direction_60.hit_rate = { available: true, estimate: 0.522, sessions: 12 };
  const { section } = await open(view(12, { gpt: f }));
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("52.2%Insufficient evidence · 90 BUY or SELL signals");
  expect(gpt.textContent).not.toContain("…");
  expect(gpt).toHaveTextContent("12 of 20 sessions");
});

it("keeps 20 sessions without a conclusion apart from too few sessions, and opens the details", async () => {
  const { section } = await open(view(24, { gpt: enough() }));
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("Insufficient evidence24 sessions, no conclusion yet");
  expect(gpt).toHaveTextContent("0.2431");
  expect(gpt).toHaveTextContent("0.2496");
  expect(gpt).toHaveTextContent("43.1% … 61.3%");
  fireEvent.click(within(gpt).getAllByRole("button")[0]!);
  expect(await within(section).findByText("Better than 50 % by")).toBeInTheDocument();
  expect(within(section).getByText("88 / 90")).toBeInTheDocument();
  expect(within(section).getByText("54.1%")).toBeInTheDocument();
  expect(within(section).getByText("30% (on the wrong side)")).toBeInTheDocument();
  expect(within(section).getByText("too few to show")).toBeInTheDocument(); // the range with 4 answers
});

it.each([
  ["knows_direction", "Knows direction"], ["wrong_direction", "Wrong direction"], ["something_new", "something_new"],
])("shows the verdict %s as %s", async (verdict, word) => {
  const { section } = await open(view(140, { gpt: enough({ verdict, since: "2027-04-01", sessions: 140 }) }));
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent(`${word}since session 2027-04-01`);
  expect(gpt).not.toHaveTextContent("Insufficient evidence");
});

it("judges the fused decision by its calls and gives it no probability", async () => {
  const { section } = await open(view(140, { fusion: { ...enough({}, { verdict: "does_not_pay", since: "2027-04-01", sessions: 140 }), skill: null } }));
  const fused = await row(section, "Fused decision");
  expect(fused).toHaveTextContent("Calls do not pay their costs");
  expect(within(fused).getAllByTitle("The fused decision states no probability")).toHaveLength(4);
});

it("names every failure and gap, and says nothing where there is none", async () => {
  const { section } = await open(view(5, { gpt: little(5) }, {
    view: { overdue: true, run: { at: "2027-01-05T06:15:00+00:00", recorded: [], failed: [{ session: "2027-01-04", error: "OperationalError" }] } },
    status: { waiting_beyond_the_quote_history: ["2026-12-01"], sessions_waiting: ["2026-12-01", "2027-01-04"] },
    report: { runs_without_result: 2, sessions_with_pruned_quotes: ["2026-12-29"], unreadable_runs: { no_pip_size: 3, no_usable_bars: 0 } },
  }));
  expect(await within(section).findByText("Failures and gaps")).toBeInTheDocument();
  const list = within(section).getByRole("list");
  for (const text of [/timer has not run since/, /2027-01-04 could not be recorded/, /OperationalError/, /results are lost: 2026-12-01/, /deleted: 2026-12-29/, /without any result: 2/, /pip size not recorded 3/]) expect(list).toHaveTextContent(text);
  expect(list).not.toHaveTextContent("no usable bars");
  expect(tile(section, "Last registration")).toHaveTextContent("Overdue");
  expect(within(section).getByRole("img", { name: "Session coverage: Recorded 5, Waiting 1, Failed 1" })).toBeInTheDocument();
});

it("shows a period without a Brier score or a verdict of its own", async () => {
  const week = (from: string, hit: number | undefined, calls: number) => ({ from, subjects: { gpt: { calls, sessions: 5, ...(hit === undefined ? {} : { hit_rate: hit }) } } });
  const { section } = await open(view(24, { gpt: enough() }, { report: { views: { day: [], month: [], week: [week("2026-12-28", 0.61, 31), week("2027-01-04", undefined, 6)] } } }));
  await row(section, "GPT");
  fireEvent.change(within(section).getByLabelText("Evaluation period"), { target: { value: "week" } });
  let gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("too few to show · 6 signals in 5 sessions"); // the latest week first
  expect(gpt).not.toHaveTextContent("0.2431");
  expect(within(section).getByText(/judged over all sessions together/)).toBeInTheDocument();
  fireEvent.change(within(section).getByLabelText("Period start"), { target: { value: "2026-12-28" } });
  gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("61.0%31 signals in 5 sessions");
  expect(await row(section, "Claude")).toHaveTextContent("nothing recorded yet");
});

it("names only the versions that were in use in the chosen period", async () => {
  const week = (from: string) => ({ from, subjects: { gpt: { calls: 6, sessions: 5 } } });
  const v = view(10, { gpt: little(10) }, { report: {
    views: { day: [], month: [], week: [week("2026-12-28"), week("2027-01-04")] },
    versions_seen: { gpt: [version("gpt-a", { first: "2026-12-28T10:00:00+00:00", last: "2027-01-01T10:00:00+00:00" }), version("gpt-b", { first: "2027-01-03T23:30:00+00:00", last: "2027-01-06T10:00:00+00:00" })] } } });
  v.status!.last_7_days.versions = {};
  const { section } = await open(v);
  await row(section, "GPT");
  fireEvent.change(within(section).getByLabelText("Evaluation period"), { target: { value: "week" } });
  expect(await row(section, "GPT")).toHaveTextContent("gpt-b"); // Sunday evening in New York is Monday's session
  fireEvent.change(within(section).getByLabelText("Period start"), { target: { value: "2026-12-28" } });
  const gpt = await row(section, "GPT");
  expect(gpt).toHaveTextContent("gpt-a");
  expect(gpt).not.toHaveTextContent(/gpt-b|Earlier versions/);
  expect(within(await row(section, "NVIDIA")).getAllByTitle("Not given for a period")).toHaveLength(5);
});

it("says that no version matches the filters, not that nothing is recorded", async () => {
  const { section } = await open(view(24, { gpt: enough() }));
  await row(section, "GPT");
  fireEvent.change(within(section).getByLabelText("Model"), { target: { value: "claude-a" } });
  fireEvent.change(within(section).getByLabelText("Prompt version"), { target: { value: "p2bbbbbb" } });
  expect(await within(section).findByText("No version matches these filters")).toBeInTheDocument();
  expect(within(section).queryByText("Nothing recorded yet")).toBeNull();
});

it("describes a chosen version and never judges it", async () => {
  const f = enough();
  f.versions = [{ version: "gpt-a-id", first: "2026-12-28T00:15:00+00:00", last: "2026-12-30T10:00:00+00:00", answers: 40, votes: 8, sessions: 3 },
    { version: "gpt-b-id", first: "2026-12-31T00:15:00+00:00", last: "2027-01-05T10:00:00+00:00", answers: 150, votes: 110, sessions: 21, hit_rate: { available: true, estimate: 0.53, ci_low: 0.45, ci_high: 0.61, sessions: 21 } }];
  const { section } = await open(view(24, { gpt: f }));
  await row(section, "GPT");
  fireEvent.change(within(section).getByLabelText("Model"), { target: { value: "gpt-a" } });
  await waitFor(() => expect(within(section).queryByText("Cumulative evidence")).toBeNull());
  expect(await row(section, "GPT")).toHaveTextContent("too few to show · 8 BUY or SELL signals");
  expect(within(section).queryByText("Insufficient evidence")).toBeNull();
  expect(within(section).getByText(/never gets a verdict of its own/)).toBeInTheDocument();
  fireEvent.change(within(section).getByLabelText("Model"), { target: { value: "" } });
  fireEvent.change(within(section).getByLabelText("Prompt version"), { target: { value: "p2bbbbbb" } });
  expect(await row(section, "GPT")).toHaveTextContent("45.0% … 61.0%");
});

it("draws only the ranges that have a figure and counts the others", async () => {
  const { section } = await open(view(24, { gpt: enough() }));
  await row(section, "GPT");
  const chart = within(section).getByRole("region", { name: "Calibration · 60 min" });
  expect(within(chart).getByText("No measured probability yet.")).toBeInTheDocument(); // DeepSeek has none
  fireEvent.change(within(chart).getByLabelText("Agent"), { target: { value: "gpt" } });
  const plot = within(chart).getByRole("img");
  expect(plot.querySelectorAll("circle")).toHaveLength(2);
  expect(plot).toHaveAccessibleName("GPT: stated 41.0%, rose 44.0%, 60 answers; stated 60.0%, rose 57.0%, 126 answers");
  expect(within(chart).getByText("4 answers are in ranges with too few to show.")).toBeInTheDocument();
});

it("offers nothing to press that could change the measurement", async () => {
  const { section, calls } = await open(view(24, { gpt: enough() }));
  await row(section, "GPT");
  expect(within(section).getByText("Read only")).toBeInTheDocument();
  expect(calls.filter((c) => c.method !== "GET" && c.url.includes("scorecard"))).toEqual([]);
});
