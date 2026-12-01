# IRE-7: native ToDate re-test, operator runbook (manual Windows run)

Status: **IRE-7 accepted 2026-12-01 on attempt 2.** The evidence is sealed (`a55f0b79…`), and the verdict is that
**ToDate is exclusive**: [IRE7_ACCEPTANCE.json](IRE7_ACCEPTANCE.json). Attempt 1 is preserved as supplementary
evidence only. The steps below are the record of what was run.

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

## Exact operator steps, attempt 002 (authorized once by the operator, 2026-12-01)

Run every Windows command in **one** Windows PowerShell 5.1 window, in order. **STOP** and report when a step's
expected output does not appear, when Preflight refuses, or when a required artifact is missing.

### 0. Dev build machine (macOS): put the package on the transfer medium

```sh
shasum -a 256 ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-002.zip
cp ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-002.zip /Volumes/<USB>/
```
Expected: `1518756b0a739410dc73e0ced917b338a889231322b99c7683c71a8145ce88ea`.

### 1. Windows: variables, and MT5 must be closed

```powershell
$D  = 'C:\MT5-Research'                  # portable MT5 (data folder = terminal folder)
$W  = 'C:\TECHI\ire7-002'                # attempt 002 working directory
$A1 = 'C:\TECHI\ire7'                    # attempt 001 folder holding techi-evidence-ire7-s01-todate-001.zip
$P  = 'C:\TECHI\ire7-001-preserved'      # attempt 001 preservation folder
$Recovered = 'C:\<folder>\<recovered attempt 001 report>.htm'   # SET to the recovered HTML
$U  = 'E:\'                              # transfer medium
New-Item -ItemType Directory -Force $W | Out-Null
Get-Process terminal64, metatester64 -ErrorAction SilentlyContinue
```
Expected: no output. If a process is listed, close MT5 and repeat the last line.

### 2. Preserve attempt 001 (evidence ZIP, recovered HTML, original .tst cache, run folders, logs)

```powershell
New-Item -ItemType Directory -Force "$P\evidence", "$P\recovered", "$P\tst", "$P\agent-runs", "$P\logs" | Out-Null
Copy-Item "$A1\techi-evidence-ire7-s01-todate-001.zip" "$P\evidence\"
Get-ChildItem -LiteralPath (Split-Path $Recovered) -File -Filter ([IO.Path]::GetFileNameWithoutExtension($Recovered) + '*') | Copy-Item -Destination "$P\recovered\"
$Roots = @("$D\Tester", "$env:APPDATA\MetaQuotes\Tester") | Where-Object { Test-Path $_ }
$Tst = @(foreach ($r in $Roots) { Get-ChildItem $r -Recurse -File -Filter *.tst })
$Tst | Select-Object FullName, Length, LastWriteTime | Export-Csv "$P\tst\ORIGINAL_PATHS.csv" -NoTypeInformation
$i = 0; foreach ($f in $Tst) { $i++; Copy-Item $f.FullName ("$P\tst\{0:D2}_{1}" -f $i, $f.Name) }
$Res = @(foreach ($r in $Roots) { Get-ChildItem $r -Recurse -Directory -Filter techi_research | Where-Object { $_.FullName -match '\\Agent-[^\\]+\\MQL5\\Files\\techi_research$' } })
foreach ($t in $Res) { $a = $t.Parent.Parent.Parent; Copy-Item $t.FullName "$P\agent-runs\$($a.Name)" -Recurse; if (Test-Path "$($a.FullName)\logs") { Copy-Item "$($a.FullName)\logs" "$P\logs\$($a.Name)" -Recurse } }
if (Test-Path "$D\Tester\logs") { Copy-Item "$D\Tester\logs" "$P\logs\tester" -Recurse }
if (Test-Path "$D\logs") { Copy-Item "$D\logs" "$P\logs\terminal" -Recurse }
Get-ChildItem $P -Recurse -File | Where-Object { $_.Name -ne 'SHA256-MANIFEST.txt' } | ForEach-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower() + '  ' + $_.FullName.Substring($P.Length + 1).Replace('\', '/') } | Set-Content "$P\SHA256-MANIFEST.txt" -Encoding ASCII
"evidence zip: $(Test-Path "$P\evidence\techi-evidence-ire7-s01-todate-001.zip")  recovered files: $((Get-ChildItem "$P\recovered").Count)  tst: $($Tst.Count)  agent research folders: $($Res.Count)"
(Get-FileHash "$P\evidence\techi-evidence-ire7-s01-todate-001.zip").Hash
```
Expected: `evidence zip: True  recovered files: >=1  tst: >=1  agent research folders: >=1`, then the attempt 001 ZIP
hash (note it). Any `False` or `0`: STOP. Nothing in attempt 001 is edited or deleted.

