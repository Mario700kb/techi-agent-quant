# IRE-7: native ToDate re-test, operator runbook (manual Windows run)

Status: **attempt 2 prepared 2026-12-01, NOT authorized to run.** Do not start it until the operator authorizes the
retry. IRE-7 is accepted only after the collected native evidence has been sealed and validated by AQ.

- **Retry package record:** [ISSUED_002.json](ISSUED_002.json). **Spec:** [package_spec_002.json](package_spec_002.json).
- **Attempt 1:** [ATTEMPT_001.json](ATTEMPT_001.json), package [ISSUED.json](ISSUED.json). It ran, but its evidence is
  incomplete. It is kept and recorded separately.
- **General package rules:** [WINDOWS_TEST_PACKAGE.md](../../architecture/WINDOWS_TEST_PACKAGE.md).

## What the run answers

When the Strategy Tester is given `ToDate=2026.07.31` (a Friday), does it test that day (inclusive) or stop before
it (exclusive)? This is A1-F21 and the "EA-LAB ToDate re-test" of the IRE design §6. The research EA writes the
first and last tick times into `run.json`, and AQ reads the answer from there.

## Attempt 1 (package `ire7-s01-todate-001`): incomplete, preserved

The operator ran the test on MT5 build 6328. The operator's figures:
- **Run:** history quality 100 %, 37,617,950 real ticks, installed EX5 SHA-256 verified;
- **Result:** 36 trades, net −564.79 USD, profit factor 0.47, equity drawdown 2.99 %.

Two problems:
1. The collector could not read the Tester log while MT5 was running, because the file was locked. Closing MT5
   resolved it.
2. `report.htm` is missing. The folder `C:\MT5-Research\reports` did not exist, and the Strategy Tester does not
   create it, so it wrote no report. The optimization cache dialog could not recover it.

**Recovered report.** Before any retry, the operator recovered the backtest from the native `.tst` cache and exported
an HTML report. The operator states that all financial metrics, trade counts, bars, ticks and OnTester results match
the original run. One discrepancy is **preserved as found**:
- the original backtest displayed **History Quality 100 %**;
- the recovered HTML report displays **0 % real ticks**;
- the cause is not established.

The HTML is not modified. It and the `.tst` file are supplementary attempt 1 material.

**Can attempt 1 satisfy IRE-7 without a rerun? No.** The evidence is insufficient under the unchanged contracts
([ATTEMPT_001.json](ATTEMPT_001.json) `ire7_acceptance_assessment`):
- **The ZIP is closed.** The attempt 1 collection ZIP has no `report.htm`. Its SHA256SUMS and `collection.json`
  bind its contents, so adding the recovered report is tampering, and the seal refuses it.
- **No provenance status.** A second collection under the same package and nonce would present a cache export as
  the run's own report. The collection format has no status for a recovered report, and adding one would relax the
  contract.
- **The quality contradicts.** The recovered report contradicts the original on the data quality of a Model 4 (real
  ticks) run, and the cause is unknown.
- **No seal, no verdict.** The native ledger `run.json` decides the verdict only inside a sealed bundle.

**What happens to attempt 1:**
- Its evidence ZIP `techi-evidence-ire7-s01-todate-001.zip` stays as it is: never completed, edited or merged with
  the retry evidence.
- Its nonce is consumed and is never issued again.
- Its figures are the operator's report, unsealed. They are not evidence and do not decide the IRE-7 verdict.
- Return the ZIP with the attempt 2 evidence (see the end of this runbook). AQ records the seal result; the expected
  result is refused, `missing_evidence: report.htm`.

## The retry package (revision 2)

| Item | Value |
|---|---|
| File | `techi-package-ire7-s01-todate-002.zip`, SHA-256 `1518756b0a739410dc73e0ced917b338a889231322b99c7683c71a8145ce88ea` |
| Location | TECHI dev build machine: `~/TECHI-Dev/lab/ire7/`, next to it the `.sha256` file. It is not in Git: it holds an EX5 |
| Nonce | new and one-time (`6qlxNEH5…`, in `package_manifest.json`). Attempt 1's nonce is not reused |
| EX5 | the same `TechiScalpResearchEA.ex5`, SHA-256 `0193e58c64d47d39f76db03dd8a868168a70887ced799e99e8809a28938d8a9e` (R6.3 research build, source `883cfa0`, lab MetaEditor 6328; allow-list role `research`) |
| Strategy, tester, window, data | identical to attempt 1: S01 `TX-XAU-M1-S01-MOM`, LIVE_PARITY, risk 0.25 %; XAUUSD M1, every tick based on real ticks, 2026.05.11 → 2026.07.31, deposit 20494.5 USD, 1:500, delay 400 ms; EA window 2026-07-01 → 2026-08-01 server time; ICMarketsSC-Demo history, all before **2026-08-10T00:00Z** |
| Changed from attempt 1 | `tester.ini` `ShutdownTerminal=1`: MT5 closes by itself after the test and the report. The collector has a `-Preflight` check, refuses while MT5 runs, and reads files with shared access. The README has the new steps |
| Report path | `Report=reports\techi_ire7-s01-todate-002` is relative to the terminal data folder. With `/portable` that is the terminal folder, so the report is **`C:\MT5-Research\reports\techi_ire7-s01-todate-002.htm`**. The folder must exist before the test |

