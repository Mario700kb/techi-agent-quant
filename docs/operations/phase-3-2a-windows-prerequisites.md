# Phase 3.2a Windows prerequisites: P4 (database backup + census) and P7 (host checks 0, 6, 7)

**Audience:** the operator, on the Windows machine that runs the TECHI dashboard API and the MT5
gateway (the Phase 3.1 single-host setup, D-19).

**What this is for.** Phase 3.2a cannot start until P4 and P7 are recorded
(PHASE_3_REVISED_ROADMAP §4). Nothing here installs software, changes the database, logs in or
out of anything, calls a paid AI provider or touches MT5 orders.

**Sources.** P4 comes from CLOUD_DATABASE_MIGRATION §2 and §4 and DATABASE_DESIGN §2.1.
P7 is copied verbatim from IMPLEMENTATION_PLAN §0.2; if the two ever differ, §0.2 wins.

---

## P4 — Consistent SQLite backup and read-only census

### Rules

- The live database is **only ever opened read-only** (`mode=ro`). The census runs on the
  **backup copy**, never on the live file.
- Do **not** run `maq-api db upgrade`, `maq-api ingest`, fixtures or any migration.
- The backup stays on this Windows machine, outside the repository. Do not email it, upload it
  to a cloud service or commit it. It is moved to the Mac only later, for the local rehearsal
  (T-MIG-05), over a private channel.
- The MT5 gateway may keep running: it never touches the dashboard database.

### Step 1 — Find the database

Open a new PowerShell window as the Windows user that runs the API, in the checkout that
`Start-TechiDashboard.ps1` runs from (the script does `Set-Location` to its repository).

```powershell
$repo = "C:\path\to\techi-agent-quant"      # <- your checkout
Set-Location $repo
$url = $env:MAQ_API_DATABASE_URL
if (-not $url) { $url = [Environment]::GetEnvironmentVariable("MAQ_API_DATABASE_URL", "User") }
if ($url) { "MAQ_API_DATABASE_URL is set: " + ($url -replace '//[^@/]*@', '//***@') } else { "unset: default SQLite at $repo\logs\techi_dashboard.db" }
```

- **Unset** (the default, `docs/operations/dashboard.md`): the database is
  `<checkout>\logs\techi_dashboard.db`. Continue.
- **`sqlite:///…`**: use that path in step 4.
- **`postgresql…`**: **stop here** and report it. This procedure covers SQLite only.

### Step 2 — Stop the dashboard API (writers off)