### 3. Cache isolation (only after step 2): fresh native execution

```powershell
foreach ($f in $Tst) { Rename-Item -LiteralPath $f.FullName -NewName ($f.Name + '.ire7-001') }
foreach ($t in $Res) { Get-ChildItem $t.FullName -Directory | ForEach-Object { Rename-Item -LiteralPath $_.FullName -NewName ($_.Name + '.ire7-001') } }
@(foreach ($r in $Roots) { Get-ChildItem $r -Recurse -File -Filter *.tst }).Count
```
Expected: `0`. The originals stay in place under the `.ire7-001` suffix, and copies are in `$P`. Without a cached
result the tester must run the test again. The terminal and agent logs are appended to by MT5, never edited.

### 4. Package integrity and configuration

```powershell
Copy-Item "$U\techi-package-ire7-s01-todate-002.zip" $W
cd $W
(Get-FileHash .\techi-package-ire7-s01-todate-002.zip -Algorithm SHA256).Hash
Unblock-File .\techi-package-ire7-s01-todate-002.zip
Expand-Archive .\techi-package-ire7-s01-todate-002.zip -DestinationPath .\package
cd .\package
powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -VerifyOnly 2>&1 | Tee-Object -Append "$W\console-002.txt"
Select-String .\tester.ini -Pattern '^(Expert|ExpertParameters|Symbol|Period|Model|ExecutionMode|Optimization|FromDate|ToDate|Deposit|Leverage|UseRemote|UseCloud|Report|ShutdownTerminal)=' | ForEach-Object { $_.Line }
```
Expected:
- `1518756B0A739410DC73E0CED917B338A889231322B99C7683C71A8145CE88EA`
- `Package ire7-s01-todate-002: 6 files verified (SHA-256).`
- `Expert=TechiScalpResearch\TechiScalpResearchEA.ex5`, `ExpertParameters=techi_ire7-s01-todate-002.set`,
  `Symbol=XAUUSD`, `Period=M1`, `Model=4`, `ExecutionMode=400`, `Optimization=0`, `FromDate=2026.05.11`,
  `ToDate=2026.07.31`, `Deposit=20494.5`, `Leverage=1:500`, `UseRemote=0`, `UseCloud=0`,
  `Report=reports\techi_ire7-s01-todate-002`, `ShutdownTerminal=1`.

### 5. Install, then verify the installed EX5 and configuration

```powershell
New-Item -ItemType Directory -Force "$D\reports", "$D\MQL5\Experts\TechiScalpResearch", "$D\MQL5\Files\techi_research", "$D\MQL5\Profiles\Tester" | Out-Null
Copy-Item .\expert\TechiScalpResearchEA.ex5 "$D\MQL5\Experts\TechiScalpResearch\TechiScalpResearchEA.ex5" -Force
Copy-Item .\techi_ire7-s01-todate-002.set "$D\MQL5\Profiles\Tester\techi_ire7-s01-todate-002.set"
Copy-Item .\files\news.json "$D\MQL5\Files\techi_research\news.json" -Force
Get-FileHash "$D\MQL5\Experts\TechiScalpResearch\TechiScalpResearchEA.ex5", "$D\MQL5\Profiles\Tester\techi_ire7-s01-todate-002.set", "$D\MQL5\Files\techi_research\news.json" | ForEach-Object { $_.Hash }
Test-Path "$D\reports\techi_ire7-s01-todate-002.htm"
```
Expected:
- `0193E58C64D47D39F76DB03DD8A868168A70887CED799E99E8809A28938D8A9E` (EX5)
- `087AFC0EC440A43DCC8B426D066EF980744FF90741B5AAA3C1D5B87F2A55463E` (preset)
- `5682020FCA8B41350EE76B62C8B2264F331DEF651A361ED7D340353E1BE34C6F` (news.json)
- `False` (no report of this package yet)

