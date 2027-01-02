# Plan 2: one guard against lopsided results (written 2027-01-02 after the code review, before its first result)
Why: a strategy with small daily gains and a rare large loss passed the rule of plan 1 far too often (29 % with one loss of -12 in 100 sessions, true mean 0). Its mirror, rare large winners, gave 16 % false NO-GO.
Guard, one value, fixed now: at a look where the skewness of the sessions (`confirmatory.moments`) is below -2 there is no GO; where that of (useful - x) is below -2, that is skewness above +2, there is no NO-GO. Everything else stays as in plan 1, with the minimum of 100 sessions with a result. The guard can only take verdicts away.
20,000 worlds each, claim 2, both routes, new seeds.
Criteria: G1 false GO <= level + 2 standard errors with a rare loss of -12 in 1 of 100 sessions and of -3 in 1 of 20 (true mean 0). G2 false NO-GO <= 5 % + 2 standard errors with a rare win of +10 in 1 of 50 sessions (true mean = useful effect). G3 in the heavy-tailed worlds of plan 1 the guard costs at most 3 points of GO at 1.5 and 2.0. G4 false GO there stays within the level.
Reported without criterion: a loss of -24 in 1 of 200 sessions. When it has not happened yet, nothing in the data shows it.
If G1 or G2 fails the guard is not adopted and the hole is named as open. One run.
