# Research method 3 (2027-01-02)

Decision [OD-70](DECISIONS.md#od-70), AQ #38. It follows the [audit of the method](SF_RESEARCH_METHODOLOGY_AUDIT.md).

**Built and tested in LAB, not active.** No gate, count, recorded verdict, protocol or production setting was changed. No price was read and no historical trial was run. Production was read once, for the statistics in section 2.

## 1. The answer

* **The present gate is much higher than we said.** The audit named a yearly Sharpe ratio of about 2 and called it a lower bound. With the real spread between the recorded trials G4 asks for **5.5 on 7.7 years and 5.6 on the registered gold years**. In the simulation no candidate passes it, not even one with a true ratio of 2.0. Seen from today, G4 is no test but a closed door.
* **Method 3 judges one frozen candidate on days nobody used to choose it,** with a count of confirmations of its own. In the simulation it gives a false GO in 0.3 % of single claims (allowed: 0.76 %) and in 0.6 % of whole programmes of 12 claims (allowed: 1.7 %).
* **It is no shortcut.** On two years of new days the complete rule finds a true ratio of 1.0 in 7 %, 1.5 in 21 to 23 % and 2.0 in 47 to 48 % of the cases; with 2022-2023 in front of them in 17 to 18, 50 to 51 and 82 to 84 %. That holds for the next claim; every later one finds less. A ratio of 0.5 stays out of reach of any honest method on our data.
* **Most studies without an advantage will end INCONCLUSIVE** (83 to 89 % with a useful effect of 0.5), not NO-GO. That is what the data can say.
* **Two kinds of returns break the promise:** rare large results, closed by limits on the loss and the gain the rules allow, and slowly changing conditions, which no test on two years can close (section 5).
* **It is only for strategies whose rules limit the loss of a session.** One without a stop, or with many independent trades a day and no daily limit, cannot be judged here.
* **There is no candidate to use it on today.** That decides the order of the steps in section 9. Since 2027-01-02 its three verdicts are the rule for new LAB studies (section 10).

## 2. What the recorded trials say (one read-only look, 2027-01-02)

Counts and spreads only: no quote, no name, no single result, nothing of OD-07. Transaction set to read only; 24 seconds; the script was tried on an invented database first ([script](../evidence/research-method-3/ledger_read.py), [answer](../evidence/research-method-3/LEDGER_SPREAD.json)).

N_sel is 4,681 and N_raw 5,581. Of the 4,490 units with a Sharpe ratio, 4,255 come from the evolution, all on the same 252 sessions, 217 from research records and 18 from factory trials.

| Which trials set the bar | Spread between trials, a year | Bar on 5.7 years | Bar on 7.7 years |
|---|---:|---:|---:|
| **All, as G4 counts today** | **1.28** | **5.62** | **5.47** |
| Without the 217 research records | 1.06 | 4.87 | 4.71 |
| Without the clear losers (below -2 standard errors, 9 % of all) | 0.26 | 2.49 | 2.22 |
| Spread by chance only (what the audit assumed) | 0 | 2.22 | 1.92 |
| All trials, but without counting the evolution | 1.28 | 4.59 | 4.45 |

* **The losers set the bar, not the number of trials.** Leaving 4,374 of 4,681 units out of the count would lower it from 5.6 to 4.6; leaving the clear losers out of the spread lowers it to 2.5. The formula takes the spread as a sign that large ratios are common. Ours is lopsided: 9 % lie below -2 standard errors, 3.3 % above +2, where chance alone puts 2.3 % on each side. (Part of the fall to 2.5 comes from cutting one side at all: a symmetric spread of the same size, cut the same way, falls from 5.6 to 4.4.)
* **Families.** The 217 research records are 5 % of the units and have three times the spread of the evolution (3.3 against 1.1), and a fifth of them (21 %) lie below -2 standard errors.
* **Near-copies.** Of 4,255 evolution series 4,042 differ. They move in about 73 independent directions; independent series would show about 237. The count is generous, but it matters less than the spread.
* **Clean periods.** No evolution series touches 2022-2023 or a day from 2026-08-10 on.

The last four rows are a diagnosis, not a proposal: taking losers out of a count after seeing them is exactly what the count is there to prevent. Nothing was changed.

## 3. The method in five stages

The binding text is `PROTOCOL` in [method3.py](../../packages/maq-api/src/maq_api/research/method3.py), frozen with the sha256 `c1522fa38720898f9e268c8197ff77e147e9d6775d6b31a7b13ba1ca613b49c4`. Another text is another method.

| Stage | Rule | Verdict it may give |
|---|---|---|
| 1. Exploration | Free search on released data. Every variant counts in N_sel as before | NO-GO (the useful effect is excluded for **every** variant, each inside the gain limit) or INCONCLUSIVE. Never GO |
| 2. Selection | One candidate per family: useful mean, above zero under stressed costs, then the largest t statistic | None |
| 3. Frozen hypothesis | Rules, code and costs (each by its sha256), days, looks, effects, both limits and the number of the claim, bound by a sha256 before the first day is read | BLOCKED, if a condition is missing |
| 4. Independent confirmation | Only days nobody used for the candidate | GO, NO-GO, INCONCLUSIVE |
| 5. PAPER | After a GO, once: 8 weeks and 100 closed trades on new days; the mean is above zero and the useful effect is not excluded | May only take the GO away |

**The verdicts**

* **GO:** the mean is above zero at the level of this look, at least as large as the useful effect, and above zero under stressed costs.
* **NO-GO:** the useful effect is excluded (at most 5 % wrong over all looks), and the rules limit the gain of a session. Asked first.
* **INCONCLUSIVE:** neither. No approval, and no proof that there is nothing.
* **BLOCKED** (a condition or a licence is missing), **NOT_MEASURED** (nothing was read) and **VOID** (a fault of the method) stay as they are and never become a NO-GO.

**Fixed in every plan before the start:** the smallest useful effect, the effect the study is designed for, the spread of a session, the largest loss and, for a NO-GO, the largest gain of a session, the looks, the power for both effects, the number of variants tried.

A GO says "above zero". The observed result of a GO is too high on average (2.4 where the truth is 1.5, on new days), so it is never the figure to plan money with.

**The formal rules**

* **Budget of false alarms:** 5 % for the whole life of the programme. Claim k gets 0.05 x 6 / (pi² k²). R013-EV used the first; the next has 0.76 %, then 0.34 %, 0.19 %.
* **Several looks:** look j of K uses the share 0.3 x 2j / (K (K - 1)), the last one 0.7. The shares add up to one, so the level holds however the looks depend on each other. This is the stricter limit the audit asked for. At most six looks, the first after 100 sessions or more.
* **Dependence in time:** the test of G4-C (`confirmatory.hac_t`), the larger p value of a Newey-West and a block method. G4-C also asks for a deflated ratio at the number of confirmations; method 3 does not, because the level of the claim already carries that number.
* **Enough sessions:** a look with fewer than 100 sessions that closed a trade gives no verdict. Without this rule 126 empty sessions were a NO-GO; the code review found it.
* **Loss limit:** by its rules the strategy may lose at most 2 spreads of a session in one session. A candidate without such a limit cannot be judged here. Gaps and late fills belong into the limit: a session that loses more ends the chance of a GO for good.
* **Gain limit:** a NO-GO needs the same on the other side, at most 3 spreads. A strategy that lets its wins run without a target ends GO or INCONCLUSIVE, never NO-GO.
* **What counts:** a claim counts from the moment its plan is frozen, also when it is given up, void or blocked later.
* **Power:** at least 80 % at the design effect, which is at most the explored result less the luck of the best of all variants tried. The best of 50 on the registered years owes about 0.95 of its ratio to luck.
* **Stopping:** at the first verdict or after the last look. No extension, no second candidate of the family on the same days.
* **Families:** k counts claims, not names. Calling an idea a new family gives it no larger level. An idea inside an ended family needs new information and the operator's decision.
* **History and PAPER together:** only if the frozen plan names both, neither was used by the family, an operator decision released the history, and rules and costs are the same. Explored days never join.
* **Reuse:** a confirmation day that was read is spent for every claim frozen afterwards.

## 4. The simulation

### Plan 1: the test itself

These runs have neither the minimum of 100 sessions with a trade nor the two limits; those came later, out of the checks. Their heavy-tailed returns would all be refused by the loss limit. So this table shows how the test behaves, and the next part shows the complete rule.

Invented returns: heavy tails, changing volatility, 50 variants explored on 1,444 days, the best one confirmed. Claim 2, useful effect 0.5 a year, stressed costs 0.25 more. The plan and the program were frozen before the first result ([plan](../evidence/research-method-3/SIM_PLAN.md), [results](../evidence/research-method-3/RESULTS.json)). "New days" has looks after 126, 252, 378 and 504 sessions; "with history" puts 390 unused sessions in front.

| True state | Best of 50 judged at 5 % | G4 today | G4, chance spread | G4-C, one look, new days / with history | **Method 3 GO, new days** | **Method 3 GO, with history** | Method 3 NO-GO, new days / with history |
|---|---:|---:|---:|---:|---:|---:|---:|
| No advantage | 28 % | 0 | 0 | 0.36 / 0.45 % | **0.25 %** | **0.28 %** | 11 / 16 % |
| 0.3 | 60 % | 0 | 0 | 1.1 / 2.0 % | 1.0 % | 1.4 % | 5 / 6 % |
| 0.5 | 79 % | 0 | 0.05 % | 2.4 / 4.0 % | 1.8 % | 3.1 % | 2.5 / 2.2 % |
| 1.0 | 98 % | 0 | 3.2 % | 10 / 22 % | 7.6 % | 19 % | 0.4 / 0.1 % |
| 1.5 | 100 % | 0 | 30 % | 29 / 56 % | 25 % | 52 % | 0 |
| 2.0 | 100 % | 0 | 77 % | 55 / 84 % | 51 % | 82 % | 0 |
| One variant of 50 has 1.5 | 95 % | 0 | 5 % | 31 / 57 % | 27 % | 52 % | 0.1 / 0 % |
| The advantage is gone after the search | 100 % | 0 | 31 % | 0.37 / 0.49 % | 0.27 % | 0.31 % | 11 / 16 % |
| Best of 500 without advantage | 45 % | 0 | 0 | 0.40 / 0.45 % | 0.29 % | 0.31 % | 11 / 16 % |
| No advantage, autocorrelation 0.3 | 28 % | 0 | 0.2 % | 0.37 / 0.46 % | 0.30 % | 0.34 % | 12 / 17 % |
| No advantage, volatility doubles | 27 % | 0 | 0 | 0.32 / 0.39 % | 0.23 % | 0.27 % | 7 / 8 % |
| Half-years of +2 and 0 | 98 % | 0 | 3.4 % | 15 / 25 % | 14 % | 23 % | 1.5 / 0.9 % |
| **Half-years of +1.5 and -1.5, zero in the long run** | 28 % | 0 | 0 | 3.3 / 2.9 % | **3.3 %** | **3.0 %** | 21 / 24 % |

**Costs** (ratio of 1.0 before costs): with costs of 0, 0.5, 1.0 and 1.5 a GO comes in 9, 1.9, 0.27 and 0.03 % on new days, 19, 3.6, 0.31 and 0.03 % with history.

**The whole programme:** 12 claims one after another, no advantage anywhere, each family chosen by what looked best on everything read so far. At least one false GO in **0.56 %** of 20,000 programmes, 0.60 % with autocorrelation. Allowed: 1.74 %.

**Breaking the rules:** using the days of a failed claim again raises a programme to 3.5 %; looking at PAPER every five sessions raises one claim to 2.5 %, three times its level.

| Criterion, fixed beforehand | Result |
|---|---|
| C1 programme-wide false GO within the budget | Passed |
| C2 false GO of one claim within its level, seven cases, both routes | Passed |
| C3 at most 5 % false NO-GO | Passed (at most 2.7 %) |
| C4 the looks cost at most 7 points against one look | Passed (at most 4.3) |
| C5 breaking the rules is visible | Passed |

**The comparison with G4 is not quite fair,** in both directions: G4 reads the explored days, method 3 needs two more years; and 50 variants that share one truth do not spread like our ledger. The fair partner is G4-C on the same days. Against it method 3 is 3 to 4 points weaker at 1.5 and 2.0; it gives earlier answers and a NO-GO.

### Plan 4: the complete rule

Three invented strategies that keep the loss limit, 5 % of the stops filled up to 0.5 R worse ([plan](../evidence/research-method-3/PLAN_4.md), [results](../evidence/research-method-3/RESULTS_4.json)): one trade a day with a target of 1.5 R; a trade in 40 % of the sessions with a target of 2 R; up to three trades of 1 R until the first loss. Lowest and highest of the three:

| True ratio | GO, new days | GO, with history | NO-GO, new days | NO-GO, with history |
|---|---:|---:|---:|---:|
| 0 | 0.21 to 0.28 % | 0.24 to 0.27 % | 11 to 12 % | 16 to 17 % |
| 0.5 | 1.4 to 1.7 % | 2.9 to 3.0 % | 2.9 to 3.9 % | 3.0 to 3.2 % |
| 1.0 | 6.5 to 7.3 % | 17 to 18 % | 0.4 to 0.8 % | 0.2 to 0.4 % |
| 1.5 | 21 to 23 % | 50 to 51 % | 0 to 0.1 % | 0 % |
| 2.0 | 47 to 48 % | 82 to 84 % | 0 % | 0 % |

Both criteria passed: false GO within the level (0.76 %), false NO-GO at 0.5 and above within 5 %. The whole programme, the changing conditions and the broken rules were run with plan 1 only. The limits only take verdicts away. Where one removes an early NO-GO, a later look may still give a GO, but the level of the claim covers all looks together.

### Independent reproduction of plan 1

Another AI session wrote its own program from the plan alone and did not see these results ([report](../evidence/research-method-3/VALIDATOR_REPORT.md)). All five criteria passed there too.

| | This simulation, new days / with history | Independent, new days / with history |
|---|---:|---:|
| False GO of one claim, no advantage | 0.25 / 0.28 % | 0.28 / 0.31 % |
| 12 claims, at least one false GO (new days) | 0.56 % | 0.49 % |
| GO at 1.0 | 8 / 19 % | 10 / 21 % |
| GO at 1.5 | 25 / 52 % | 28 / 55 % |
| GO at 2.0 | 51 / 82 % | 54 / 83 % |

It also showed how fast later claims get weaker: at 1.5 the fifth claim finds 11 and 31 %, the thirteenth 3 and 13 %.

### What the checks broke, and what was done

The frozen plan did not test rare large losses. Both reviewers found them: a strategy with small daily gains and one large loss in 100 sessions got a false GO in 29 % of the cases on new days (true mean zero). The weakness is in the shared test, so G4-C has it too. Plans 2, 3 and 4 were written after the first result and after each other, each frozen before its own run. The minimum of sessions, the power formula and the [extra runs](../evidence/research-method-3/extra.py) came from the reviews and were not fixed beforehand.

1. **First cure: no GO when the results are lopsided** ([plan 2](../evidence/research-method-3/PLAN_2.md)). **Failed:** still 28 %. A loss that has not come yet leaves no trace in the data. Not adopted.
2. **Second cure: a limit on the loss the rules allow** ([plan 3](../evidence/research-method-3/PLAN_3.md)). Of four limits only the strictest, 2 spreads of a session, kept the level in the worst shape (0.5 %); 3 spreads gave 1.1 %. Confirmed once with 100,000 new worlds: 0.59 %, allowed 0.81. Adopted.

3. **The mirror: a limit on the gain for a NO-GO** (plan 4). A second review found a strategy whose whole advantage sits in one win in 200 sessions: a false NO-GO in 53 % of the cases. Of six limits the two strictest, 2 and 3 spreads, kept 5 % in the worst shape; 4 spreads gave 5.7 %. 3 spreads were confirmed once with 100,000 new worlds: 4.8 %, allowed 5.1. Adopted.

The second review also showed that the GO rates of plan 1 were not those of the rule with the loss limit. That is why plan 4 exists.

## 5. What the risk is

* **Slow regimes, the largest open risk.** An advantage that changes its sign every half year gives a false GO in about 3 %, four times the level; with changes every one or two years it is 6 to 13 %. The promise covers the average of the confirmed days, not the years after them. No test on two years can repair that.
* **PAPER after the GO is a weak protection.** After 40 sessions it lets half of the worthless candidates pass and removes a third of those with a true ratio of 1.0 and a quarter of those with 1.5. After 126 sessions it still lets half of the worthless ones pass and removes 23 and 14 % of the good ones. More time protects the good candidates, it does not catch the bad ones.
* **The limits count in spreads of the explored period.** If the results of a session become half as wide later, a loss of 2 spreads is one of 4, where plan 3 found 1.8 % false GO; a gain limit of 3 becomes 6, where plan 4 found up to 9.8 % false NO-GO. Results in R, with the size set by the stop, change less.
* **One gap can end a claim.** A strategy with a trade in 20 % of the sessions and 1 R at risk reaches 2.3 spreads with a loss of 1.5 R. Strategies with few trades need an honest limit that includes gaps, or they are refused.
* **The 5 % for a false NO-GO was tested for the two planned routes.** In the worst shape two looks at 100 and 600 sessions gave 5.9 % (second review).
* **False NO-GO has no limit for the whole programme,** only 5 % for each claim.
* **The method is stricter than it has to be:** it uses about a third of the allowed false alarms, because the larger of two p values counts and the looks share the level. That costs some power. It was not tuned after the result.
* **Each claim makes the next one harder.** Claim 5 has 0.12 %. Claims are to be spent on few, well-founded ideas.
* **It loosens one step.** G4 today lets nothing through. Method 3 would let through a good candidate and, in up to 2 % of all programmes, a bad one; more when conditions change slowly.
* **Not simulated:** PAPER fills that flatter, costs that change with volatility, several people looking at the data.

## 6. What it can show with the data we could have

Next claim, 80 % power, ratio after all costs. The formula is a little high: by up to 3 points against plan 1 and up to 6 against the complete rule, at most 1 point near the 80 % it is used for.

| Confirmation days | Smallest ratio found in four of five cases |
|---|---:|
| 2022-2023 alone, one look | 2.9 |
| Two years of new days, four looks | 2.6 |
| Three years of new days, six looks | 2.1 |
| 2022-2023 and two years of new days | 1.9 |

A ratio of 1.5 needs 5.7 years of confirmation, 1.0 needs 12 and 0.5 needs 48. With the power rule a plan below these figures does not start: it is BLOCKED, not NO-GO.

## 7. What exists and what was added

| Part | Use in method 3 |
|---|---|
| G4-C (`confirmatory.py`) | Its test and its error budget are used. Its record of claims is the pattern for ours, not yet connected |
| Strategy Factory, campaigns, Edge Discovery | Stage 1, unchanged. N_sel is counted as before |
| Learning v2 | Unchanged: it learns from development data, a confirmation is never a lesson |
| Hypotheses (`techi-hypothesis/1`) | New optional field `study.plan`, refused while the method is off |
| Register of studies | Its statuses are enough; each verdict has its word there. The list of ended families serves the family rule |
| PAPER | Stage 5 uses the existing minima of 8 weeks and 100 trades |
| AI assistant | Reads the register. It gets no tool that confirms or judges |
| Frozen protocol for 2022-2023, G1 to G5, OD-07 scorecard | Untouched |

Added: one pure module without database or network, the optional field and 55 tests. They check that the code gives the verdicts of the simulated rule, for plan 1 inside the limits and for the three strategies of plan 4 as they were drawn. No table, route, page or service.

## 8. Gaps

* **No storage of claims.** The number of the next claim is passed in. Binding use needs a reviewed record (on the pattern of G4-C) that is written before the first look.
* **The values are not proven.** The days are checked against the plan; that the values come from the rules, code and costs it names is not.
* **The field of a hypothesis checks the form only.** The start conditions (number of the claim, spent days, ended families) belong to the record of claims.
* **No reader for protected days.** Stage 4 on new days needs one.
* **G4 stays in the way.** Qualification asks for G1 to G5. As long as G4 is required, a GO of method 3 leads nowhere.
* **All costs of a trade belong to the session that closes it.** A cost booked in a session without a closed trade (swap, commission at the entry) is refused as a fault of the data.
* **The limits are taken from the plan.** That the rules really hold them (stop, daily limit, target) has to be checked when a plan is reviewed.
* **The useful effect is the operator's to set.** 0.5 a year is an example.

## 9. Decisions for activation

**A was approved by the operator on 2027-01-02 and is in force as the rule of section 10. B, C, D and E are not approved;** the method stays switched off. They do not depend on A, and C to E make sense only after B.

| | Decision | What it changes | State |
|---|---|---|---|
| A | Use the three verdicts, the useful effect and the stated power in every **new** LAB study. A rule for the plans, no switch | Nothing in production. Stops closing families that were only not shown | **Approved 2027-01-02** |
| B | Accept the protocol text above as the rule of confirmation, with the useful effect for each strategy type and both limits | Opens the building of the record of claims and of the reader for new days; then the switch | Not approved. Advice: when the first candidate exists |
| C | What G4 means for a candidate with a GO in stage 4: required as today, or a reported figure | Departs from OD-17 and OD-39 for that candidate | Not approved. Decide with B |
| D | 2022-2023 through this route only; the frozen protocol gives them up; joined with new days | Departs from OD-DATA-4 | Not approved. Not before a candidate is frozen: they can be used once |
| E | New days from 2026-08-10 on may be read at the looks of a frozen plan | Touches the protected days: what is read here is no longer a hold-out for G5. OD-07 keeps its own measurement | Not approved. Decide with B |

## 10. The rule for every new LAB study (decision A)

It holds for every study whose plan is approved after 2027-01-02, and for LAB plans that were written earlier and never run, the frozen protocol for 2022-2023 excepted. Studies that are running keep their own frozen protocol (OD-07 scorecard, P7, the shadow experiments).

**The plan states, before any price or result is read:**

1. **The useful effect:** the smallest advantage after costs that would be worth trading, in the unit of the study, with its reason.
2. **The power:** the chance to find that effect with the events and sessions the data really hold, sessions counted as dependent. 80 % stays the threshold, as in the earlier plans: below it a study is not run, unless the operator approves exactly that.
3. **The criteria:** the test, its level with the correction for all units, the interval, the costs and the stressed costs, and the sentence that leads to each verdict.

**The verdict:**

| Verdict | When |
|---|---|
| GO | The advantage after costs is shown at the stated level, its mean is at least the useful effect, and every economic criterion holds. It opens the next stage and nothing else: G1 to G5 stay as they are |
| NO-GO | The upper end of the stated interval lies below the useful effect. The evidence excludes it |
| INCONCLUSIVE | Everything else, a failed test with too little power above all |
| BLOCKED, NOT_MEASURED, VOID | As before: data or licence missing; not run; a fault of the method |

* **Missing power is never evidence of a missing advantage.** "Not significant" alone is INCONCLUSIVE.
* **INCONCLUSIVE is no invitation to repeat.** The same question on the same data is not run again; it needs new information and the operator's approval. Every trial keeps counting.
* **A label of an older tool is not a verdict.** `research_engine/factors.py` calls a factor `REJECTED` when the data were enough and nothing was found; it does not ask whether a useful effect was excluded. A new study that uses it takes its verdict from the table above.
* **Recorded verdicts stay as they are.** This rule judges no old study again.
