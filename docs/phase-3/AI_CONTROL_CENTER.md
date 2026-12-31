# AI Control Center: audit and integration plan

Operator directive of 2026-12-28 (AQ #39, AQ #38). It extends the installed assistant ([AI_ASSISTANT.md](AI_ASSISTANT.md)). Status: **development
approved with conditions the same day ([OD-60](DECISIONS.md#od-60)); installed on 2026-12-28 (UTC) with v03.41.0-rc1 ([record](../evidence/deploy/V03410_RC1_DEPLOYMENT.json)).** Sections 1 and 2 describe v03.40.0-rc1, the release before it. Audit base: `ab979ba3`, five independent read-only audits, code read, no figure measured on the server.

## 1. Result of the audit

The engines and services exist. What is missing is access, one safe handover and a few task kinds. No second engine, registry, vector database or learning module is needed.

| Function | Exists | Reachable by the AI today | Missing | Smallest change |
|---|---|---|---|---|
| Service health, release | `/health`, `/runtime` | `get_system_status` | component detail, start time | S |
| Errors and events | table `system_events` | no | a read without raw messages | S |
| Host checks, backup, database pool | routes exist | no | a read | S |
| Both MT5 terminals, live ticks | `terminals.view`, `tick_feed.view` | no | state, delay, gaps; no login, server or price | S |
| Scheduler | `routes/scheduler.py` | partly | quota, next start, block reason | S |
| Scalping, last positions | `scalping/view.py` | `get_scalping_status` | experiment and protocol on every row; evidence classes apart | S |
| Scalping, a whole session or period | no | no | one grouped read, then pages of trades and refusals | M |
| Protocol comparison P1 to P6 | grouped by experiment | arrives without a label | the label; never one total | S |
| Intraday results | `fusion2/overview.py` | computed, then dropped | expectancy, exits, costs | S |
| AI diagnostics | `services/ai_diagnostics.py` | no | a read without results per agent; heavy | S to M |
| OD-07 scorecard | `services/scorecard_view.py` | no | a written decision: shown on one page only today | closed |
| Past studies and decisions | `docs/`, `LAB_LOOKS.jsonl` | no: not in the image | a reviewed register in the package | M |
| P1 to P6 rules | `scalping/protocol.py` | only a protocol name | a read of the rules | S |
| Strategy draft | `create_strategy_draft` | research chat only | handover from the one chat | M to L |
| Same rules, tested mechanism, diversity | `rule_fingerprint`, `diversity_problems` | weaker check | the generator's own checks | S |
| Signal count, cost against move | `factory/screening.py` | no | entry point for a draft, as a queued job | M |
| Registration and test without AI cost | `registry`, `campaigns` | research chat only | from the one chat, one approval for both | M |
| Progress and result | `campaigns.summary` | general chat only | budget, stop reason, link to the task | S |
| Pause, resume, recovery, robustness | `campaigns` | cancel only | task kinds | M |
| Lessons | computed from accepted evidence | `get_learning_insights` | current classifier; a heavy-read slot | S |
| Hypothesis with a prediction | `services/research_hypotheses.py` | no | fields, a source value, recorded before evidence | M |
| Approval engine | `assistant/tasks.py` | yes | release bound to the hash; full card | S |
| Task states | five stored, one derived | shown as seven words | the ten states, derived on read | M |
| Permission profiles, permissions by module | four switches | settings page | three presets, read access by module | M |
| Champion and challenger, Scalping | shadow of protocol 4 only, silent while protocol 6 runs | no | a challenger beside a running protocol: work of its own | L |

## 2. Defects found in the installed release

1. **EA emergency stop covered.** `/control` does not mark its stop for the open drawer. Below 1720 px or in full screen it cannot be reached until the drawer is closed. It
   concerns the EA's virtual portfolios. The stops of Intraday, Scalping and Risk are marked and tested.
2. **Scalping figures without a label.** The tool drops the experiment of each result row, and its figure for today adds evidence classes together.
3. **"Stop the task"** cancels a campaign with one click; a cancelled campaign cannot be resumed.
4. **"Done"** is green for a campaign that found nothing, and a paused campaign reads "Running".
5. **Approval cards** do not show the whole specification; a proposal's title is the assistant's wording without a mark.
6. **Heavy reads** of the assistant run beside the engines without the heavy-read slots. A real effect was not observed or measured.

The audit found no path from chat text to an execution.

## 3. One chat without opening the hold-out

Whoever writes a strategy must not have seen results of the protected period or a verdict. The global chat has seen both, so it never writes the rules.

1. The chat proposes a **research brief**: instrument, timeframe, style and one mechanism from a closed list. No free text. The template follows a fixed rule that reads no result.
2. The operator confirms the brief in the same chat.
3. The server starts a **separate research session**: its own transcript, development evidence only, nothing of the chat, no resume.
4. The draft comes back as a card. The chat may then prepare "register and test"; the operator approves with password and code.
5. Progress, result and lesson return to the same chat. Nothing goes the other way.

Proof: marker texts planted in the chat, its tool answers and its title must never appear in what the research session receives, also after a restart.

**What remains:** the choice of a mechanism can still be influenced by results seen before. The brief records that it came from an informed chat. Every test is counted.

## 4. Order of work

| Step | Content | Result |
|---|---|---|
| 1 | The six defects of section 2; heavy-read slot, time limit and row limit for every tool | true figures, safe stops |
| 2 | Knowledge register (about 45 records) with its test; Scalping by session and period; diagnostics; Intraday results; past rules | questions about any part are answered with sources |
| 3 | Research brief, isolated session, full checks before a test, "register and test", progress in the chat, ten task states | the research cycle from one chat |
| 4 | Settings: profiles, permissions by module, limits, action history | one place of control |
| 5 | Review after a session: evidence collected without AI, the operator starts the reading; hypotheses recorded before their test | the loop from observation to lesson |

Each step has focused tests; one independent review, full CI and Security run on the finished package. The installation needs its own approval.

## 5. Knowledge register

One reviewed file in the package (`research/knowledge_register.json`, read by `research/knowledge.py`): 74 records on 2026-12-28, none with the status GO. A record has: id, class, status, date, version, period, sample, limits, what it does not say, source with an exact quote, visibility.

- Status is one closed value: GO, NO_GO, REJECTED, FAIL, INCONCLUSIVE, UNTESTED, NOT_MEASURED, INVALID, DIAGNOSIS, MEASURING, MIXED, NOT_APPLICABLE.
- UNTESTED and NOT_MEASURED carry no figure. COMEX records carry the status only, without a digit.
- A test compares every quote and every line of `LAB_LOOKS.jsonl` with the documents; a changed source needs a new review.
- The global chat reads it; a research session never does.

**Protocol 6, as it must be told:** the replay with stops and targets is a diagnosis without a verdict, and its second window ended on 2021-04-06 because the replay account was used
up. REJECTED belongs to the three entry conditions P01 to P03, measured on their own. PAPER results are a third kind of evidence. The three are never added up.

## 6. Permissions

| Module | Observer | Research & Development | System Operator |
|---|---|---|---|
| System and diagnostics; trading analysis (PAPER); research record | allowed | allowed | allowed |
| Strategy drafts | off | allowed | allowed |
| Registration and tests | off | approval | approval |
| Recommendations and written change proposals (they change nothing) | allowed | allowed | allowed |
| PAPER candidates | off | off | approval |
| Orders, engines, risk, limits, permissions, shell, SQL, files, secrets | no tool exists | no tool exists | no tool exists |

A profile only fills in these values. The server reads the permission at every call. New limits: 5 drafts a day and 5 counted tests a week
to begin with, 0 to 50, changed by the operator in the settings with password and code. They count what was done, from the audit chain and the decided tests: deleting a draft or
archiving a task gives nothing back. They never replace the counting of trials, a gate, a budget or the capacity check.

## 7. Defaults that hold unless the operator decides otherwise

- **No paid API use from the chat.** AI campaigns of the Strategy Factory use the paid API account, not the Claude subscription. They stay on their own page.
- **No scheduled AI run.** The provider's pages do not clearly say whether a nightly job on a personal subscription is allowed.
- **OD-07 figures stay out of the chat.**
- **Adaptive models and a challenger for Scalping** are not part of this package. Edge discovery cycle 1 found no candidate; a challenger needs one first.
- **Code changes from the chat** stay written proposals.

## 8. Recommendations

Operator addendum of 2026-12-28. A recommendation is a task of its own kind in the existing task table; there is no second task list, approval or learning module.

- **Four categories:** system, trading analysis, strategy, research. Fields: title, priority, problem, evidence, sources, cause (confirmed or suspected), improvement, expected effect,
  uncertainty, technical risk, effort, cost, test method, proposed action of the operator.
- **Sources are checked by the server:** a tool must have answered in this chat; a study, campaign, version or task must exist. Without a source only "insufficient evidence" is
  accepted, and then no confirmed cause and no high priority.
- **No repetition:** the same recommendation is refused. An idea whose study was closed needs a stated structural difference.
- **The operator decides:** accept, reject, archive, discuss in the chat, prepare research. Accepting starts nothing.
- **Outcome:** worked, did not work, undetermined, not tested. A linked campaign without a candidate gives "did not work", a cancelled one "not tested", every other end "undetermined".
  "Worked" is written only by the operator. `list_recommendations` returns the earlier ones with their outcomes, so that the next proposal builds on them; lessons of a test come
  from Learning v2 as before.
- **When:** in an answer or in the review of a session, both started by the operator. Nothing runs by itself. "No supported recommendation" is a complete answer.

## 9. Design

Figma, V3.1 pages, frames "AI Control Center": QHD C1 to C6, FHD C2, C5 and C6, mobile C1, C2, C4, C5 and C6. C6 is the recommendations section and the review of a session. Sample data. The earlier frames are unchanged.

## 10. From a recommendation to a measured result

Operator directive of 2026-12-29 ([OD-61](DECISIONS.md#od-61)); installed the same day with v03.42.0-rc1 ([record](../evidence/deploy/V03420_RC1_DEPLOYMENT.json)). `assistant/improvement_register.json` holds one reviewed record for each examined recommendation: the verdict on every
claim, what was changed and what was not, issue, commits, tests, release and the question the measurement answers. It is a file of the code: a change is a reviewed commit, never an
action of the assistant.

- **Stages:** reviewed, waiting for the operator, implemented, measuring, measured. "Implemented" means the release runs. None of them means that it worked: that word stays with the operator.
- **The measurement** is computed on read, from the first start of that release on: refusals with their reason, technical refusals by limit, pairs of the present request, partial analyses by
  kind of failure. Below the stated number of cases it says so.
- **The assistant reads it:** `list_recommendations` returns the record and the measurement of earlier recommendations, so that it can say which of its claims were wrong.

Audit of the first five, 2026-12-29:

| Recommendation | Verdict | What was found | What changed |
|---|---|---|---|
| Two reads give different reasons for 35 refused decisions | in part | same decisions; 21 had their reason as text, 5 of 2026-11-18 have none; every refusal since 2026-12-17 has a code | one rule for the reason (`paper_outcome.refusal_code`) |
| Restore never tested | confirmed | only synthetic sets until then | the proof also starts the platform; one real set restored by the operator on 2026-12-29: PASS, 129 s |
| Scalping signals lost for technical reasons | in part | 58 cases; hardly any during an analysis, no pool timeout, no lost tick; a strong link with slow writes of the server's virtual disk; an unsettled stream is a protection | every such refusal names its limit and where the time went |
| Experiments far from 50 pairs | in part | four new counts, each after a real change of the request; about 2.6 entries a trading day are the limit | the present request is shown apart from the epochs |
| A quarter of the analyses are partial | confirmed | 170, each with a failed call; NVIDIA 87, Gemini 36, DeepSeek 28, GPT 25, Claude 10 | failed calls by provider and kind |

Nothing recorded was filled in afterwards. No limit, quorum, model or weight changed.

## 11. The limit of tool calls

OD-63, AQ #39, 2026-12-30. Installed 2026-12-30 with v03.44.0-rc1 ([record](../evidence/deploy/V03440_RC1_DEPLOYMENT.json)).

**Found:** 40 calls for one answer, fixed in code. Two of the ten stored answers used all 40, and 35 calls of each were searches and single studies. The refusal reached the model as one word, was written nowhere, and also stopped
`propose_recommendation`: neither answer stored one.

| Part | Now |
|---|---|
| Reading in groups | `read_study` takes up to 12 ids. `search_studies` with `detail: "summary"` gives verdict, sample, figures and limits of many studies in one answer; the whole register fits into about three |
| Filters | family, class, verdict, timeframe and instrument, one value or several |
| Nothing is cut off in silence | `next_offset`, `not_read` and `unknown` name what is missing |
| Kept calls | 6 of the 40 can only store recommendations and reviews (`service.STORES`). Reading never uses them up, a list of recommendations included |
| The model knows | from ten calls on every answer says how many are left for reading; at zero it names the calls kept for storing |
| Continuation | an answer that used its reading calls up, or its time, keeps the ids of the studies it read and did not read, and the first request. The chat offers "Continue the analysis"; only the operator starts it. The offer stays when a continuation fails, is stopped or the api restarts. What an answer read before it ran out of time is lost with its session and is listed as still to read. A continuation gets the task and the campaign the first message was about, and the ids of what this analysis already stored. A continuation that ends without reading every study that was left keeps naming them |
| Settings | "Tool calls in one answer" (20 to 80) and "Calls kept for recommendations" (0 to 10) |

**Unchanged:** five minutes an answer, 30 messages an hour, 48 000 bytes a tool answer, 40 calls of the separate session that writes drafts, permissions, quotas, the licence rule (a COMEX record still gives its status only) and what that separate session may see. There is no new tool and
no second register. 80 is a ceiling in code.

**After a way back to an older release** (v03.43.0-rc1 or earlier): at their usual values (40 and 6) the two new fields stay out of the saved document, and the older release reads it as before. With another value it refuses the whole
document: the chat is off, every permission is closed, and model, language, quotas and the time chats are kept are the defaults (90 days) until the operator saves the settings there again, each permission included. Nothing opens. **Chats:** if a
longer time was saved (365 days), that release deletes the chats older than 90 days when it starts. The assistant exists since 2026-12-28, so no chat can be that old before the end of March 2027. Tasks, recommendations and audit entries stay.
Before a planned way back: set both limits to 40 and 6 and save.

## 12. Check with the real Claude (v03.44.0)

The operator does this in the dashboard, in one new chat, with the subscription that is signed in. It starts no trial, no paid API call and no change of a strategy. Synthetic tests cover the same functions; this shows that the real model uses them.

| Step | Do | Right when |
|---|---|---|
| 1. Limit | Settings, AI Assistant: "Tool calls in one answer" 20, "Calls kept for recommendations" 6; save | The page shows 20 and 6 |
| 2. Grouped reading | Ask: "Compare every recorded study about Scalping: verdict, sample and main limit. Then store a recommendation if the evidence supports one." | The list of tools shows a search with summaries or one reading of several studies, not one call for each study |
| 3. End of the reading calls | Same answer | If the reading calls run out, the answer says so and names what it did not read. A recommendation, if the evidence supports one, is stored all the same |
| 4. Continuation | If the button "Continue the analysis" appears, press it | The next answer goes on with the studies not read and does not start again |
| 5. Way back | Set 40 and 6 again; save | The page shows 40 and 6 |

"No improvement is supported by the evidence" is a good answer in step 3. If the button does not appear in step 4, the answer needed fewer calls than the limit: repeat step 2 with "read each study in full". **State:** partly seen. On 2026-12-30 at 11:51 UTC, nine minutes after the installation, the real Claude answered a question with six calls: two searches of the studies, no reading study by study, no limit reached (read from the recorded tool names and counts, not from the text). Steps 1, 3, 4 and 5 are open and wait for the operator: they need the signed-in dashboard.

## 13. What is known about an idea

OD-64, AQ #39, 2026-12-30. Installed 2026-12-31 with v03.45.0-rc2 ([record](../evidence/deploy/V03450_RC2_DEPLOYMENT.json)).

| Question in the chat | Tool | What it gives |
|---|---|---|
| What would this idea have to earn? | `check_idea_economics` | Cost against the usual move for a holding time and session, the share of trades that must be right, the years of history needed, closed families and studies of the idea. Recorded figures of the [feasibility map](SF_FEASIBILITY_MAP.md) and arithmetic |
| Where does this strategy stand? Is it ready for PAPER? | `get_strategy_status` | Its steps from the campaign to PAPER and DEMO, what blocks it, who acts next |
| Why does Scalping lose? | `get_scalping_period` | As before, and `entry_fills`: how many PAPER entries used a quote from before the decision (the broker's clock against the server's, so never exact), and what the price moved between signal and fill |
| Which mechanisms were refused, and why? | `search_studies` | Each verdict now has its reason: no advantage shown before costs, not enough after costs, overfitting, no power, blocked, not measured, void |

The instructions of the chat ask it to say which of these a sentence is: a recorded fact, a tested result, a hypothesis, a suggestion, something unknown, or a decision of the operator. The two new tools belong to the chat only. A session that writes a draft never sees
them, because a verdict is no development evidence.

**After a way back to v03.44.0 or earlier:** a hypothesis that was written with a `study` or without a strategy version is still shown there, but its status cannot be changed until this release is back. Nothing is lost.
