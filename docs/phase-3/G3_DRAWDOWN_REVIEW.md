# Gate G3: the drawdown basis (review 2026-12-23)

**Status: problem confirmed with synthetic accounts. No gate was changed.** G1 to G5 stay frozen; a correction is a new gate version for future studies, by operator
decision, and never re-judges a recorded result.

## The problem

`research.qualification.gates` divides the drawdown in USD by a fixed 10,000 and requires at most 10 %. The drawdown comes from an account that compounds
(`evidence.compute_metrics`), so the same fall in per cent becomes a larger USD amount as the account grows. The gate gets stricter the more a strategy earns and the more it
trades. `research_engine.protocol` measures the fall from the running peak of the account instead: two G3 with one name and one limit.

`packages/maq-api/tests/test_research_feasibility.py` pins the behaviour: the same twelve losses pass on a small account and fail on a grown one, with the same fall of under 3 %.

## Measured

300 synthetic accounts per row, trades of +1.2 R or -1 R, 0.25 % risk, the real `compute_metrics` and `gates`. Share that passes **G1 and G3**:

| True edge | Trades | Today | Fall from the running peak | Constant risk | Median fall from the peak |
|---|---|---|---|---|---|
| +0.20 R | 300 | 99 % | 99 % | 99 % | 2.3 % |
| +0.20 R | 1,000 | 99 % | 100 % | 100 % | 3.1 % |
| +0.20 R | 3,000 | **22 %** | 100 % | 100 % | 3.9 % |
| +0.10 R | 3,000 | **53 %** | 95 % | 93 % | 6.0 % |
| +0.05 R | 3,000 | 37 % | 67 % | 63 % | 8.6 % |
| none | 1,000 | 39 % | 41 % | 40 % | 9.2 % |
| none | 3,000 | 4 % | **10 %** | 8 % | 16.3 % |
| -0.10 R | 1,000 | 0 % | 0 % | 0 % | 24.7 % |

At 0.5 % risk the effect is larger (+0.20 R, 3,000 trades: 0 % today, 87 % and 81 %). Up to about 1,000 trades at 0.25 % the three definitions hardly differ.

**The price of a correction:** strategies without an edge pass more often as well: at 3,000 trades 10 % instead of 4 %, about 2.5 times. G3 is a risk limit, not a test for an edge; G1, G2, G4
and G5 carry that. A new version has to be judged with all gates together.

A second, independent test (skewed and clustered results, 120 accounts, G1 and G3 at 3,000 trades) agrees: +0.20 R 38 % today and 100 % from the peak, +0.10 R 49 % and 100 %, none 4 % and
10 %.

Limits: independent trades with two outcomes. Real trades cluster, so real drawdowns are larger in every column.

## Alternatives

| | Definition | For | Against |
|---|---|---|---|
| A | Fall from the running peak of the account, 10 % | One definition with `research_engine.protocol`; what an operator sees | Depends on the order of the trades through compounding |
| B | The same trades at a constant risk of the first balance, 10 % | Independent of account growth | A second accounting next to the ledger |
| C | Leave it | No change | Refuses good strategies with many trades, exactly those with the best evidence |

**Recommendation: A**, as a new gate version, for studies preregistered after the decision. Before the decision: all gates together on planted edges and on noise, and a list of the
recorded trials whose **only** failure was G3 (not checked here; it needs the production records). Recorded verdicts and trial counts stay.

It decided nothing in the study of 2026-12-21: every variant also failed G1 and lost most of its account.
