# techi-generator/9: learning by mechanism, feasibility before cost, explained empty slots

Status: implemented on `techi/development`, 2026-12-25; deployed 2026-12-25 (v03.36.0-rc1). Its first campaign (rc-0060) was refused by
the provider; the corrected answer schema (section 6) is deployed since 2026-12-25 (v03.36.1-rc1); campaigns have run with it since (AQ #38). Research only: gates
G1-G5, trial accounting, the lesson policy (3), budgets, stop rules and the evolution policy are unchanged.

New campaigns use it by default. A recorded campaign and its continuations keep their generator, prompt, mechanism
classifier and refusals; generators 2 to 8 are byte-pinned by tests.

## 1. Learning

| Part | Before (`/8`) | `/9` |
|---|---|---|
| Mechanism | tags from indicator names | `techi-mechanism-classifier/3` (`factory/mechanisms.py`): read from the rules in one notation (`a > b` = `b < a`; z-score below -2 = close below the 2-deviation band). `rule_identity` names equal rules |
| History | one timeframe, labels only | `techi-history/2` (`research/history_v2.py`): tested rules with trades, net, stress net and net without the market's move; the other timeframes, each entry labelled; trigger kinds nobody tested; ideas stopped before a test |
| Ids | 64-character hashes | `#` + 8 characters in the prompt. The full ids stay in the pre-registration, and the reservation records what each short id stands for (`prompt_refs`) |

One campaign uses one classifier (`campaigns.classifier_of`). Signatures of two classifiers are never compared.

**Classifier 4** (2026-12-27, `mechanisms.classify(spec, 4)`) corrects names that 3 gives wrongly. A new `/9` campaign records
`generation.classifier: 4`; a campaign without the key keeps 3, and so do its continuations. The output of 3 is pinned by tests.

| Rule | 3 | 4 |
|---|---|---|
| ATR or band width crosses its average or a level (`ce157f10`) | `candle_structure` | `volatility_cross` |
| Price crosses a scaled average on its far side, for example buy below `0.996 * ema20` (`9a1277fe`) | `ma_cross` | `average_fade` |
| Middle Bollinger band against price | a band | the 20-bar average it is |
| Scaled price on the right side of a comparison | not turned round | same as the other notation |
| Open below and close above a level, or "near the high but below it" | `failed_break` | only a high beyond the level with a close back inside (or the mirror) is one |

Still coarse: a buy when the price crosses below `1.004 * ema20` stays `ma_cross`. The Learning page names all versions with classifier 4,
whatever was recorded with them.

## 2. Feasibility

**The objective** (`research/objective_check.py`, `techi-objective-check/1`) is read at creation and again before a paid
call. Refused only from sentences that say one thing about every trade ("hold every trade for at least 4 hours", "close every
trade within 60 minutes") and only when no candidate can keep them: a minimum above the maximum, a minimum above the longest
time limit where the style makes that limit mandatory, a maximum shorter than one bar. A campaign is refused only when this
holds on every template. Any other wording ("hold winners for 4 hours and close losers within one") is a warning, like a move
the period rarely gives, heavy costs, a wide stop or more ideas than slots. A sentence it does not understand, or a negated
one, is not read.

**The rule screen** (`research/rule_screen.py`, `techi-rule-screen/1`) runs after the answer and before registration, in a
child process outside any transaction. It counts the bars on which an entry rule is true and compares them with every
version already evaluated on that timeframe and with the campaign's own versions. It reads rules and development bars, never
a result. Its memory is bounded, and short of memory the kernel ends it before the api.
`research/screening.py` judges:

| Case | Effect |
|---|---|
| fewer signals than the development sample of trades | refused: the signals are an upper limit of the trades |
| the same signals and every other rule as a version whose development runs, under the same dataset, costs, scenarios and gap policy, all left evidence (or a version of this campaign) | refused: the trades would be the same. Not in a hybrid campaign for an idea with parameters to explore |
| 80 % or more of its signals are those of an earlier version | warning, with the share expected by chance |
| few trades if every one lasts its whole time limit | warning (an estimate) |
| a variant of a failed mechanism | warning (a refusal for `/8`) |
| heavy costs over its holding time | warning |
| the screen cannot read it (no dataset, another instrument, a fault) | goes on, reason recorded |

A refused idea stays recorded as a proposal. It gets no version, no backtest and no trial, and it may be proposed again: on
another dataset it may have enough signals.

A campaign none of whose ideas reached a backtest ends `INCONCLUSIVE`, not `NO_QUALIFIED_CANDIDATE`.

## 3. The prompt and the answer

- One rule per question; the earlier prompts asked for exactly N ideas and for fewer weak ones at the same time.
- An answer holds 0 to N candidates. `open_slots` gives the mechanism considered, a reason code and a sentence for each empty
  slot. A malformed entry is counted, never a refusal. A slot without a reason is counted as `unexplained`.
- Research sections are measured as they are sent (lossless tables), so the `horizons` section fits on M5 and H1.

## 4. Measured, without a paid call

The recorded requests were rebuilt (their sha256 matched) and rendered again as `/9` from the same evidence.

| Request | `/8`, characters | `/9`, characters | Change | Hash characters | `horizons` section |
|---|---|---|---|---|---|
| `rc-0056` M15 | 140,991 | 100,185 | -29 % | 32,400 -> 0 | yes -> yes |
| `rc-0057` H1 | 150,660 | 113,898 | -24 % | 34,240 -> 0 | no -> yes |
| `rc-0058` M15 | 142,613 | 100,599 | -29 % | 32,784 -> 0 | yes -> yes |
| `rc-0059` M5 | 120,360 | 105,131 | -13 % | 17,632 -> 0 | no -> yes |

System prompt and request together. The system prompt alone goes from about 10,350 to 4,380 characters. The `/9` requests also
hold 12 to 45 tested rules with their results, which `/8` did not show.

Checks on the 212 recorded versions, development file only (2024-01 to 2025-09-25):

- Signals were an upper limit of the recorded trades for all 186 versions compared.
- Of 26 versions below 100 trades the screen stops 12 before the backtest. It stops none of the 160 others.
- The estimate warns of 20 versions; 12 of them had fewer than 100 trades. That is why it is only a warning.
- 90 versions share 80 % or more of their signals with an earlier one; 4 are the very same trades.
- 59 mechanism keys of the earlier classifier become 45.
- The four objectives of `rc-0056` to `rc-0059`: no refusal; two cost warnings for the M5 one.

- Memory and time of the screen process, 40 dense earlier rules, on the development machine: 267 MB and 35 s for 124,000 M5
  bars (the size of the 2024-2025 file), 487 MB and 67 s for 285,000. Not measured in the api container.

These figures come from the versions the checks were developed on. They say nothing about the quality of new ideas: only a
campaign with `/9` can show that.

## 5. Limits

- `rule_fingerprint` ignores the timeframe: a rule accepted on one timeframe is refused as a duplicate on another.
- A rule that reads another instrument is not screened.
- The screen needs the research input store of the api container, where the development dataset lies.
- In an evolution campaign the names of the niches still come from classifier 1 (names only, nothing is compared).
- Rollback: an earlier release does not know `/9`. Finish or stop `/9` campaigns first. The same holds for a campaign with
  `generation.classifier`: a release before classifier 4 refuses it, so api and research worker are deployed together.

## 6. The answer schema and the provider's limit

The provider compiles the answer schema to a grammar of limited, unpublished size. rc-0060 was refused before the model ran
(HTTP 400, "The compiled grammar is too large"), like rc-0035 before it. It ended `INCONCLUSIVE` with a technical failure: no
version, no trial, no lesson. `techi-wire-v9/1` had added a list of objects to the `/8` schema.

`techi-wire-v9/2` carries the same information as plain texts that our code reads and checks:

- an open slot: `<reason code> | <mechanism considered> | <evidence id or -> | <detail>`; a malformed one is counted;
- the structural explanation: `[]`, or five texts `<name>: <text>`; anything else refuses the candidate, never repaired.

| Schema, every reference expanded | Nodes | Properties | Provider |
|---|---|---|---|
| `/8` (rc-0057 H1, rc-0058 M15, rc-0059 M5) | 75 | 61 | accepted |
| `techi-wire-v9/1` (rc-0060 M15) | 81 | 66 | refused |
| `techi-wire-v9/2` (M5, M15 and H1 alike) | 72 | 56 | accepted (M15) |

Proof, 2026-12-25: one real call from the production container with the production account, `claude-opus-5-5` and the complete
schema, but a short request and effort `low`. It was accepted (`end_turn`), 8,812 input and 827 output tokens, 0.052 USD. The
answer went through `generator.record` with the production template and bounds in a throw-away database: the candidate was
accepted without a problem, and the open slot and the explanation were read in full. It is not registered anywhere. Not
proven by it: a full request at effort `high`, and M5 / H1, whose schemas have the same shape and at most as many enum values.

A free token count does not compile the schema. `generator_v9.PROVEN_SHAPE` records the proven shape and a test refuses any
other one: **a changed answer schema needs one real call before a release.**
