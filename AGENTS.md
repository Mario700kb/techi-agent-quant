# Repository Guidelines for AI agents

TECHI Agent Quant is the control plane of a gold (XAUUSD) research and trading system. Four API-based AI analysts
(Claude, GPT, Gemini, DeepSeek) analyse MT5 market data; their signals are fused by weighted voting with a quorum, and
the result drives **PAPER trading only**. Every broker write is locked in code. The Gold Bot repository holds the
MQL5 EAs (research EA, DEMO execution EA, TECHI Strategy EA). The original multi-agent "hedge fund loop"
(`scripts/run_loop.py`) is legacy and cannot send orders.

**Read before any task:**

| What | Where |
|---|---|
| Rules (locks, hold-out, releases, approvals, operator-only actions) | [docs/GOVERNANCE.md](docs/GOVERNANCE.md) |
| Current state of production and releases | [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md), [docs/RELEASE_STATUS.md](docs/RELEASE_STATUS.md) |
| Risks, incidents, the exact hold-out statement | [docs/SECURITY_AND_RISK.md](docs/SECURITY_AND_RISK.md) |
| Decisions (D-01 … D-60, OPEN A0 register OD-01 … OD-35) | [docs/phase-3/DECISIONS.md](docs/phase-3/DECISIONS.md) |
| Roadmap, pending work, critical path | [docs/roadmap/README.md](docs/roadmap/README.md), [docs/PENDING.md](docs/PENDING.md), [docs/roadmap/CRITICAL_PATH.md](docs/roadmap/CRITICAL_PATH.md) |
| Architecture | `docs/architecture/` (AS-IS, TO-BE, integration map, integrated research engine; Windows research lab kept as history), `docs/adr/` |
| Technical detail per subsystem | [CLAUDE.md](CLAUDE.md) |
| Documentation and evidence index | `docs/evidence/` |

Restricted evidence (infrastructure detail, production dumps) stays local under `work/` and is cited by path only,
never copied into Git.

## Safety rules (never weaken)

- **Execution is locked.** `BROKER_WRITES_LOCKED = True`, `MANUAL_DEMO_WRITES_ENABLED = False`,
  `AUTO_DEMO_WRITES_ENABLED = False` are `Final` code constants in `maq_core.safety` (verified at runtime 2026-11-28).
  Never flip a constant, never add a write path around `require_broker_write`, and keep
  `tests/test_execution_lockdown.py` passing without the `simulated_broker_writes` fixture.
- **REAL trading is prohibited.** Never enter, store, request or use a REAL account or credential. Autonomous DEMO is
  locked. PAPER behaviour does not change without explicit approval.
- **`WriteOrigin.AI` never writes**, PAPER included. No production module may construct an `operator_ticket` origin.
- **Protected hold-out:** until the OD-06 A boundary is implemented in code, treat all XAUUSD data **on or after 2026-08-10T00:00Z** as
  protected. Do not open, print, sample or analyse it (`work/ic-evidence/`, post-boundary exports, price rows of the
  PAPER ledger). Never write "HOLD-OUT: UNTOUCHED"; use the exact statement in `docs/SECURITY_AND_RISK.md` §4.
- **N is never reset.** Never delete a trial, a FAIL, a lifecycle event, an approval or an audit row. Append-only
  tables stay append-only.
- **No martingale, grid, averaging down or loss-recovery sizing.** Lot size comes from the risk budget
  (`use_risk_sizing: true`); an LLM-proposed volume may only shrink it; never switch on `use_signal_volume`.
- Keep `enforcement.enabled: true` in `config/risk_config.yaml`. Never raise a hard limit in `limits.py`, a gate or a
  call limit to make something pass.
- Act on `decision_signal(fused)`, never on `fused["representative_signal"]`.
- Only `fresh` quotes are prices (`services.freshness.classify`); simulated or fixture runs never count in provider
  statistics, costs or evidence (`AnalysisRun.simulated`).
- The MT5 gateway is DEMO-only and never bound publicly; keep its write routes refused and never serve the login.
- Keep `TradingAgent._validate_decision` strict: only the researched symbol and direction may be executed or modified.
- Never resend an order whose `order_send` returned no answer; look it up (`find_order`).
- New orders in new code go through `OrderManager` (persisted before sending), sized by `RiskKernel` (stop loss
  required, no rounding up to the minimum lot, mandate for real money).
- Paid AI calls need the server ceiling, the panel switch and a per-run confirmation; one call per agent, no retries
  (ADR-0011, ADR-0018). The research generator runs paid calls only from the host command with
  `--confirm-paid-call`.
