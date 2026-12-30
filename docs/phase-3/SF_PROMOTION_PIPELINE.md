# Strategy Factory promotion pipeline (v03.5.1, local)

Status: implemented locally on branch `techi/v0351-promotion` (from v03.5.0 `65f62c9`). In production
since v03.6.0-rc1 (2026-12-01), switched off (`MAQ_API_ENABLE_PROMOTION` unset; reconciled 2026-12-30).
Migration `0018_strategy_promotion`. Closes the five functional gaps recorded for production v03.5.0:
no hold-out evaluation engine, no protected hold-out dataset integration, Qualified PAPER eligibility
unreachable, no operator approvals, no controlled promotion service.

## 1. The chain

```
qualification_passed        a backtest PASS listed as PASS in its campaign's recorded results (derived, never stored)
  -> hold-out               ONCE per version, validated, NON-synthetic         host command only (section 3)
  -> operator approval      request -> decision (fresh password + TOTP)        factory/promotion.py
  -> qualified_paper_eligible
  -> paper_active           operator action; the EA qualified_paper portfolio is assigned/started
  -> >= 8 active weeks AND >= 100 closed qualified_paper trades (STRATEGY_ONLY, since paper_active)
  -> paper_completed        operator action
  -> operator approval      request -> decision
  -> demo_eligible          a RECORD: maq_core.safety locks unchanged, nothing trades
```

`mark_paper_eligible` and `mark_demo_eligible` exist only through an approved approval
(`lifecycle.PROMOTION_ACTIONS`): `POST /factory/lifecycle/{id}` answers `lifecycle.needs_approval`. Both
re-check the whole chain (campaign PASS + a validated, non-synthetic hold-out) at request time AND when the
decision records the transition. A recorded backtest FAIL dominates every state (unchanged rule); the DSR
N is never reset or reduced; the protocol gates (`protocol.GATES`) and the paper minimums are unchanged.

## 2. Sealed hold-out dataset (`factory/holdout_dataset.py`)

The protected window starts `2026-08-11T01:30Z` (`holdout.HOLDOUT_START`). Development never reads it.

* Descriptor `techi-holdout-dataset/1` (closed pydantic model, id = sha256 of the canonical JSON):
  instrument, timeframe (M5), broker server, window, the sealed file's sha256 / bytes / rows / file format
  (`techi-mt5-export/1`), provenance (source, exported_by, exported_at, sealed_by, note), `synthetic`.
  A real descriptor must start at or after the protected start, end in the past and not name a synthetic
  source; a synthetic one must name a `synthetic...` source.
* `register` / `verify` never open the file (`verify` may `os.stat` it for the size). Rows are
  append-only (`strategy_holdout_datasets`, one per sealed file sha256) and audited
  (`factory.holdout_dataset_registered`).
* `load` is the ONLY reader. In a NEW session (only committed rows count) it requires: the version's
  `claimed` row exists, names this dataset and has its synthetic flag; no `completed` row exists;
  `MAQ_HOLDOUT_EVALUATION_AUTHORIZED` names the version. Then the bytes must match sha256 + size before
  anything is parsed; the header must be the descriptor's server and symbol; every bar must lie in the
  window and the count must equal the declared rows.
