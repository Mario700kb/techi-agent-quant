# Strategy Factory promotion pipeline (v03.5.1, local)

Status: implemented locally on branch `techi/v0351-promotion` (from v03.5.0 `65f62c9`). Not deployed.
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
* Self-approval policy: `MAQ_PROMOTION_SELF_APPROVAL` = `allowed` (default: a single operator) or
  `forbidden` (any other value = forbidden). Stored with every request and decision; `self_approval`
  records whether the decider was the requester. A requester may always reject (withdraw) its request.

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

## 7. Open decisions

* OD-P1: whether the hold-out evaluation itself should also need a recorded operator approval
  (SF_2_BACKTEST_LAB.md originally said `factory_approvals` stage `holdout`); today the authorization is
  the env flag + `--confirm-version` on the host.
* OD-P2: M15/H1 hold-outs (derived from sealed M5 bars after the split) are refused (`check_fit`); only
  M5 versions can be evaluated.
* OD-P3: the hold-out applies G5 (>= 100 trades) unchanged; on a short protected window an otherwise good
  strategy ends INCONCLUSIVE = not validated (final). A hold-out-specific trade minimum may only be stricter
  or needs a reviewed protocol amendment.
* OD-P4: forbid self-approval once a second operator exists (the flag exists; the default is `allowed`).
* OD-P5: the real sealed hold-out descriptor (export from the DEMO server, sealing, custody of the file)
  is an operator procedure, not yet written.