- Every API route is classified in `maq_api.permissions`; non-GET routes need Origin + CSRF and an entry in
  `ALLOWED_WRITE_ROUTES`. CLI agents run only through `maq_core.process.CliRunner` (no shell).

## Forbidden actions (unless the operator approves the exact action in writing)

- Deploying, restarting, migrating or writing to the production database; running schema downgrades.
- Any change on the production VM beyond read-only checks: packages, services, host privileges, firewall, remote-access tools.
- Touching the Windows PC, MT5 terminals, EA installations or DEMO authorizations.
- Changing GitHub settings, apps, deploy keys, branch protection, billing or visibility.
- Rotating, creating or revoking credentials (operator-only; see `docs/GOVERNANCE.md` §7).
- Reading the protected hold-out; tuning or evaluating strategies outside an authorised phase.
- Starting a campaign, a paid research call, a hold-out evaluation or a DEMO test.
- Pruning release images, rollback images, backups, bundles or `work/` evidence.
- Starting the next phase after a STOP.

## Secret handling

- Never print, log, copy or commit a secret: passwords, API keys, tokens, HMAC keys, TOTP seeds, KEK or backup-key
  material, private keys, host remote-access or remote-management credentials.
- Mask MT5 logins as `*****` + the last three digits (for example `*****361`), everywhere, including reports.
- Secrets come from `*_FILE` settings only; a bad file fails closed. Never fall back to environment variables in new
  code; never commit `.env`, `logs/` or `reports/`.
- On a host, list secret files by **name, owner and mode only**. Read environment files by key name only. Never read
  token unit files or credential directories.
- Redaction must handle multi-line values (an A0 incident leaked a TOML array). Pipe process listings and config dumps
  through a masking filter before they reach the session (A0 I-03, I-04).
- In Git documents write infrastructure at a safe level: no IP addresses, ports, host user names, secret file paths or
  token locations. Say "production VM" or "on-prem host" and cite restricted evidence by its `work/…` path.
- Run `gitleaks dir --redact=100` (or `gitleaks git --redact=100`) on new documents and diffs before handing them
  over. Synthetic test vectors need an exact-fingerprint waiver with a reason, not a blanket ignore.
- If a secret is exposed anyway: stop, report it as an incident with where it appeared, and recommend rotation to the
  operator. Do not rotate it yourself.

## Evidence discipline

- Every factual claim cites evidence: `path:line`, a commit hash, a report name, or a finding / decision id.
- Use the state vocabulary exactly: exists in source / built / tested / deployed / configured / operational / accepted
  / superseded / NOT VERIFIED. Never infer "accepted" from "implemented" or "deployed".
- What cannot be verified from existing evidence is written **NOT VERIFIED**.
- Memory notes and earlier chat are not evidence: cite them as *(memory only)* until a file or the operator confirms
  them.
- Decisions are OPEN until a written operator approval is cited (`docs/GOVERNANCE.md` §5). Never present a
  recommendation or a "GO" in a report as approved.
- Report contradictions between sources instead of silently picking one.
- Quote live-growing numbers (row counts, disk use) with their timestamp.

## Git workflow (permanent; operator direction 2026-11-30, replaces the 2026-11-28 task-branch workflow)

The repository has exactly **two branches**, locally and on GitHub. No other branch and no additional worktree exists.

| Branch | Holds | Who changes it |
|---|---|---|
| `main` | **Accepted releases only.** Each one is accepted by the operator and recorded in `CHANGELOG.md` / the release status document | Only by an operator-approved release integration; agents never change it |
| `techi/development` | The single development line. All work happens here | Direct, normal (non-force) commits and pushes |

Rules:

1. **Work directly on `techi/development`** in the permanent checkout (`~/TECHI-Dev/<repository>`).
2. **GitHub Issues separate tasks**, not branches. Reference the issue in each commit message, for example `(AQ #16)`.
3. **No new branch or worktree** without explicit operator approval. No pull requests. No force push, no history rewrite,
   no branch protection change.
4. **QA precedes phase acceptance.** Targeted QA (the minimum tests for the changed code) is the default.
   Independent QA, by a reviewer who did not author the change, is required only for critical or high-risk changes
   (see "Operator working rules"). Until QA passes, the issue says "awaiting QA".
5. **Operator approval still gates** phase acceptance, releases, deployments and production changes. A passing QA or CI
   run is not an approval. `main`, production and the trading locks are never changed by this workflow.
6. **Release candidates** that must be built from a commit other than the `techi/development` tip, such as the running
   production baseline, need explicit operator approval. They are built from that exact commit and preserved by a tag,
   never by a branch.
