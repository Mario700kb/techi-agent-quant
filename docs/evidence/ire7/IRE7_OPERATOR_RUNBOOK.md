# IRE-7: native ToDate re-test, operator runbook (manual Windows run)

Status: package **issued 2026-12-01, not run**. IRE-7 is accepted only after the collected native evidence has been
sealed and validated by AQ. Package record: [ISSUED.json](ISSUED.json). Spec: [package_spec.json](package_spec.json).
General package rules: [WINDOWS_TEST_PACKAGE.md](../../architecture/WINDOWS_TEST_PACKAGE.md).

## What the run answers

When the Strategy Tester is given `ToDate=2026.07.31` (a Friday), does it test that day (inclusive) or stop before
it (exclusive)? This is A1-F21 and the "EA-LAB ToDate re-test" of the IRE design §6. The research EA writes the
first and last tick times into `run.json`, and AQ reads the answer from there.

## Package

| Item | Value |
|---|---|
| File | `techi-package-ire7-s01-todate-001.zip`, SHA-256 `9d19c858ed130577becdec85af16308701c67e10de0c36fec2a02b3ed5151272` |
| Location | TECHI dev build machine: `~/TECHI-Dev/lab/ire7/`, next to it the `.sha256` file. It is not in Git: it holds an EX5 |
| EX5 | `TechiScalpResearchEA.ex5`, SHA-256 `0193e58c64d47d39f76db03dd8a868168a70887ced799e99e8809a28938d8a9e` (R6.3 research build, source `883cfa0`, lab MetaEditor 6328; allow-list role `research`) |
| Strategy | S01 `TX-XAU-M1-S01-MOM`, cost scenario LIVE_PARITY (commission 7.0 / lot round turn), risk 0.25 % |
| Tester | XAUUSD M1, every tick based on real ticks, 2026.05.11 → 2026.07.31, deposit 20494.5 USD, leverage 1:500, delay 400 ms, no optimization / forward / cloud / remote agents / visual |
| EA evaluation window | 2026-07-01 00:00 → 2026-08-01 00:00 server time. Warm-up runs from 2026-05-11 inside the tester window |
| Data | ICMarketsSC-Demo broker history (authorized development data; seen OOS segment, M-13). Everything, warm-up included, lies before **2026-08-10T00:00Z** |
| Nonce | one-time, in `package_manifest.json` |

## Exact Windows steps (PowerShell 5.1, Windows 10/11)

