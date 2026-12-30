# Strategy Factory v03.5: research laboratory, IC Raw cost model, post-check helpers

> Written before its release; in production since v03.6.0-rc1 (2026-12-01) at the latest (reconciled 2026-12-30).

Branch `techi/v0350-research` (from `230b4b4`, the production v03.4.11 source). Nothing here makes a provider
call, creates a production campaign, reads the hold-out or changes a recorded row. Locks unchanged. No migration.

## 1. Research laboratory (`factory/research_lab.py`, Dashboard → Strategy Factory → Research Lab)

| Step | What happens | Records |
|---|---|---|
| Options `GET /factory/lab` | verified models of `research_models.yaml` (adapter `research_lab.research_models()`; a later release reads the AI-config registry there), effort levels, registered templates with their ready servers and DSR family, recorded snapshots, cost profiles, limits, the scheduled-research setting | none |
| Preview `POST /factory/lab/preview` | the closed `LabForm` is composed into a `techi-campaign/1` pre-registration (`techi-generator/5`, the snapshot's own in-sample `research_context`, the family trial-count method), then `campaign.create(preview=True)` + `generator.preview` in a transaction that is always rolled back | none (nothing recorded, reserved or sent) |
| Create `POST /factory/lab/campaigns` | CONFIGURE + CSRF + reauth (password + TOTP or the 5-minute window) + `approve_budget_usd` equal to the exact `budget.max_usd` (the UI mirror of `--approve-budget-usd`; asked for every creation, override or not) + the previewed `preregistration_sha256` and `request_sha256`. The campaign is created, its first request rendered again; any difference rolls the whole transaction back | one `factory_campaigns` row |
| Generate | **host only**: `maq-api factory generate --campaign NAME --confirm-paid-call` | reservation + outcome |

The preview shows the canonical request bytes, `request_sha256`, `preregistration_sha256`, the first-call worst
case, a bound for every later call (first call + the 16 KiB FEEDBACK maximum), the campaign worst case
(min(calls, budget)), and DSR N now / N max (cumulative family count; `n_max = n_now + max_candidates × 15`).

**The campaign name is part of the request** (`research_context.campaign`, FEEDBACK): a preview of another name
has another `request_sha256`, and a creation with the shas of another preview is refused (tested).

**Preview bytes == the request `generate` sends** (`test_factory_research_lab.py`): the campaign created through
the route, its pre-registration read back from the database (SQLite and PostgreSQL 18.7 JSONB), the real
`api_agents.claude_structured_completion` on a fake Anthropic client: the one request it sends is byte-identical
to the preview, for the legacy default body (Opus 5.5, no profile) and a Fable 5.2 xhigh 6.00 USD override body.
This relies on the v03.4.11 canonical-order fix (`generator.allowed_of`).

**No paid call from the UI in this release.** `research_lab.PAID_GENERATION_FROM_UI: Final = False`; no route
path or write route contains "generat"; no route module references `generator.generate(`,
`_generation_completion`, `claude_structured_completion` or `confirm_paid_call`; every laboratory route works
with the provider client, the call function and `generator.generate` replaced by functions that fail (tested).

**Scheduled research** exists as a setting only (`research_schedule`): `SCHEDULED_RESEARCH_RELEASED: Final =
False`, always reported `enabled: false, can_run: false`; there is no route to change it and no runner.

### Objective / custom instructions (D-1)

`objective` (10–1000 characters) is stored in the pre-registration (part of `preregistration_sha256`), allowed
with `techi-generator/5` only and rendered as ONE quoted line `OPERATOR_OBJECTIVE (...) = "<text>"` before
FEEDBACK/RESEARCH. Without it the request is byte-identical to v03.4.11. It is refused (at creation and again
before every call) when it names: a date or year, an out-of-sample / hold-out / forward / validation period, a
result, verdict, gate or performance statistic (Sharpe, DSR, profit factor, win rate, pass/fail ...), a trial /
candidate / version / campaign reference (`tr:`, hex ids, `SF-…-C03`, a recorded campaign's name), a percentage
or money amount, control characters, or an instruction-like phrase (`research.INJECTION`). Conservative on
purpose: a refused objective is rewritten, never relaxed by a flag.

## 2. Cost profiles (`factory/cost_models.py`)

| | Standard `techi-cost-profile/1` | Raw `techi-cost-profile/2` |
|---|---|---|
| What it is | read-only view of the recorded C-16 PASS `evidence_spread_profile` (history + measured 0.10 markup) and C-18 `evidence_broker_costs` | new document, built from recorded data only |
| Spread | recorded `profile_sha256` (unchanged) | the Standard row's `base_profile` (tick export `52947c81…` on production; Raw-level per the C-16 review) — **unverified** for a Raw account; applied to the whole history as an assumption; no historical Raw execution cost exists |
| Commission | recorded (0 round turn) — verified | USD 3.50 / lot / side, 7.00 round turn, IC public pricing — **public price, not yet verified on an account statement** |
| Slippage | template scenarios | template scenarios — unverified |
| Swap | export header (C-18) | export header of the same server and symbol — unverified for a Raw account, current rate retroactive |
| Rollover / sessions | profile windows, time-zone rule | daily break + windows from the history, swap at server midnight by the recorded rule (verified when the rule is recorded); per-hour statistics — unverified |
| Contract | export header | export header — assumed equal on Raw, unverified |
| Margin | — | not modeled (C-18 margin pending) |

Every Raw assumption carries `status` (verified/unverified) and its source; `unverified_assumptions` lists them.
Identity = sha256 of the canonical JSON (no timestamp). Without a measured positive Standard markup no Raw spread
is derived (refused). Recording: `maq-api factory raw-cost-model --version <template> --server <server>` (dry run)
→ the operator approves the printed sha → `--execute --approve-sha256 <sha> --operator <name>`; kind
`evidence_cost_model` (covers no C-requirement, never a backtest: readiness and N unchanged; earlier rows,
hashes and the Standard view unchanged, tested). Selection in the laboratory: Standard is the default; Raw only as
an explicit choice of a recorded document **with** `acknowledge_unverified`, stored as `cost_model` (with its
row, hash and unverified list) in the pre-registration. In this release it is a declared evaluation basis: the
generator's research keeps the snapshot's own (Standard) costs and no engine path reads it yet.

## 3. Post-deployment checks without hard-coded counts (`tools/release/postcheck_helpers.py`)

The update scripts are generated outside the repository (`work/bundle-tools/make_v03*_bundle.py`, each derived
from the previous one). The v03.4.5 block of every later script asserts

```python
assert labels == ["NO QUALIFIED CANDIDATES", "NO QUALIFIED CANDIDATES"], labels
```

i.e. exactly two campaign results: the first later campaign with a recorded result breaks every following update
(the v03.4.3 block's `scalar()` without `ORDER BY` has the same weakness: the first row is undefined). Rule:
an append-only history is checked as "the recorded prefix is unchanged and at least N entries exist".

**Generator template note** (for the next `make_v03xx_bundle.py`; deployed packages in `work/v03*/` are not
modified):

```python
import sys; sys.path.insert(0, "<repo>")          # the repository checkout of the release
from tools.release import postcheck_helpers as ph

NQ = "NO QUALIFIED CANDIDATES"
s = ph.substitute(s, f'assert labels == ["{NQ}", "{NQ}"], labels',
                  ph.render_history_assertion("labels", [NQ, NQ]))
# v03.4.3 block: order the label query and check the first entry only
s = ph.substitute(s, 'select details->>(:k) from factory_candidate_events where event = :e"), {"k": "label", "e": "results"}).scalar()',
                  'select details->>(:k) from factory_candidate_events where event = :e order by id limit 1"), {"k": "label", "e": "results"}).scalar()')
# counts of append-only tables: ">= seen", never "=="
#   ph.render_at_least_assertion("rows", 49)
```

The rendered line (no single quote, backslash or newline, so it fits the `python -c '…'` blocks) is
`assert len(labels) >= 2 and labels[:2] == [...] and all(x in ["NO QUALIFIED CANDIDATES", "QUALIFIED
CANDIDATES"] for x in labels[2:]), labels`. `tests/test_postcheck_helpers.py` proves the old line fails with a
third result and the new one passes, refuses a shrunk or changed prefix and unknown labels, and (with
`TECHI_DEPLOYED_UPDATE_SCRIPT`) that a deployed script holds the anchor exactly once and is only read.