## Exact Windows steps (PowerShell 5.1, Windows 10/11)

The commands assume the portable terminal is in `C:\MT5-Research`. If it is elsewhere, change `$D`. Keep everything
from attempt 1 where it is: do not delete its evidence ZIP, report folder or run folders.

1. **Unpack and verify the package** in a new folder, not inside attempt 1's folder:
   ```powershell
   New-Item -ItemType Directory -Force C:\TECHI\ire7-002 | Out-Null
   cd C:\TECHI\ire7-002
   # copy techi-package-ire7-s01-todate-002.zip here first
   (Get-FileHash .\techi-package-ire7-s01-todate-002.zip -Algorithm SHA256).Hash
   # must be 1518756B0A739410DC73E0CED917B338A889231322B99C7683C71A8145CE88EA
   Unblock-File .\techi-package-ire7-s01-todate-002.zip
   Expand-Archive .\techi-package-ire7-s01-todate-002.zip -DestinationPath .\package
   cd .\package
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -VerifyOnly
   ```
   Expected: `Package ire7-s01-todate-002: 6 files verified (SHA-256).` Any `REFUSED` line: stop and report it.
2. **Close MT5 completely.** The terminal stays logged in to the ICMarketsSC-Demo account with the **investor
   (read-only) password**; nothing in the package logs in. The research account is not approved yet (OD-22 /
   D-A5-04 OPEN). Do not run a DEMO execution test on this laptop at the same time (M-17).
3. **Create the report folder and install the files:**
   ```powershell
   $D = 'C:\MT5-Research'
   New-Item -ItemType Directory -Force "$D\reports", "$D\MQL5\Experts\TechiScalpResearch", "$D\MQL5\Files\techi_research" | Out-Null
   Copy-Item .\expert\TechiScalpResearchEA.ex5 "$D\MQL5\Experts\TechiScalpResearch\TechiScalpResearchEA.ex5" -Force
   Copy-Item .\techi_ire7-s01-todate-002.set "$D\MQL5\Profiles\Tester\techi_ire7-s01-todate-002.set"
   Copy-Item .\files\news.json "$D\MQL5\Files\techi_research\news.json" -Force
   ```
   The EX5 and `news.json` are byte-identical to attempt 1, so overwriting them changes nothing.
4. **Run the preflight**, with MT5 still closed:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir $D -Preflight
   ```
   Expected: `Preflight PASS: ...` and `The report will be written to C:\MT5-Research\reports\techi_ire7-s01-todate-002.htm`.

   It refuses, and lists every problem, when:
   - MT5 or a tester agent is running;
   - the `reports` folder is missing;
   - a report of this package already exists;
   - the EX5, preset or `news.json` is missing or differs from the package.

   Do not start the test until it passes.
5. **Start the test** only with the package configuration:
   ```powershell
   & "$D\terminal64.exe" /portable /config:"C:\TECHI\ire7-002\package\tester.ini"
   ```
   - The tester starts by itself.
   - Change no setting: no optimization, no MQL5 Cloud, no remote agents, no input edits.
   - Real ticks can take a long time. When the test ends, MT5 writes the report and **closes by itself**.
   - If the journal says the result was taken from the cache and the test was not run, stop and report it.
6. **Check the report**, after MT5 has closed:
   ```powershell
   Get-Process terminal64, metatester64 -ErrorAction SilentlyContinue   # must print nothing
   Get-Item "$D\reports\techi_ire7-s01-todate-002.htm"                  # must exist
   ```
7. **Run the collector:**
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir $D -OutDir 'C:\TECHI\ire7-002'
   ```
   - It refuses while MT5 or a tester agent is still running. Wait, then run it again.
   - If the tester agents are not under `%APPDATA%\MetaQuotes\Tester` or `C:\MT5-Research\Tester`, add
     `-TesterRoot '<folder>'`.
   - It takes the newest research run folder. Attempt 1's run folder stays where it is. If the collector picks the
     wrong one, add `-RunId '<run folder name>'`.
   - Expected: `Evidence written: C:\TECHI\ire7-002\techi-evidence-ire7-s01-todate-002.zip` and no `MISSING:` line.
     If a `MISSING:` line appears, do not add or edit files: report it.