`Start-TechiDashboard.ps1` runs the API either in the same window (`-Built`: press **Ctrl+C**)
or in a separate "maq-api" window (close that window). Then confirm nothing listens on port 8000:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
# no output = the API is stopped
```

### Step 3 — Read-only inventory (no changes)

```powershell
Get-ChildItem -Force "$repo\logs" | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
Get-FileHash -Algorithm SHA256 "$repo\logs\techi_dashboard.db", "$repo\logs\events.db" -ErrorAction SilentlyContinue
```

Note whether `techi_dashboard.db-wal` / `-shm` exist. That is normal for SQLite in WAL mode;
the backup in step 4 folds the WAL content into the copy.

### Step 4 — Consistent backup (SQLite online-backup API, source opened read-only)

```powershell
$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$out = Join-Path $env:USERPROFILE "techi-backups\p4-$stamp"
$db  = "$repo\logs\techi_dashboard.db"          # or the path from step 1
$py = @'
import hashlib, json, pathlib, sqlite3, sys
from datetime import datetime, timezone
src = pathlib.Path(sys.argv[1]).resolve()
out = pathlib.Path(sys.argv[2]).resolve(); out.mkdir(parents=True, exist_ok=False)
dst = out / "techi_dashboard.backup.db"
s = sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)      # read-only: never writes the live DB
d = sqlite3.connect(dst)
s.backup(d)                                                    # consistent copy incl. WAL content
d.execute("PRAGMA journal_mode=DELETE")                        # the COPY becomes one self-contained file
d.close(); s.close()
c = sqlite3.connect(dst.as_uri() + "?mode=ro", uri=True)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
manifest = {
    "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "source": str(src), "source_sha256": sha(src),
    "source_wal_present": src.with_name(src.name + "-wal").exists(),
    "backup": str(dst), "backup_sha256": sha(dst), "backup_bytes": dst.stat().st_size,
    "alembic_revision": [r[0] for r in c.execute("SELECT version_num FROM alembic_version")],
    "integrity_check": [r[0] for r in c.execute("PRAGMA integrity_check")],
    "foreign_key_violations": len(c.execute("PRAGMA foreign_key_check").fetchall()),
}
(out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps(manifest, indent=2))
'@
$file = Join-Path $env:TEMP "techi_p4_backup.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file $db $out; Remove-Item $file
```

Expected:
- `integrity_check` is `["ok"]`, `foreign_key_violations` is `0`, and a revision such as `["0003"]`.
- `source_sha256` **equals** the hash from step 3, which proves the live database content was
  not changed.

Opening a WAL-mode database read-only may create empty `-wal`/`-shm` companion files next to
it. That is normal SQLite behaviour and does not change the database.

Tested on 2026-11-14 against copies: a revision-0001 database, and a WAL-mode database with
pages not yet checkpointed into the main file. Both gave identical source hashes before and after, and the
second copy contained the WAL rows. If opening the source fails (for example a leftover `-wal` without `-shm`), **stop
and report the message**. Do not retry with `immutable=1`: that ignores the WAL and gives an
inconsistent copy.

### Step 5 — Census on the copy (counts and categories only, no row content)

```powershell
$py = @'
import json, pathlib, sqlite3, sys
db = pathlib.Path(sys.argv[1]).resolve()
c = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
cols = {t: [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')] for t in tables}
def q(sql): return [list(r) for r in c.execute(sql)]
census = {"alembic_revision": q("SELECT version_num FROM alembic_version"), "tables": {}}
for t in tables:
    info = {"rows": q(f'SELECT COUNT(*) FROM "{t}"')[0][0]}
    for tc in ("started_at", "created_at", "ts"):
        if tc in cols[t]:
            info[f"{tc}_min_max"] = q(f'SELECT MIN("{tc}"), MAX("{tc}") FROM "{t}"')[0]; break
    census["tables"][t] = info
def group(table, wanted):
    if table not in cols: return f"table {table} not present at this revision"
    present = [w for w in wanted if w in cols[table]]
    if not present: return "none of the grouping columns present"
    sel = ", ".join(f'COALESCE(CAST("{p}" AS TEXT), \'NULL\') AS "{p}"' for p in present)
    rows = q(f'SELECT {sel}, COUNT(*) FROM "{table}" GROUP BY {", ".join(str(i+1) for i in range(len(present)))} ORDER BY COUNT(*) DESC')
    return {"columns": present + ["n"], "rows": rows}
census["analysis_runs_by_provenance"] = group("analysis_runs", ["source", "data_origin", "data_source", "mode", "simulated"])
census["analysis_requests_by_mode"]  = group("analysis_requests", ["mode", "data_source"])
census["market_snapshots_by_source"] = group("market_snapshots", ["source", "data_origin"])
census["broker_status_by_venue"]     = group("broker_status", ["venue"])
out = db.with_name("census.json"); out.write_text(json.dumps(census, indent=2), encoding="utf-8")
print(json.dumps(census, indent=2))
'@
$file = Join-Path $env:TEMP "techi_p4_census.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file (Join-Path $out "techi_dashboard.backup.db"); Remove-Item $file
```

The grouping columns are the ones that the engine-backfill rules use (DATABASE_DESIGN §2.1).
The script checks which columns exist, because `mode` and `data_source` only exist from
revision 0002 and `simulated` from 0003.

### Step 6 — Restart and report

- Restart the dashboard as usual (`Start-TechiDashboard.ps1`). Data written after the backup
  is not in the copy, which is fine for the rehearsal. The real cutover takes a fresh backup
  (CLOUD_DATABASE_MIGRATION §5.5).
- Send back **`manifest.json` and `census.json`** from `%USERPROFILE%\techi-backups\p4-<stamp>\`.
  They contain counts, categories, revision, hashes and paths, but no analysis content and no
  secret. **Do not send the `.db` file** at this stage.

**P4 passes when:** the manifest shows `integrity_check = ["ok"]` and 0 foreign-key
violations, and the census is attached to the Phase 3.2a record.

---

## P7 — Windows host checks 0, 6 and 7 (verbatim from IMPLEMENTATION_PLAN §0.2)

Rules: no paid inference, no login or logout, no change to or copy of existing
authentication files, no change to the default CLI profiles. Never run bare `claude`,
`claude -p`, `codex` (interactive) or `codex exec <prompt>`: those start sessions or
inference. Each check states what it proves and what it does not. Record the full output
(redact anything that looks like a token) in the Phase 3.2a report (it feeds ADR-0015, renumbered from the planned 0014 by Phase 3.1B).

Run everything in a new PowerShell window, as **the same Windows user that runs the API**.

**Check 0 — context**
```powershell
whoami
Get-Command codex, claude -All -ErrorAction SilentlyContinue | Format-Table Name, CommandType, Source -AutoSize
```
Proves which files `codex` and `claude` resolve to (`.exe`, `.cmd` or `.ps1`), which decides
the D-21 executable strategy.

**Check 6 — argument arrays without a shell**
```powershell
$py = @'
import shutil, subprocess
for name in ("codex", "claude"):
    path = shutil.which(name)
    print(name, "->", path)
    if path:
        r = subprocess.run([path, "--version"], capture_output=True, text=True,
                           shell=False, stdin=subprocess.DEVNULL, timeout=30)
        print("  exit", r.returncode, "|", (r.stdout or r.stderr).strip()[:80])
'@
$file = Join-Path $env:TEMP "techi_argv_check.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file; Remove-Item $file
```
If the resolved path is a `.cmd`, also run `Get-Content <path>` to see the shim's target (a
`node.exe` script or a native binary). That decides whether D-21 runs the target directly.

**Check 7 — process-tree termination on timeout** (harmless: uses `ping` against loopback)
```powershell
$py = @'
import subprocess, time
def pings():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PING.EXE", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return out.upper().count("PING.EXE")
base = pings()
t = time.monotonic()
try:
    subprocess.run("ping -n 20 127.0.0.1", shell=True, capture_output=True, text=True, timeout=3)
except subprocess.TimeoutExpired:
    pass
print(f"A shell=True + run(timeout=3): returned after {time.monotonic() - t:.1f}s, leftover ping: {pings() - base}")
t = time.monotonic()
p = subprocess.Popen(["cmd.exe", "/c", "ping", "-n", "20", "127.0.0.1"], stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
try:
    p.communicate(timeout=3)
except subprocess.TimeoutExpired:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.communicate()
print(f"B Popen + taskkill /T /F:     returned after {time.monotonic() - t:.1f}s, leftover ping: {pings() - base}")
'@
$file = Join-Path $env:TEMP "techi_kill_check.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file; Remove-Item $file
```
Expected if the D-21 analysis is right: **A** returns after about 19 s, not 3 s, which means
the timeout was not enforced. **B** returns after about 3 s with no leftover `ping.exe`.

### What to send back for P7

- The full output of checks 0, 6 and 7, with anything that looks like a token redacted.
- For check 6: if a path is a `.cmd`, also the `Get-Content` output of that shim.
- Do **not** run checks 1–5 or 8 for P7. They are separate (sign-in status, CLI profile
  relocation, model flags, MT5 metadata), and check 8 attaches to the running DEMO terminal.

**P7 passes when** the outputs of checks 0, 6 and 7 are recorded. "Passes" means *recorded*,
not "the result was good": check 7 is expected to show variant A **not** enforcing the
timeout. That is the defect that D-21 fixes.

---

## Recorded results (operator-reported, 2026-11-14)

Both prerequisites are recorded as **PASS**; details are in
[PHASE_3_1B_CLOSURE_REPORT §3–4](../phase-3/PHASE_3_1B_CLOSURE_REPORT.md) (D-46, D-47).

- **P4:**
  - Backup `%USERPROFILE%\techi-backups\p4-20261114T233202Z\techi_dashboard.backup.db`.
  - Integrity `ok`, 0 FK violations, revision `0003`, source hash unchanged.
  - The backup had an empty WAL companion; it is checked at the rehearsal.
- **P7:**
  - Check 7: A 19.2 s, B 3.2 s, no leftover process (D-21 reproduced).
  - Codex runs via `codex.CMD`, Claude via `claude.EXE`.
  - The `codex.cmd` shim content was captured on 2026-11-15 (Phase 3.2a / M0.2, below).

These procedures stay as written for future re-runs, for example the fresh backup at cutover.

---

## M0.2 — Read-only inspection of the `codex.cmd` shim (Phase 3.2a / M0)

**Status: PASS (evidence collected, 2026-11-15).** The evidence below was **supplied by the
operator** from the Windows host. It was not inspected from the Mac. It can be reviewed
independently through the hash and the supplied content (next subsection).

### Recorded evidence (operator-supplied)

| Item | Value |
|---|---|
| File | `codex.cmd` (npm global shim; `codex.CMD` is the file Python resolves through `PATHEXT`) |
| Size | 341 bytes |
| SHA-256 | `C54DB6755E710C39703F7C37512F9E35ED41042D8080558D2B84B8D2694323C3` |
| Codex CLI | 0.169.0 (`--version`, exit 0, `shell=False`; recorded 2026-11-14) |

Content as supplied (CRLF line endings in the file):

```bat
@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@openai\codex\bin\codex.js" %*
```

### Independent review (done on the Mac, read-only)

1. **Transcription matches the hash.** The supplied text saved with CRLF line endings and a
   trailing CRLF is exactly **341 bytes** and has SHA-256 `C54DB675…2694323C3`. The supplied
   content is therefore byte-identical to the file the operator hashed. This proves the
   transcription, not the state of the host.
2. **It is a standard npm shim.** The content is byte-for-byte the template of npm's
   `cmd-shim` generator **before** commit `1c2f94cc1` (2026-06-19, "Fixed an issue with files
   named node.js on Windows", released in `cmd-shim` v9.0.2), with no extra arguments. That is
   why there are two spaces before the script path. The unusual
   `endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & …` line is the generator's
   documented trick to avoid the "Terminate batch job (Y/N)?" prompt (npm/cli#969). It is not
   a modification.
3. **Older layout, with a weakness.** In this layout, `SET PATHEXT=…` (which removes `.JS`) runs
   inside `SETLOCAL`. The final line is expanded first, then `endLocal` restores the original
   environment, and only then is `node` resolved. When no `node.exe` sits next to the shim,
   `node` is therefore looked up with `.JS` still in `PATHEXT`. cmd searches the **current
   directory first**, so a file named `node.js` there (or earlier on `PATH`) could be run by
   Windows Script Host instead of Node. This is our reading of the batch semantics and of the
   upstream fix; it was not tested on Windows. Whether a `node.exe` sits next to the shim on the
   host is **unknown**.
4. **Launch chain (upstream source).** `codex-cli/bin/codex.js` at tag `rust-v0.169.0`, in
   `openai/codex`, resolves a native binary
   `…\vendor\x86_64-pc-windows-msvc\bin\codex.exe` from the platform package
   `@openai/codex-win32-x64`. **On Windows it spawns that binary as a child**, with inherited
   stdio and the full parent environment plus `CODEX_MANAGED_*` markers. On POSIX it replaces
   itself with `execve` instead.
   - The Windows tree is therefore `cmd.exe → node.exe → codex.exe`.
   - Killing `cmd.exe` or `node.exe` alone leaves `codex.exe` running, which is the D-21 root
     cause.
   - That the installed npm package matches the GitHub tag was **not** verified.
5. **Arguments.** `%*` forwards the raw command line through cmd parsing, so cmd
   metacharacters and `%VAR%` expansion apply to every argument (the "BatBadBut" class).
6. **No credentials** are visible in the supplied content. It contains only relative path
   logic (`%dp0%`).
7. **What this does not prove:** a `--version` exit 0 is not evidence of sign-in, model
   access, real inference, timeout enforcement or cancellation.

Consequences for M2 are in [ADR-0015 §11–13](../adr/0015-local-security-foundation.md).

### The command that was used

It is kept for re-runs, for example after a Codex update changes the shim. It is read-only:
it never runs Codex, node or the shim, writes nothing, prints no environment variable (the
profile path is shown as `%USERPROFILE%`) and opens no credential file. Run it in a normal
PowerShell window as the user that runs the API.

```powershell
try { if (-not $env:USERPROFILE) { throw 'no profile' }; $u = [regex]::Escape($env:USERPROFILE); $p = (Get-Command codex.cmd -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source; "RESOLVED: " + ($p -replace $u, '%USERPROFILE%'); "CANDIDATES: " + ((Get-Command codex -All -CommandType Application, ExternalScript -ErrorAction SilentlyContinue | ForEach-Object { $_.Source -replace $u, '%USERPROFILE%' }) -join ' | '); "SHA256: " + (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash; "BYTES: " + (Get-Item -LiteralPath $p).Length; "----- BEGIN SHIM -----"; (Get-Content -LiteralPath $p -Raw) -replace $u, '%USERPROFILE%'; "----- END SHIM -----" } catch { "STOPPED: codex.cmd was not found on PATH or could not be read (nothing was changed)" }
```

### M2 pre-check (not part of M0; run only once M2 is approved)

M2 will run Codex **without** the shim: an absolute `node.exe` plus the absolute `codex.js`, or
the native `codex.exe` directly (ADR-0015 §12). The runner needs these absolute paths and
hashes. The following command is read-only in the same way as the one above: it runs nothing
and prints no environment variable.

```powershell
try { if (-not $env:USERPROFILE) { throw 'no profile' }; $u = [regex]::Escape($env:USERPROFILE); $shim = (Get-Command codex.cmd -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source; $dir = Split-Path -Parent $shim; "NODE NEXT TO SHIM: " + (Test-Path -LiteralPath (Join-Path $dir 'node.exe')); $n = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1; if ($n) { "NODE ON PATH: " + ($n.Source -replace $u, '%USERPROFILE%') + "  SHA256: " + (Get-FileHash -LiteralPath $n.Source -Algorithm SHA256).Hash } else { "NODE ON PATH: none" }; $js = Join-Path $dir 'node_modules\@openai\codex\bin\codex.js'; if (Test-Path -LiteralPath $js) { "CODEX.JS SHA256: " + (Get-FileHash -LiteralPath $js -Algorithm SHA256).Hash } else { "CODEX.JS: missing" }; Get-ChildItem -LiteralPath (Join-Path $dir 'node_modules\@openai') -Recurse -Filter codex.exe -File -ErrorAction SilentlyContinue | ForEach-Object { "NATIVE: " + ($_.FullName -replace $u, '%USERPROFILE%') + "  BYTES: " + $_.Length + "  SHA256: " + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash } } catch { "STOPPED: nothing was changed" }
```

Its syntax has not been machine-validated (no PowerShell on the review machine). It is a
preparation for M2 only, and M2 is **not authorized**.

> **Update 2026-11-15 (D-48):** M2 is now authorized and implemented locally
> (`maq_core.process`). The pre-check above may be run; it changes nothing.

## M2 — Windows verification checklist (after M2; NOT yet performed)

The safe CLI runner (`packages/maq-core/src/maq_core/process/`) was developed and tested on
macOS. Its Windows code paths (Job Object via ctypes, suspended spawn + resume, `taskkill`
fallback, `.cmd` shim bypass modes A/B, the strict fallback allowlist) are **untested on Windows**.
Nothing below sends a prompt or makes a model call.

| # | Check | How | Pass when |
|---|---|---|---|
| W-1 | Windows CI | the `test` job on `windows-latest` runs `packages/maq-core/tests/test_process_runner.py` (its `TestWindows` class and the cross-platform tests) | 0 failures, 0 unexpected skips |
| W-2 | M2 pre-check | the read-only command above | output recorded (which of mode A / B applies) |
| W-3 | Resolution on the host | `uv run python -c "from maq_core.process import resolve_executable as r; [print(n, r(n).mode, r(n).program) for n in ('codex','claude')]"` | codex → `node_script` (A) or `vendor_binary` (B), **not** `cmd_fallback`; claude → `native` |
| W-4 | `--version` through the runner | `uv run python -c "from maq_core.process import *; e=resolve_executable('codex'); print(CliRunner('codex', e).run(PROBE_VERSION, timeout=30))"` (same for `claude`) | exit 0, `cleanup_ok=True` |
| W-5 | Check 7 with the new runner (D-21 regression) | a harmless double: a `.cmd` that starts `python -c "import time; time.sleep(60)"` as a grandchild, run with `timeout=3` | returns in < 8 s, `code='timeout'`, `cleanup_ok=True`, **0** leftover `python.exe` (Task Manager / `tasklist`) |
| W-6 | Environment | the double prints its environment | no `NODE_OPTIONS`, `MAQ_*` or provider key; `SystemRoot`, `ComSpec`, `PATHEXT` present |
| W-7 | Probes in the API | dashboard → Agents → *Probe* (free; `--version` + `codex login status` only) | readiness shown; no prompt sent |
| W-8 | Legacy loop dry run | `uv run python scripts/run_loop.py --max-cycles 1` **only if** the operator accepts that it calls the CLIs (paid inference is out of scope for 3.2a; skip otherwise) | — (not part of 3.2a) |

Record the outputs (paths may be redacted as `%USERPROFILE%`) in the implementation report.
Until W-1, W-3, W-4 and W-5 pass, **B7 is closed on POSIX only**.
