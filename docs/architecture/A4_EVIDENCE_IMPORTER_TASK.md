# A4-1: research evidence importer

Status: **implemented on development 2026-12-01 and verified on PostgreSQL 18.7**
([A4_1_DEV_VERIFICATION.json](../evidence/a4/A4_1_DEV_VERIFICATION.json)). Not deployed: a deployment needs its own
approval ([RELEASE_STATUS §6g](../RELEASE_STATUS.md)).

**Implemented:**
- `0020_research_evidence`;
- `maq_api.research.importer` (CLI `package | import | legacy`);
- `maq_api.routes.research_evidence` (read-only);
- the dashboard client types;
- `dbroles` verify: 8 optional research probes.

The design as prepared follows. Inputs: the IRE-5
contract [RESEARCH_EVIDENCE_FORMAT.md](RESEARCH_EVIDENCE_FORMAT.md) (`techi-research-evidence/1`), the IRE-4 seal,
the first sealed native bundle `a55f0b79…` (IRE-7) and the role tooling `deploy/techi_ops/dbroles.py` (AQ #13).

## Database roles: what is already done

**Deployed 2026-11-30 (AQ #13, ops-2), verify 14/14:**
- the API runs as `techi_app`: LOGIN, not a superuser, no BYPASSRLS, no DDL, no TRUNCATE;
- `migrate` and `backup` keep the owner role;
- `techi-dbroles apply` is generic and idempotent:
  - ordinary tables: SELECT / INSERT / UPDATE / DELETE;
  - every table with a trigger named `<table>_append_only`: **SELECT / INSERT only**;
  - `NO_DELETE_TABLES` (already including `research_jobs`): no DELETE;
  - `OPTIONAL_TABLES`: statements run only when the table exists.

A4 therefore repeats no role work. The A2 "PostgreSQL owner/app role split" dependency is met.

## Exact missing pieces for A4

| # | Gap | Where | Change |
|---|---|---|---|
| 1 | The research evidence tables do not exist | migration `0020_research_evidence` | Every evidence table carries a `<table>_append_only` trigger, so `dbroles apply` grants SELECT / INSERT only with no code change |
| 2 | Production is at schema `0017a`; the chain is `0017a → 0018_strategy_promotion` (v03.5.1 Part B, not deployed) `→ 0019_research_jobs → 0020` | release plan | Deploying A4 brings 0018 and 0019 into production. Decide first: deploy 0018 as inert schema, or re-base. This also bears on M-11 (split v03.5.1) |
| 3 | `techi_app` gets privileges on new tables only when `apply` runs | runbook | Run `techi-dbroles apply` and `verify` after the 0019/0020 migration, as already documented for every migration |
| 4 | `verify` proves the append-only refusal on one generic table only | `dbroles.py` verify list | Add the research evidence table to the refusal checks (UPDATE / DELETE refused), and add the new tables to `OPTIONAL_TABLES` |
| 5 | Bundle bytes need storage | API volume (filesystem, not a DB privilege) | A dedicated content-addressed volume, owner-only, writable by the API user. The root filesystem stays read-only |

There is **no** new UPDATE or DELETE privilege. Nonce consumption is not a status change: it is the existence of a
bundle with that nonce (UNIQUE).

## Scope

1. **Migration `0020_research_evidence`** (append-only, each with `<table>_append_only`):
   - `research_package_issues`: package id, nonce (UNIQUE), package sha256, revision, EX5 sha256, issued at;
   - `research_evidence_bundles`:
     - identity: `evidence_id` (PK), `duplicate_key` (UNIQUE), nonce (UNIQUE, FK to the issue for native bundles);
     - engine: source, eligibility, strategy version, EX5 sha256, terminal build, tester model;
     - data: dataset sha256 and window, metrics and limitations (JSON);
     - storage: bundle sha256 and bytes;
     - audit: imported at and by;
   - `research_evidence_trades`: the bundle's `trades.csv` rows, byte-faithful values as text plus typed copies.
2. **Importer** `maq_api.research.importer`:
   - It re-validates with `evidence.validate`, against the issued nonces from `research_package_issues` and the
     research allow-list.
   - It stores the bundle content-addressed and inserts every row in one transaction.
   - The same `evidence_id` again is a no-op. A consumed nonce or a `duplicate_key` with a different id is
     refused.
3. **Entry point:** a host CLI for A4-1, running as `techi_app` and never as the owner. The dashboard upload with
   reauth comes later (A8 UI-4).
4. **First imports (development database):**
   - `a55f0b79…` (IRE-7, S01 native, `native_reference`), with package issue `ire7-s01-todate-002`;
   - one `docker_engine` fixture bundle.
5. **Unchanged:** `ea_*` tables, the trading locks, the scheduler and the AI path.

## Acceptance

- **Import:** `a55f0b79` is imported byte-faithfully: the stored bundle sha256 is equal and the trade rows match
  `trades.csv`.
- **Re-import:** a no-op.
- **Refusals:**
  - a tampered bundle, a reused nonce, an unknown EX5, a hold-out time or a DEMO key inside is refused;
  - as `techi_app`, UPDATE, DELETE and TRUNCATE on the evidence tables are refused (PostgreSQL test).
- **Untouched:** `ea_*`.
- **Tests:** unit tests, a PostgreSQL 18.7 test as `techi_app`, and the `dbroles` verify additions.

## Legacy W8 evidence: operator decision 2026-12-01

Option B, refined. The W8 S01/S02 ZIPs are kept unchanged as `LEGACY_UNVERIFIED` in `research_legacy_evidence`:
- historical reference and diagnostics only;
- `learning_eligible` and `promotion_eligible` are false, by database constraint;
- separate from accepted evidence; no provenance is inferred.

S01 accepted evidence is `a55f0b79` (IRE-7). S02 has no accepted evidence.

### Original open point

The A4 acceptance names "S01/S02 July runs imported". The W8 S01/S02 ZIPs predate the bundle format and carry no
EX5 or terminal binding (M-18), so they cannot become `techi-research-evidence/1` bundles without inventing
provenance. Two options:
- **A:** A4 accepts with `a55f0b79` for S01. S02 gets its own native package run (IRE-4 flow).
- **B:** the W8 ZIPs are stored as unbound legacy attachments, outside the evidence tables and never counted as
  evidence.