### 6. Preflight (mandatory, MT5 closed)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir $D -Preflight 2>&1 | Tee-Object -Append "$W\console-002.txt"
$LASTEXITCODE
```
Expected: `Preflight PASS: MT5 closed; report folder C:\MT5-Research\reports exists; ...`,
`The report will be written to C:\MT5-Research\reports\techi_ire7-s01-todate-002.htm`, then `0`.
Any `REFUSED` or a non-zero code: STOP; do not start MT5.

### 7. Native Strategy Tester run (automatic report and shutdown)

```powershell
$T0 = Get-Date
Start-Process -FilePath "$D\terminal64.exe" -ArgumentList '/portable', '/config:C:\TECHI\ire7-002\package\tester.ini' -Wait
"started $T0  ended $(Get-Date)"
```
Expected: MT5 opens, and the Strategy Tester starts by itself with real ticks. Change nothing. When the test ends, MT5
writes the report and closes by itself, and the command returns.

### 8. Verify the fresh execution and the report

```powershell
Get-Process terminal64, metatester64 -ErrorAction SilentlyContinue
$R = Get-Item "$D\reports\techi_ire7-s01-todate-002.htm"; "report newer than start: $($R.LastWriteTime -gt $T0)"
$New = @(foreach ($r in $Roots) { Get-ChildItem $r -Recurse -Directory -Filter techi_research | Where-Object { $_.FullName -match '\\Agent-[^\\]+\\MQL5\\Files\\techi_research$' } | ForEach-Object { Get-ChildItem $_.FullName -Directory | Where-Object { $_.CreationTime -gt $T0 } } })
$New | ForEach-Object { $_.FullName }
$Run = $New[0].Name; "run id: $Run"
Select-String -Path $R.FullName -Pattern 'History Quality', 'real ticks' | Select-Object -First 4 | ForEach-Object { $_.Line.Trim() } | Tee-Object -Append "$W\console-002.txt"
```
Expected:
- no process listed (if one is, wait and repeat the first line);
- `report newer than start: True`;
- exactly **one** new run folder, then `run id: <name>`;
- the report's History Quality / real-ticks line(s), recorded as found. A value below 100 % is reported, not a stop.

A missing report, no new run folder or more than one: STOP. With no new run folder, the EA did not run, which
means a cached result.

### 9. Evidence collection

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir $D -RunId $Run -OutDir $W 2>&1 | Tee-Object -Append "$W\console-002.txt"
$LASTEXITCODE
(Get-FileHash "$W\techi-evidence-ire7-s01-todate-002.zip").Hash
```
Expected: `Package ire7-s01-todate-002: 6 files verified (SHA-256).`,
`Evidence written: C:\TECHI\ire7-002\techi-evidence-ire7-s01-todate-002.zip`, **no** `MISSING:` line, `0`, then the
ZIP hash (note it). A `MISSING:` or `REFUSED` line: STOP, keep the ZIP unchanged and report it.

### 10. Transfer

Windows:
```powershell
Copy-Item "$W\techi-evidence-ire7-s01-todate-002.zip", "$W\console-002.txt" $U
Copy-Item $P "$U\ire7-001-preserved" -Recurse
```
Dev build machine (macOS):
```sh
mkdir -p ~/TECHI-Dev/lab/ire7/attempt-002
cp /Volumes/<USB>/techi-evidence-ire7-s01-todate-002.zip /Volumes/<USB>/console-002.txt ~/TECHI-Dev/lab/ire7/attempt-002/
cp -R /Volumes/<USB>/ire7-001-preserved ~/TECHI-Dev/lab/ire7/attempt-001
shasum -a 256 ~/TECHI-Dev/lab/ire7/attempt-002/techi-evidence-ire7-s01-todate-002.zip
(cd ~/TECHI-Dev/lab/ire7/attempt-001 && shasum -a 256 -c SHA256-MANIFEST.txt)
```
Expected: the same ZIP hash as in step 9; every manifest line `OK`. AQ then records the attempt 001 seal result,
seals attempt 002, and hashes the recovered HTML and the `.tst` files.

### 11. AQ seal (dev build machine)

```sh
uv run python -m maq_api.research.windows_package seal ~/TECHI-Dev/lab/ire7/attempt-001/evidence/techi-evidence-ire7-s01-todate-001.zip \
  --package ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-001.zip \
  --allowlist config/research/ex5_allowlist.json --out-dir ~/TECHI-Dev/lab/ire7/sealed
uv run python -m maq_api.research.windows_package seal ~/TECHI-Dev/lab/ire7/attempt-002/techi-evidence-ire7-s01-todate-002.zip \
  --package ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-002.zip \
  --allowlist config/research/ex5_allowlist.json --out-dir ~/TECHI-Dev/lab/ire7/sealed
```
- **Attempt 001:** expected refused, `missing_evidence: report.htm`. The result is recorded.
- **Attempt 002:** expected sealed.
- Each collection is bound to its own package and nonce.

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