1. Copy the package to the Windows machine, for example `C:\TECHI\ire7\`. Check the SHA-256, unblock the file and
   extract it into its own folder:
   ```powershell
   cd C:\TECHI\ire7
   (Get-FileHash .\techi-package-ire7-s01-todate-001.zip -Algorithm SHA256).Hash
   # must be 9D19C858ED130577BECDEC85AF16308701C67E10DE0C36FEC2A02B3ED5151272
   Unblock-File .\techi-package-ire7-s01-todate-001.zip
   Expand-Archive .\techi-package-ire7-s01-todate-001.zip -DestinationPath .\package
   cd .\package
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -VerifyOnly
   ```
   Expected: `Package ire7-s01-todate-001: 6 files verified (SHA-256).` Any `REFUSED` line: stop and report it.
2. Use a **separate portable MT5 copy** (for example `C:\MT5-Research\`). Start it with
   `C:\MT5-Research\terminal64.exe /portable` and log in to the ICMarketsSC-Demo account with the **investor
   (read-only) password**. The research account is not approved yet (OD-22 / D-A5-04 OPEN). Do not run a DEMO
   execution test on this laptop at the same time (M-17).
3. Open File → Open Data Folder (with `/portable` it is `C:\MT5-Research\`). Copy the files exactly:
   ```powershell
   $D = 'C:\MT5-Research'
   New-Item -ItemType Directory -Force "$D\MQL5\Experts\TechiScalpResearch", "$D\MQL5\Files\techi_research" | Out-Null
   Copy-Item .\expert\TechiScalpResearchEA.ex5 "$D\MQL5\Experts\TechiScalpResearch\TechiScalpResearchEA.ex5"
   Copy-Item .\techi_ire7-s01-todate-001.set "$D\MQL5\Profiles\Tester\techi_ire7-s01-todate-001.set"
   Copy-Item .\files\news.json "$D\MQL5\Files\techi_research\news.json"
   ```
   If R6.3 is already installed, the same EX5 (same SHA-256) may stay. Never use a different EX5.
4. Close the terminal completely. Start the test only with the package configuration:
   ```powershell
   & 'C:\MT5-Research\terminal64.exe' /portable /config:"C:\TECHI\ire7\package\tester.ini"
   ```
   - The tester starts by itself.
   - Change no setting: no optimization, no MQL5 Cloud, no remote agents, no input edits.
   - Wait for the end of the test, which can take a long time with real ticks.
   - The report `C:\MT5-Research\reports\techi_ire7-s01-todate-001.htm` must exist afterwards.
5. Run the collector:
   ```powershell
   cd C:\TECHI\ire7\package
   powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir 'C:\MT5-Research' -OutDir 'C:\TECHI\ire7'
   ```
   - If the tester agents are not under `%APPDATA%\MetaQuotes\Tester` or `C:\MT5-Research\Tester`, add
     `-TesterRoot '<folder>'`.
   - If several research runs exist, add `-RunId '<run folder name>'`.
   - Expected: `Evidence written: C:\TECHI\ire7\techi-evidence-ire7-s01-todate-001.zip`. A `MISSING:` line lists
     what was not found. Do not add or edit files by hand.

## Returning the evidence to TECHI Quant

1. Copy `techi-evidence-ire7-s01-todate-001.zip` unchanged to the TECHI dev build machine, into `~/TECHI-Dev/lab/ire7/`
   (USB stick or the operator's usual private transfer; never a public share). Send the console output of steps 1
   and 5 with it.
2. AQ seals and validates it:
   ```sh
   uv run python -m maq_api.research.windows_package seal ~/TECHI-Dev/lab/ire7/techi-evidence-ire7-s01-todate-001.zip \
     --package ~/TECHI-Dev/lab/ire7/techi-package-ire7-s01-todate-001.zip \
     --allowlist config/research/ex5_allowlist.json --out-dir ~/TECHI-Dev/lab/ire7/sealed
   ```

## Expected results and acceptance criteria

**Evidence valid (all required):**
- **The seal succeeds:**
  - every required item is captured;
  - the installed EX5 matches `0193e58c…`;
  - the terminal build is recorded (the W8 runs used 6328; a LiveUpdate build is recorded as found);
  - history fingerprints are present.
- **Nothing is refused:**
  - no tampering, no other nonce, no credential marker;
  - `holdout_boundary_reached` is false;
  - every tick, deal and trade time is before 2026-08-10.
- **Trades:** `trades.csv` has at least one trade (S01 traded in July in W8), so eligibility is `native_reference`.
  Zero trades is still recorded, as `not_eligible: no_trades`.

**IRE-7 verdict**, from `run.json` `last_tick_utc`. The server runs at GMT+3 in summer, and Friday closes about
23:55 server = 20:55 UTC:
- `last_tick_utc` on **2026-07-31** (about 20:5x UTC): **ToDate is inclusive**.
- `last_tick_utc` on **2026-07-30**: **ToDate is exclusive**.
- Anything else: **inconclusive**. It is recorded as found, and nothing is assumed.

`first_tick_utc` and `first_m1_bar_utc` show where the tester and the EA warm-up start relative to `FromDate`
2026.05.11; they are recorded as well.

**What it does not prove:**
- no strategy qualification, no profitability statement;
- no promotion, PAPER or DEMO permission;
- it is not a byte-identical S01 July comparison (IRE-6): the window is not the W8 window.

**Recording:** the sealed bundle's evidence id, the verdict and the build go into PHASE_REGISTRY IRE-7 and AQ #21.
IRE-7 stays "prepared" until then.
