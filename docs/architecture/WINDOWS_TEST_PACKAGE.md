# Manual Windows research package `techi-windows-test-package/1` (IRE-4)

Status: implemented on `techi/development` (2026-12-01). The operator performs the Windows acceptance by hand.
The first native run (IRE-7 attempt 1) ran, but its evidence was incomplete. Package revision 2 fixes the two causes
(see [Package revisions](#package-revisions)).

- **Code:** `maq_api.research.windows_package` and the collector `maq_api/research/windows/Collect-TechiEvidence.ps1`
  (PowerShell 5.1).
- **Tests:** `packages/maq-api/tests/test_research_windows_package.py` (synthetic fixtures only).
- **Design:** [INTEGRATED_RESEARCH_ENGINE.md §5](INTEGRATED_RESEARCH_ENGINE.md#5-manual-windows-test-package-and-evidence-import).
- **Output contract:** [RESEARCH_EVIDENCE_FORMAT.md](RESEARCH_EVIDENCE_FORMAT.md) (`techi-research-evidence/1`, accepted
  at `98803d3`, unchanged).

## Flow

1. **Build (AQ, host):** `python -m maq_api.research.windows_package build --spec spec.json --ex5 X.ex5
   --allowlist config/research/ex5_allowlist.json [--data-file news.json] --out package.zip`. `--allowlist` accepts
   role `research` only; `--allow-ex5 <sha256>` adds a single hash, for tests. AQ records the package sha256 and its nonce as
   issued.
2. **Check (AQ or anyone):** `... check package.zip --allow-ex5 <sha256>` prints `PASS` or a refusal code.
3. **Run (operator, Windows, manual):** the steps below.
4. **Collect (operator, Windows):** `Collect-TechiEvidence.ps1` writes `techi-evidence-<package id>.zip`
   (`techi-windows-evidence-collection/1`).
5. **Seal (AQ, host):** `... seal techi-evidence-<id>.zip --package package.zip --allow-ex5 <sha256> --out-dir DIR`
   writes `DIR/<evidence_id>.zip`. That file is a `techi-research-evidence/1` bundle, source `mt5_native_tester`,
   validated by `evidence.validate` before it is written.
6. **Import (A4, not built):** the importer validates the bundle again and records it. It refuses a nonce that was
   already used.

All three host commands exit 3 on a refusal and print the code. They use no network and no database.

## The package

| Entry | Content |
|---|---|
| `tester.ini` | Generated from the spec (ASCII, CRLF). See the rules below |
| `techi_<id>.set` | The EA inputs, as MT5 saves a preset (UTF-16LE with a BOM, CRLF). Plain values only, never optimization ranges |
| `expert/<name>.ex5` | The allow-listed EX5. The compile of record comes from IRE-3 |
| `files/<name>` | Optional EA data files (`.json`, `.csv`, `.txt`), each bound by sha256 in the spec, installed under `MQL5\Files\techi_research\` |
| `Collect-TechiEvidence.ps1` | The collector of the package revision, pinned by SHA-256 (`RELEASED_COLLECTORS`) |
| `README.txt` | The short version of the operator steps |
| `package_manifest.json` | Package id, one-time nonce, creation time, hold-out boundary, the full spec, the EX5 sha256, sha256 / size / install path of every file, the expected evidence and the operator checklist |
| `SHA256SUMS` | sha256 of every other entry |

**Tester `.ini` rules:**
- sections `[Tester]` and `[Experts]` only; never `[Common]`, so no login, password or server reaches the terminal;
- `UseLocal=1`, `UseRemote=0`, `UseCloud=0`, `Optimization=0`, `ForwardMode=0`, `AllowLiveTrading=0`,
  `AllowDllImport=0`, `Visual=0`;
- `Report=reports\techi_<id>`, relative to the terminal data folder (with `/portable`, the terminal folder). The
  tester does not create the `reports` folder: when it is missing, no report is written;
- `ReplaceReport=1`; `ShutdownTerminal=1` from revision 2 (MT5 closes after the test and the report; revision 1:
  `0`).

**The spec (`PackageSpec`)** is closed: unknown fields are refused, and no field holds a command or a free path.
- **Instrument and timing:** the expert path, symbol, period and model (0, 1, 2 or 4).
- **Account settings:** dates, deposit (the tester ran `Deposit=20494.5` as 20 494.00, IRE-7), currency, leverage
  and the tester delay
  (`execution_delay_ms` → `ExecutionMode`, 0 = no delay).
- **Inputs:** names and values are checked, and names that look like credentials are refused.
- **Data files:** each one is bound by its sha256.
- **References:** the strategy version, cost model and optional job spec sha256.
- **Data:** the authorization (`synthetic` or `authorized_dev`) and its reference.

**`check_package` refuses:**
- **Generated files that differ:** it re-generates every file from the spec and refuses any difference, even when
  the manifest hashes were recomputed. The collector must be the released one of the package revision;
- **EX5 problems:** an EX5 outside the allow-list or one that differs from the manifest;
- **Data problems:** a data file that differs from its spec sha256, or a `ToDate` reaching the hold-out;
- **ZIP problems:** extra, missing, unsafe or backslash entries, forbidden file names, credential markers, and size or
  compression limits.

## Package revisions

Every generated file is frozen per revision, so an issued package stays verifiable after the code changes. The
collector is pinned by SHA-256 per revision. A collector change needs a new revision: `build` refuses otherwise
(`collector_changed`).

| Revision | Built | Differences |
|---|---|---|
| 1 | no longer (`old_revision`); still checked and sealed | IRE-4 layout, collector `abca50dd…`, `ShutdownTerminal=0`. Package `ire7-s01-todate-001` |
| 2 | current | **IRE-7 attempt 1 fixes:** `ShutdownTerminal=1`; the README creates `<data>\reports` and runs `-Preflight`. The collector `4070c51c…` refuses to collect or preflight while `terminal64.exe` of the data folder or a `metatester64.exe` runs. It reads every file read-only with shared access (a log MT5 still holds is read), and it notes why a report is missing |

## Hold-out (2026-08-10T00:00Z)

- **`ToDate` limit:** `ToDate` is a server-time date. IRE-7 (2026-12-01; client build 6328, agent 6230) established
  that it is **exclusive**: the tester runs `[FromDate 00:00, ToDate 00:00)` server time. Server offsets lie between
  −12 h and +14 h. The margin rule below is kept unchanged. The package therefore needs
  `ToDate + 1 day + 12 h ≤ boundary`, so the latest allowed `ToDate` is **2026-08-08**.
- **Warm-up and result windows:** the seal refuses the evidence if any of these is on or after the boundary:
  - `run.json` `first_m1_bar_utc` (warm-up start), `first_tick_utc` or `last_tick_utc`;
  - any deal `time_utc`;
  - any trade entry or exit time.

  It also refuses `holdout_boundary_reached: true`, and a `run.json` without `last_tick_utc` (an unproven window).
- **Recorded window:** the sealed dataset window runs from `FromDate` 00:00Z to (`ToDate` + 1 day) 00:00Z.

## Operator steps (manual; Windows 10/11, PowerShell 5.1)

1. Copy `package.zip` to the Windows machine. Unblock it before extracting: Properties → Unblock. Extract it into
   its own folder.
2. Verify the package. It refuses on any changed file:
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -VerifyOnly`
3. Use a **separate portable MT5 copy** (`terminal64.exe /portable`), logged in to a DEMO account with the **investor
   (read-only) password**. The research account is not approved yet (OD-22 / D-A5-04 OPEN). Do not run it at the
   same time as a DEMO execution run on the same laptop (M-17). Close it.
4. Under the data folder (File → Open Data Folder), **create the folder `reports`** and install exactly the files in
   `README.txt` / `package_manifest.json`:
   - the EX5 to `MQL5\Experts\<expert_path>`;
   - the preset to `MQL5\Profiles\Tester\techi_<id>.set`;
   - the data files to `MQL5\Files\techi_research\`.
5. Run the preflight with MT5 closed. It is read-only and refuses when MT5 runs, `reports` is missing, a report of
   the package already exists, or an installed file differs:
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir "<data
   folder>" -Preflight`.
6. Start the test only with the package configuration:
   `terminal64.exe /portable /config:"<package folder>\tester.ini"`.
   - Change no tester setting.
   - Do not enable optimization, MQL5 Cloud or remote agents, and do not edit inputs.
   - Revision 2 closes MT5 when the test has finished and `reports\techi_<id>.htm` is written. On revision 1, close
     it by hand.
7. Run the collector after MT5 has closed (it refuses while MT5 or a tester agent runs). It reads the terminal
   folders and writes only the new ZIP:
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir "<data
   folder>" -OutDir "<output folder>"`.
   - Optional parameters: `-RunId <research run folder>`, and `-TesterRoot` (default `%APPDATA%\MetaQuotes\Tester`;
     `<data folder>\Tester` is searched too).
8. Read the printed `MISSING` line. Do not add, rename or edit files in the ZIP. Upload
   `techi-evidence-<id>.zip` unchanged.

## The collection (`techi-windows-evidence-collection/1`)

| Item | Source | Required |
|---|---|---|
| `run.json`, `deals.csv`, `ea_trades.csv` (the EA's `trades.csv`) | `<agent>\MQL5\Files\techi_research\<run id>\` | yes |
| `decisions.csv`, `equity.csv`, `equity_samples.csv` | the same folder | no |
| `report.htm` | `<data>\reports\techi_<id>.htm` (or `.html`) | yes |
| `journal.log` | the newest tester agent log that mentions the expert | yes |
| `tester.log` | the newest `<data>\Tester\logs` log that mentions the expert | no |
| `tester.ini`, `package_manifest.json` | the package | yes |
| `expert.set` | the package | no |
| terminal build | `build NNNN` in the agent log, else in the terminal log | yes |
| installed EX5 | sha256 of `MQL5\Experts\<expert_path>`, compared with the package | must match |
| installed preset | sha256 compared with the package | recorded |
| price history | name, size and sha256 of `bases\<server>\history\<symbol>\YYYY.hcc` and `ticks\<symbol>\YYYYMM.tkc` from the year before `FromDate` to `ToDate`. These are fingerprints only, never parsed | yes |

**How the collector behaves:**
- Every item has a status: `captured`, `missing`, `refused` (it holds a credential marker) or `too_large` (more than
  32 MiB). Only captured items are copied.
- `collection.json` lists the missing evidence. Nothing is invented, repaired or converted.
- The ZIP is written with `System.IO.Compression.ZipArchive` and forward-slash names. PowerShell 5.1's
  `Compress-Archive` writes backslashes, which are refused.
- **What it never does:**
  - no network call;
  - no starting or stopping programs (it only reads the process list to refuse while MT5 runs);
  - no reading of `common.ini`, `accounts.dat` or logins;
  - no change to the terminal, writing only the new ZIP (`CreateNew`).

**The seal refuses:**
- **Integrity:**
  - `tampered`: SHA256SUMS (checked line by line, in the collector's order: each entry exactly once, exact hash), an
    item hash, another package or nonce, a collector other than the package's, a
    `tester.ini` / manifest / preset that differs from the issued package, or a terminal build that differs from the
    journal;
  - `unexpected_files`: an item outside the evidence list.
- **Content:**
  - `forbidden_content`: credential markers, also in UTF-16 logs;
  - `unauthorized_data`: history of another symbol;
  - `holdout_refused`: anything on or after the boundary (see above).
- **Completeness:** `missing_evidence` lists every missing required item, the terminal build, the history or the EX5
  match.
- **ZIP:** backslash or unsafe names and forbidden files.

**How the bundle is built:**
- `trades.csv` maps the EA columns (`entry_utc`, `exit_utc`, `native_profit` / `native_commission` / `native_swap` /
  `native_net`, `sl`, `tp`, `exit_reason`). The EA does not report entry reason, itemized spread and slippage, or
  MFE / MAE, so those columns stay empty.
- `config_sha256` is the `tester.ini` sha256 and `tester_model` comes from `Model=`.
- The dataset sha256 covers the history fingerprints.
- Eligibility is `native_reference` and never equivalent to Docker evidence (IRE-5).
- Optional items stay in the collection ZIP: the IRE-5 native file list is fixed. The seal report lists them.

## Not in IRE-4

- the A4 importer (storage, nonce ledger, trial counting) and the dashboard download / upload;
- any Windows or MT5 run;
- the EX5 compile (IRE-3, accepted under the revised criterion: identity and provenance, not binary reproducibility);
- `techi-demo-acceptance-package/1` (B1 / B2);
- a bundle signing key (design §7).