7. **History is preserved by tags.** Former branches live as `archive/*` tags (`docs/git/ARCHIVED_BRANCHES.md`). Tags are
   never moved or deleted. Deferred or unreviewed work is kept under `archive/task/*` or `archive/wip/*` until it is
   reviewed and integrated.
8. Deleting branches on GitHub remains an operator-only action (governance §7). Agents prepare the commands.

## Operator working rules (permanent; operator direction 2026-11-30)

- **Post-deployment observation:** five minutes is sufficient for routine releases. The operator reports later
  production issues.
- **QA:** targeted QA only, meaning the minimum tests for the changed code. Independent QA (a reviewer who did not
  author the change) is reserved for critical or high-risk changes: security, authentication, database behaviour or
  schema, trading locks, backup and restore, and the hold-out.
- **No repeats:** accepted tests and audits are not repeated.
- **CI (operator directions 2026-12-19 and 2026-12-20, AQ #15):** on GitHub Actions. `fast.yml` starts by itself for every push to
  `techi/development` and checks what the commits since the last green run can have broken; a newer push ends the older run. It is
  never a full regression. **Since 2026-12-23 (operator):** the full regression (`ci.yml` + `security.yml`, by hand) is no routine
  step. A small change of any class is released on targeted local tests plus the Fast run. The full regression is for large
  developments and for migrations, authentication, trading locks, broker writes and dependency changes.
  Python 3.13 is the primary version; 3.11 runs on request, after 7 days without a complete pass, and when
  dependencies changed. No pull-request trigger. `tools/release/local_ci.py` is the fallback. Release images are built locally.
  When the full regression is needed it runs **only on the final candidate commit**, and the record says which checks ran.
- **Risk-based change classes (OD-48, operator decision 2026-12-21, P0):** `delivery.py plan|qa` prints `risk_class` and its
  checks; the highest class of any changed file wins, and a path no rule names is C. The class picks the release procedure;
  `qa_level` still picks the tests.

  | Class | Paths | Before release |
  |---|---|---|
  | A: UI and presentation | `dashboard/*` except `api/client.ts`, `lib/auth.tsx`, `lib/webauthn.ts`, `pages/Security.tsx`, `package-lock.json` (C) and the API contract files `api/types.ts`, `api/serverMessages.json` (B) | Typecheck, related vitest, build, Playwright smoke; npm audit only when the dashboard manifest or lock changed; component-only deployment |
  | B: research, analytics, internal API | `research_engine/*`, research worker, `maq_api/research/*`, `factory/*`, `services/ai_*`, `services/research_*`, research and diagnostics routes, API contract files, Python tests, CI and release tooling; minus `CLASS_C_KEEP` | Targeted tests and the API contract test; the full suite only when a shared module changed (`db/*`, `app.py`, `settings*`, `routes/deps*`, `permissions.py`, `maq_core/safety*`); focused review only for research-integrity modules, the sandbox's isolation and the CI gates (`FOCUSED_REVIEW`); component-only deployment |
  | C: trading, risk, execution, database, authentication, locks, gateways, migrations, and everything CRITICAL not reclassified | Including `research/{spans,firewall,datasets,trial_ledger,qualification,jobs,protocols,confirmatory_spans,agents}.py`, `research/validation_*`, `factory/{holdout*,promotion*,lifecycle,generator,research_lab}.py`, `services/ai_{accounts,registry,profiles}.py`, `research_engine/{runner,broker}.py`, shared test fixtures and lock guard tests | Targeted tests; full `ci.yml` + `security.yml` and independent review only for large or critical changes (rule above, 2026-12-23); verified backup, rollback, written approval, window, 5-minute observation, lock checks |

  Every deployment of any class keeps the mandatory controls below (operator approval, backup, verified rollback image,
  trading locks). The hold-out rules and independent review of critical changes are unchanged.
- **Repository:** no new pull requests, no temporary branches or worktrees. Only `main` and
  `techi/development` exist. Before closing an obsolete or completed pull request, preserve all of its unique changes
  (archive tag).
- **Reports** are at most 150 words.
- **Mandatory controls stay in force:** security, backup before every deployment, a verified rollback image, and the
  trading locks (`BROKER_WRITES_LOCKED=True`, DEMO writes False, REAL and autonomous DEMO locked). Operator approval
  still gates releases, deployments and production changes.

## Feature freeze and finalization mode (permanent; operator direction 2026-12-04)

- **FEATURE FREEZE** (from v03.9.4, 2026-12-04): no new feature, engine, module, phase, test suite or documentation
  system. Allowed changes:
  - a fix for a defect that blocks a release or production operation, with its targeted test;
  - an operator-approved activation of an existing, prepared function (one reviewed constant or env change);
  - updates to the existing state records (PROJECT_STATE, PENDING, RELEASE_STATUS, DECISIONS, phase registry).
- **Lifted on 2026-12-19 (OD-46)** for five packages only: MT-1/CH-1, MD-1, MT-2, CH-2 and MT-3 of
  `docs/roadmap/NEXT_ROADMAP_2026-12.md`, as changed by OD-47 (two terminals only). Development, tests, review and release
  preparation; every deployment still needs its own approval. The freeze holds for everything else.
- **Opened on 2026-12-22 for development only** (operator, written): phase P1 of the audit roadmap of 2026-12-22, first
  P1-15 (critical alerts), P1-2 (agent access) and the Intraday diagnostics. A package that names its own OD still
  needs that decision; no deployment without its own approval.
- **Opened on 2026-12-28 for development only** (operator, written, OD-58): the global AI assistant
  (`docs/phase-3/AI_ASSISTANT.md`). Claude answers through the official
  program on the server with the operator's subscription (OD-59), never through paid API use; installed 2026-12-28, every
  further installation needs its own approval.
- **FINALIZATION MODE:** work means operating, verifying and recording what exists:
  - research campaigns from the dashboard;
  - registrations through the existing routes;
  - the prepared operator procedures (docs/phase-3/V0394_RC1_OPERATOR_PROCEDURES.md).
  Close completed and superseded tasks truthfully; do not open new phases.
- **Stay disabled:**
  - until an eligible candidate exists: MT5 candle recording and exploratory PAPER;
  - always: controlled DEMO, autonomous broker execution and REAL.
- `main` stays unchanged.

## Delivery workflow (permanent; operator direction 2026-11-30)

1. **Implement in DEV:** `dev/techi-dev up` (isolated PostgreSQL, simulated MT5 DEMO, paid AI ceiling off, dev-only
   secrets; FastAPI reload, Vite HMR at http://localhost:5173). Never point it at production data, credentials or a
   broker.
2. **Test the affected components:** `python3 tools/release/delivery.py qa --from <deployed ref> --to WORKTREE --run`
   picks the level (FAST / STANDARD / CRITICAL) and the targeted tests, and reuses passing evidence whose inputs are
   unchanged. A full suite runs only for a concrete reason (a dependency lock change or a failure).
3. **Group** compatible finished changes into one release candidate.
4. **Build only changed components:** `delivery.py plan --from <deployed ref>`; `release.py build` reuses cached
   layers (a code change no longer reinstalls the dependency layer).
5. **Operator approval** for every production deployment (unchanged).
6. **Deploy only affected services:** `techi-deploy apply --label <label> --api-image sha256:<digest> [--migrate]`
   (dry run first; `--execute` after approval): verified backup, rendered-diff check, migration only when the release
   has one, recreate only the affected service, check-api. PostgreSQL, the proxy and the MT5 gateway stay up for an API
   release. Configuration-only changes: `--set MAQ_API_<KEY>=<value>` (no image).
7. **Verify and keep the rollback:** `techi-deploy observe` (5 minutes); the previous env stays as
   `techi.env.pre-<label>`.

## Git rules

- Commit or push only when the operator asks. Work directly on `techi/development` (see "Git workflow" above); never on `main`, a release line or a historical tag.
- **Never force-push, never rewrite history** (no `rebase -i`, `reset --hard` on shared refs, `filter-repo`, amend of
  pushed commits), never delete remote branches.
- **Never push to `upstream`** (the original public project). Its push URL is disabled on purpose
  (`no-push://upstream-disabled`); do not re-enable it. `origin` is the private TECHI repository.
- `gh` resolves to the upstream project in this checkout: always pass `-R <owner>/techi-agent-quant` (see
  `git remote get-url origin`).
- Do not commit generated build artefacts (`dashboard/tsconfig.tsbuildinfo`, `node_modules`), production dumps,
  market data or anything under `work/`.
- Uncommitted work in other checkouts belongs to its owner: never `stash`, `checkout --`, `clean` or overwrite it
  (register: `docs/evidence/UNCOMMITTED_WORK_REGISTER.md`).
- During audits run git read-only with `GIT_OPTIONAL_LOCKS=0`. Release branch tips are not the deployed commits
  (`docs/RELEASE_STATUS.md`).

## Testing policy

- Run **targeted tests** for the code you changed (`uv run pytest path/to/test_x.py::TestY -q`), plus the lock tests
  when execution code is near (`tests/test_execution_lockdown.py`). Run the full suite only when the task asks for it.
- Never run tests, migrations or benchmarks against production or its database. PostgreSQL tests use a throw-away
  database whose name ends in `_test` (`MAQ_TEST_POSTGRES_URL`).
- Tests use fakes and synthetic fixtures only (`tests/fakes/`); never real account numbers, real keys or hold-out
  data. Add a test for every bug fix.
- Report the exact command and the pass / skip / fail counts. If you could not run a test, say so (NOT VERIFIED).
- MT5 integration tests need `MT5_INTEGRATION=1` and a running DEMO terminal; they are operator-run.

## Reporting and language

- **Repository files are in English** (code, docs, ADRs, commit messages).
- **Messages to the operator are in Albanian**, including progress notes and final summaries; tool output stays as the
  tool prints it *(operator instruction, memory only)*.
- End every phase with a report (what changed, evidence, NOT VERIFIED items, open decisions) and a STOP.

## Project Structure

- `packages/maq-core` – domain types, events, clock, typed config schema (hard risk limits, `MAQ_*` overrides),
  `safety` (the locks), `ea_protocol`, structured logging.
- `packages/maq-api` – the production API (FastAPI, SQLAlchemy, Alembic): auth, AI analysis and scheduler, PAPER
  ledgers, Strategy Factory (`maq_api.factory`), EA bridge (`maq_api.ea`). `dashboard/` – React + Vite SPA it serves.
- `services/mt5-gateway` – HTTP service that owns one MT5 terminal (in production: under Wine in a container);
  DEMO-only, write routes locked.
- `packages/maq-brokers` – `Broker` interface, `PaperBroker`, MT5 adapter, gateway client, broker contract tests.
- `packages/maq-risk` – deterministic risk kernel, circuit breakers, kill switch, mandate.
- `packages/maq-engine` – hash-chained event log, order manager, execution pipeline.
- `packages/maq-cli` – the `maq` command (`doctor`, `config`, `kill-switch`, `audit`).
- Legacy loop: `scripts/run_loop.py`, `orchestrator/`, `agents/`, `fusion/`, `risk/`, `execution/`, `data/`,
  `tools/`, `deepseek/`, `validation/`, `plugins/` (migrated gradually; `--live` refuses to start).
- `deploy/` – host tools, systemd units, runbooks; `docker/` – images and compose overlays.
- `config/*.yaml` – runtime configuration; `config/strategies/` – declarative strategy files.
- `tests/` – pytest suite; `tests/fakes/` has a fake MT5 terminal, a simulated trade server and a fake
  OpenAI-compatible server.
- `docs/` – governance, state, roadmap, ADRs (`docs/adr/`), phase-3 design and decisions (`docs/phase-3/`).

## Commands

Managed with uv; development and tests work on any OS.

```bash
uv sync                                         # install everything
uv run pytest path/to/test_x.py -q              # targeted tests (MT5 and LLM APIs are faked)
uv run ruff check . && uv run ruff format .     # lint + format
uv run mypy                                     # strict typing for packages/
uv run maq doctor                               # is this machine ready?
uv run maq config validate                      # config/*.yaml + MAQ_* overrides
uv run maq kill-switch engage -r "reason"       # stop new positions (--mode flatten closes ours)
uv run maq audit verify                         # check the event log's hash chain
uv run maq-api serve                            # local API; UI: cd dashboard && npm run dev
uv run python scripts/run_loop.py --max-cycles 1   # legacy loop, one dry-run cycle (no orders)
```

Host commands (`maq-api factory …`, `maq-api audit …`, backup and release tools) default to dry runs; `--execute`
on production needs a separate written operator approval for that exact action (`docs/GOVERNANCE.md` §4); there is no standing approval.

## Coding Style

- Python 3.11+ (production images use 3.13/3.14), Ruff (100 columns), 4-space indentation, `snake_case` functions
  and variables, `CapWords` classes.
- New code goes into `packages/` with strict typing; legacy top-level modules are migrated gradually.
- YAML/JSON config keys use `lower_snake_case`. Config keys read by code must exist in the schema
  (`packages/maq-core/src/maq_core/config/models.py`).
- Tests live in `tests/test_*.py` (package tests in `packages/*/tests/`), mirroring module names.

## Commits and Pull Requests

- Concise, imperative commit messages (e.g. "Add MT5 tool registry").
- PRs state the problem, the approach, how it was tested, and any open decision they depend on.
- A PR that touches locks, risk limits, the hold-out, approvals or append-only tables says so in its title and needs
  the operator's review.