## Returning the evidence to TECHI Quant

1. **Copy two files unchanged** to the TECHI dev build machine, into `~/TECHI-Dev/lab/ire7/`. Use a USB stick or the
   operator's usual private transfer; never a public share.
   - `techi-evidence-ire7-s01-todate-002.zip` (attempt 2);
   - `techi-evidence-ire7-s01-todate-001.zip` (attempt 1, as preserved);
   - attempt 1's recovered HTML report and its `.tst` cache file, unchanged (supplementary: AQ records their SHA-256
     and the History Quality discrepancy, never seals them as `report.htm`).

   Send the console output of steps 1, 4, 6 and 7 with them.
2. **AQ records attempt 1** (expected: refused, `missing_evidence`), then seals attempt 2:
   ```sh
   uv run python -m maq_api.research.windows_package seal ~/TECHI-Dev/lab/ire7/techi-evidence-ire7-s01-todate-001.zip \
     --package ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-001.zip \
     --allowlist config/research/ex5_allowlist.json --out-dir ~/TECHI-Dev/lab/ire7/sealed
   uv run python -m maq_api.research.windows_package seal ~/TECHI-Dev/lab/ire7/techi-evidence-ire7-s01-todate-002.zip \
     --package ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-002.zip \
     --allowlist config/research/ex5_allowlist.json --out-dir ~/TECHI-Dev/lab/ire7/sealed
   ```
   - Each collection is bound to its own package and nonce. The seal refuses a collection under the other package.
   - Revision 1 packages stay verifiable: the checker accepts the released revision 1 collector by its pinned SHA-256.

## Expected results and acceptance criteria (attempt 2)

**Evidence valid (all required):**
- **The seal succeeds:**
  - every required item is captured, `report.htm` included;
  - the installed EX5 matches `0193e58c…`;
  - the terminal build is recorded (attempt 1 ran on 6328; a LiveUpdate build is recorded as found);
  - history fingerprints are present.
- **Nothing is refused:**
  - no tampering, no other package or nonce, no credential marker;
  - `holdout_boundary_reached` is false;
  - every tick, deal and trade time is before 2026-08-10.
- **Trades:** `trades.csv` has at least one trade, so eligibility is `native_reference`. Zero trades is still
  recorded, as `not_eligible: no_trades`.

**History Quality:** record the History Quality / real-ticks line of the attempt 2 report, which the tester itself
writes, as found. Compare it with attempt 1: the original display showed 100 %, the recovered export 0 % real ticks.
A report below 100 % real ticks for this Model 4 run is recorded and explained before acceptance.

**Cross-check with attempt 1:** same EX5, inputs, window, model, build and history, so the sealed result should
match the operator's attempt 1 figures (36 trades, net −564.79 USD, PF 0.47). Any difference is recorded as found
and explained before acceptance. Attempt 1's figures are not substituted for attempt 2's.

**IRE-7 verdict**, from attempt 2 `run.json` `last_tick_utc`. The server runs at GMT+3 in summer, and Friday closes
about 23:55 server = 20:55 UTC:
- `last_tick_utc` on **2026-07-31** (about 20:5x UTC): **ToDate is inclusive**.
- `last_tick_utc` on **2026-07-30**: **ToDate is exclusive**.
- Anything else: **inconclusive**. It is recorded as found, and nothing is assumed.

`first_tick_utc` and `first_m1_bar_utc` show where the tester and the EA warm-up start relative to `FromDate`
2026.05.11; they are recorded as well.

**What it does not prove:**
- no strategy qualification, no profitability statement;
- no promotion, PAPER or DEMO permission;
- it is not a byte-identical S01 July comparison (IRE-6): the window is not the W8 window.

**Recording:** the sealed bundle's evidence id, the verdict, the build and the attempt 1 seal result go into
PHASE_REGISTRY IRE-7 and AQ #21. IRE-7 stays "prepared" until then.