* `holdout.guard` checks a sealed source against the version before the claim (`check_fit`: same
  instrument, an M5 version, the passing trial's broker server, the synthetic flag).

## 3. The evaluation (`factory/holdout_eval.py`) and the host command

* `evaluate_bars` runs every planned run of the version (`backtest.plan`: scenario x slippage, gate runs
  marked) on all hold-out bars with the same engine, the RECORDED costs of the passing trial (time-zone
  rule, commission, swaps, frozen spread profile of the same server; `gather_inputs`) and the same gates
  G1..G5. G4 uses N = every recorded family run + this evaluation's runs (as E-1). Indicators warm up on
  the hold-out bars themselves (stricter, no research bar mixed in). PASS only when every gate run passes;
  FAIL or INCONCLUSIVE never validate. Nothing is written to `factory_trials`: the recorded N never changes.
* Host command (never a web route, never a job):

```
maq-api factory holdout-register --descriptor D.json [--file SEALED]            # dry run: checks, no read
maq-api factory holdout-register --descriptor D.json --execute --approve-sha256 <dataset id>
maq-api factory holdout-status   --version <id>                                 # the chain, read only
maq-api factory holdout-evaluate --version <id> --dataset <dataset id> --file SEALED   # dry run
MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<id> maq-api factory holdout-evaluate --version <id> \
    --dataset <dataset id> --file SEALED --execute --confirm-version <id>       # the ONE evaluation
```

The dry run checks every guard and the recorded inputs, prints the plan and the exact execute command,
claims nothing and reads no bar (exit 2 while anything is blocked). `--execute` also needs
`--confirm-version` = `--version`. Synthetic descriptors and sources are refused by the host command.

## 4. Operator approvals (`factory/promotion.py`)

* Tables (append-only, triggers + ORM listeners): `strategy_approval_requests` (version, action,
  from/to state, `evidence` + `evidence_sha256`, reason, requester, policy, audit event) and
  `strategy_approval_decisions` (UNIQUE per request; approved/rejected, the evidence sha256 it approved,
  decider, `self_approval`, policy, the lifecycle event it recorded, audit event). `factory_approvals`
  (0010) stays unused.
* Evidence (`techi-promotion-evidence/1`): passing trial (+ row hash), campaign + results event, hold-out
  rows (claim, completion, outcome, synthetic flag, details hash, dataset + data sha256), the lifecycle
  head (id, row hash), `protocol.GATES`, the paper minimums, the locks, and for DEMO the `paper_completed`
  event with its frozen paper progress. The decision is refused when the recomputed evidence differs
  (`promotion.evidence_changed`: a new FAIL, another lifecycle event, a lock...).
* Routes: `POST /factory/approvals` (CONFIGURE + reauth; refused unless every guard passes now; one open
  request per version + action) and `POST /factory/approvals/{id}/decision` (CONFIGURE + a FRESH
  password + TOTP in the request; the reauth window never counts; names the evidence sha256). GET
  `/factory/approvals`, `/factory/promotion/{id}`, `/factory/holdout-datasets` read only. Audit actions
  `factory.approval_requested | approval_approved | approval_rejected | approval_refused`.
* Self-approval policy: decision OD-P4 (`promotion_decisions.DECISIONS.self_approval`: `allowed` (default: a
  single operator), `forbidden`, `forbidden_if_multiple_operators`). Stored with every request and decision;
  `self_approval` records whether the decider was the requester. A requester may always reject (withdraw) its
  request.

## 5. Synthetic outcomes and the test seam

A synthetic hold-out outcome never makes a version PAPER- or DEMO-eligible through a route or the host
command (`promotion.production_policy`). `promotion.synthetic_test_policy()` is the ONLY seam that accepts
one, so the complete lifecycle can be exercised with isolated synthetic fixtures; it raises outside pytest,
everything it records carries `synthetic_seam: true`, and the chain view still shows the hold-out as
"not counted". `tests/test_factory_promotion.py` pins that no other production module references it.

## 6. Dashboard

Strategy Manager: the lifecycle panel shows the gating chain (what is met / missing, next link, hold-out
status, sealed dataset, policy); promotion actions become "Request approval"; the Approvals view lists
pending / decided requests with approve / reject (reason + fresh password and code). Albanian throughout.

## 7. Open decisions: one recorded configuration point

`packages/maq-api/src/maq_api/factory/promotion_decisions.py` holds OD-P1..OD-P4 as ONE reviewed code constant
(`DECISIONS = Decisions(...)`, validated at import, never an environment variable or a web setting). The
operator's decision is a one-line change there. The values in force are recorded with every approval request
and decision (`policy.decisions`), every hold-out claim and evaluation, and the promotion chain view.
`tests/test_factory_promotion_decisions.py` covers both settings of each point.

| Point | Field | Default (current behaviour) | Other setting |
| --- | --- | --- | --- |
| OD-P1 | `holdout_needs_approval` | `False`: authorization = env + `--confirm-version` | `True`: also an APPROVED `evaluate_holdout` approval whose evidence is unchanged (checked by `holdout.guard` before the claim; the chain shows the step `approval_holdout`) |
| OD-P2 | `holdout_timeframes` | `("M5",)` | add `"M15"` / `"H1"`: buckets derived from the sealed M5 bars (`techi-aggregate/1`, complete buckets only, `broker_verified: false`) |
| OD-P3 | `holdout_min_trades` | `100` (= G5) | a larger number only; a value below G5 is refused at import (a gate is never relaxed) |
| OD-P4 | `self_approval` | `"allowed"` | `"forbidden"`, or `"forbidden_if_multiple_operators"` |

OD-P5 (the operator procedure for the real protected export) is written in
[SF_PROTECTED_HOLDOUT_PROCEDURE.md](SF_PROTECTED_HOLDOUT_PROCEDURE.md) (`maq-api factory holdout-seal`).

## 8. Release line (image without the research engine)

The release image ships without the engine-only files: `factory/engine.py`, `backtest.py` and `protocol.py`,
and now also `factory/holdout_eval.py` and `tests/test_factory_holdout_eval.py`. On that build
(`holdout_dataset.engine_available()` is False) the hold-out evaluation degrades safely:
- `maq-api factory holdout-evaluate` (dry run or `--execute`) refuses with `promotion.engine_not_in_build`.
- A sealed source is refused before the one-time claim, and the loader never opens the file.

Sealing, registration, `holdout-status`, the promotion chain and the approvals keep working. The gate copy they
record is `campaign_results.GATES`, which a test pins to `protocol.GATES`.
`tests/test_factory_promotion_release.py` exercises this path on both lines (on the development line the
absence is simulated).
