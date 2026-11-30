# Archived branches (Agent Quant)

On 2026-11-28 the remote was consolidated to exactly two branches, `main` (9acd48a) and `techi/development`. Every other remote branch (38) was preserved as an annotated tag `archive/<branch>` on its exact remote tip, the tag was verified on the remote (`git ls-remote origin refs/tags/archive/<branch>^{}`), and only then was the branch deleted (normal deletion, no force). No branch was merged into `techi/development` by this cleanup; pending work is archived, not integrated.

Production references stay reachable from `techi/development` and from tags: api `52ebfc2` (v03.5.0), gateway `f397d0b` (v03.5.0), api rollback `c1c201a` (v03.4.11, `archive/techi/sf2a-release`). Gateway rollback `33b6eb90` source: `archive/techi/v0348-gw`.

Recover a branch on a new task branch (never push it back under the old name without a decision):

```
git fetch origin 'refs/tags/archive/*:refs/tags/archive/*'
git switch -c task/recover-<slug> archive/<branch>
```

## Classes

| Class | Meaning |
|---|---|
| A | Contained in a permanent branch |
| B | Superseded / patch-equivalent |
| C | Docs recovered |
| D | Unique approved development for dev |
| E | Unique pending development |
| F | Experimental / research |
| G | Release or rollback reference |
| H | Tied to uncommitted local work |

## Archived (remote branch deleted)

| Original branch | Full SHA | Archive tag | Class | Reason | Integration status | Related pending phase | Recovery command |
|---|---|---|---|---|---|---|---|
| `techi/binance-3-4` | `81d12bea02329ba05d35043de71dc3e16a20756c` | `archive/techi/binance-3-4` | H | Branch of the original dirty AQ checkout (16 uncommitted entries); tip 81d12be is patch-equivalent in development, fb8fc14 superseded (SF-2A containment), 46dd533 engine-only | Not merged; tip patch-equivalent; engine part pending | Engine integration task (A5); crypto paper (3.4/3.5) | `git switch -c task/recover-binance-3-4 archive/techi/binance-3-4` |
| `techi/docs` | `18edecd5d96591f08fdd5c3b3c7350ca55916939` | `archive/techi/docs` | C | A2a.1 Stage 4/5 authoritative documentation | Merged into techi/development (af830cf) | A2a.1 (done) | `git switch -c task/recover-docs archive/techi/docs` |
| `techi/docs-recovery` | `da548a9042f044c183635bf1bcb357e6f4e8b2e7` | `archive/techi/docs-recovery` | C | A2a.1 Stage 5 recovered historical documents (redacted) | Merged into techi/development (a273a03) | A2a.1 (done) | `git switch -c task/recover-docs-recovery archive/techi/docs-recovery` |
| `techi/f18c1-diagnostics` | `b81f00e9cbb12337934de44abfc9b997cec8774a` | `archive/techi/f18c1-diagnostics` | A | F18-C1 diagnostics | Ancestor of techi/development | - | `git switch -c task/recover-f18c1-diagnostics archive/techi/f18c1-diagnostics` |
| `techi/i18n-sq` | `87a1a1de1da58b2ea793d29bde6b9caaad22e920` | `archive/techi/i18n-sq` | A | Albanian UI translation | Ancestor of techi/development | - | `git switch -c task/recover-i18n-sq archive/techi/i18n-sq` |
| `techi/ic2b-compat` | `606c23d8520f1d2e0bc8050b714cfe8e54d05d44` | `archive/techi/ic2b-compat` | E | 606c23d: ic2b (5a61efe) + rollback compatibility for a registered v0.3; kept separate by decision S4-D4 | Not merged (never into a release line) | IC-2b separate review | `git switch -c task/recover-ic2b-compat archive/techi/ic2b-compat` |
| `techi/infra-04-onprem` | `fb5683d8f483e813d6e48c18ea003c97ea9a298a` | `archive/techi/infra-04-onprem` | A | INFRA-04 on-prem line (R4-FIX-01 history) | Ancestor of techi/development | - | `git switch -c task/recover-infra-04-onprem archive/techi/infra-04-onprem` |
| `techi/live-broker` | `2248e046cbf8d6edfc342280019820e3d6e807b0` | `archive/techi/live-broker` | A | UI v3 / live-broker line | Ancestor of techi/development | - | `git switch -c task/recover-live-broker archive/techi/live-broker` |
| `techi/sf2a-release` | `c1c201a3019589b07cea51859edf9e78ca19f903` | `archive/techi/sf2a-release` | G | v03.4.11 release commit c1c201a = production api rollback target (image 5d909d71, schema 0013) | Ancestor of techi/development | Rollback reference | `git switch -c task/recover-sf2a-release archive/techi/sf2a-release` |
| `techi/sf2c` | `90babcef533d1f55af77b4f94c86479c9a22120f` | `archive/techi/sf2c` | B | SF-2C dev line; every commit reachable from archive/techi/v0351-promotion; code ported to the release line | Superseded (release-line ports) | Engine integration task (A5) | `git switch -c task/recover-sf2c archive/techi/sf2c` |
| `techi/sf2c-c3v` | `34320223ec8db8ae73405ccd82d53de83df9cf27` | `archive/techi/sf2c-c3v` | B | SF-MTF tests/fix; content 100% in development under other hashes | Superseded | - | `git switch -c task/recover-sf2c-c3v archive/techi/sf2c-c3v` |
| `techi/sf2c-maint` | `5a0ee276e8e5ade7f1683f054ca3a8195a2c41c2` | `archive/techi/sf2c-maint` | B | Review F-5a/F-6 and dashboard F-04..F-08; content 98-100% in development | Superseded | - | `git switch -c task/recover-sf2c-maint archive/techi/sf2c-maint` |
| `techi/sf2c-mtf` | `76a1bde5a8cf308a077c0dd44eda67e735f11c8f` | `archive/techi/sf2c-mtf` | B | SF-MTF; content 95-100% in development; 9d9bb10 engine-only (also in archive/techi/v0351-promotion) | Superseded; engine commit pending | Engine integration task (A5) | `git switch -c task/recover-sf2c-mtf archive/techi/sf2c-mtf` |
| `techi/sf2c-native` | `516de6d79dfbbc46c0a9180874d84806c8d2ba86` | `archive/techi/sf2c-native` | B | SF native parity; content 99-100% in development | Superseded | - | `git switch -c task/recover-sf2c-native archive/techi/sf2c-native` |
| `techi/ui-v3-candles` | `fb926905c30b74fa4a0fde1dc8578d04e950c1a4` | `archive/techi/ui-v3-candles` | A | UI v3 candles (PR #1 head, merged) | Ancestor of techi/development | - | `git switch -c task/recover-ui-v3-candles archive/techi/ui-v3-candles` |
| `techi/v033-compat` | `1a1e916c61f616d93c91946431e370bdb3704d92` | `archive/techi/v033-compat` | G | v03.3 rollback-compat build (migration 0011); never integrate forward | Not merged by design | Rollback reference (historical) | `git switch -c task/recover-v033-compat archive/techi/v033-compat` |
| `techi/v03410-gen5` | `230b4b49d4e543078d0c927d116d9828139dd567` | `archive/techi/v03410-gen5` | B | v03.4.10 gen5 dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v03410-gen5 archive/techi/v03410-gen5` |
| `techi/v0345-base-image` | `e80b80d80af917593f91eec6e734cda97d7c2d74` | `archive/techi/v0345-base-image` | E | e80b80d: Debian 13.8 base images; docker/mt5 winpython stage still pins e48f59cd in development (api pin 7249d558 already in) | Not merged (partial; deliberate or not NOT VERIFIED) | Gateway base-image task (rebuild + deploy approval) | `git switch -c task/recover-v0345-base-image archive/techi/v0345-base-image` |
| `techi/v0345-dashboard` | `82ad621d4d5e1eb8c6740bb57a2128acbd1df9fc` | `archive/techi/v0345-dashboard` | B | v03.4.5 seven-tab factory dashboard; content 93-100% in development | Superseded | - | `git switch -c task/recover-v0345-dashboard archive/techi/v0345-dashboard` |
| `techi/v0345-mtf` | `6cc4938ea94f1ddae4a014a1220694aab64d52fd` | `archive/techi/v0345-mtf` | B | v03.4.5 P3 multi-timeframe research; content 97-100% in development | Superseded | - | `git switch -c task/recover-v0345-mtf archive/techi/v0345-mtf` |
| `techi/v0345-router` | `42d336037a1ef11b815dc005eb6769cd18b51714` | `archive/techi/v0345-router` | B | P4 Strategy Router (migration 0012); content 91-100% in development | Superseded | - | `git switch -c task/recover-v0345-router archive/techi/v0345-router` |
| `techi/v0345-security` | `165cff9bd202bbb8cbf81ac7cd71830a58984f9a` | `archive/techi/v0345-security` | B | v03.4.5 security dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0345-security archive/techi/v0345-security` |
| `techi/v0348` | `4efead005f21da3a1de8b0862ef43b1bd7b81c87` | `archive/techi/v0348` | B | v03.4.8 integration dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0348 archive/techi/v0348` |
| `techi/v0348-acct` | `6589a2f4fc1619e2e552771a4d5fa50942208f7a` | `archive/techi/v0348-acct` | B | v03.4.8 accounts dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0348-acct archive/techi/v0348-acct` |
| `techi/v0348-gw` | `89107cf6f57fb615e0c6409eac245762167c9c58` | `archive/techi/v0348-gw` | G | v03.4.8 gateway dev line: source of production mt5 gateway rollback 33b6eb90; every commit reachable from archive/techi/v0351-promotion | Not on the release line | Gateway rollback reference | `git switch -c task/recover-v0348-gw archive/techi/v0348-gw` |
| `techi/v0348-prov` | `8f175ff8f5ad93e26d6bd9eec55ab7928fcfa94b` | `archive/techi/v0348-prov` | B | v03.4.8 providers dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0348-prov archive/techi/v0348-prov` |
| `techi/v0348-risk` | `b17d2f738f89687bfdcf1aad17ac6d44e8af72f7` | `archive/techi/v0348-risk` | B | v03.4.8 risk dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0348-risk archive/techi/v0348-risk` |
| `techi/v0348-sched` | `2294e2ec4dc01fa8a8537c750e6fca463678c810` | `archive/techi/v0348-sched` | B | v03.4.8 scheduler dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0348-sched archive/techi/v0348-sched` |
| `techi/v0349-premium` | `a3c403e926fdbf08cd26f08b031abf3bbe0e9794` | `archive/techi/v0349-premium` | B | v03.4.9 premium dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0349-premium archive/techi/v0349-premium` |
| `techi/v0350` | `6dc8b59e71ffb68820543aacdaf7cc875ae93d9f` | `archive/techi/v0350` | B | v03.5.0 integration; tip 6dc8b59 is byte-identical/patch-equivalent to 8cb2d5d | Superseded (patch-equivalent) | - | `git switch -c task/recover-v0350 archive/techi/v0350` |
| `techi/v0350-aiconfig` | `493fe90449eb920520fc8d827afda8186512f003` | `archive/techi/v0350-aiconfig` | B | v03.5.0 AI config dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0350-aiconfig archive/techi/v0350-aiconfig` |
| `techi/v0350-ea-bridge` | `95b1e879fd17dc5e7fa9b0580a01188838abca35` | `archive/techi/v0350-ea-bridge` | B | v03.5.0 EA bridge dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0350-ea-bridge archive/techi/v0350-ea-bridge` |
| `techi/v0350-lifecycle` | `ac2e92cf59a8c2b7917420ad8fe266ae7d799e73` | `archive/techi/v0350-lifecycle` | B | v03.5.0 lifecycle dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0350-lifecycle archive/techi/v0350-lifecycle` |
| `techi/v0350-release` | `8cb2d5d5e9e15c5e9d7602336663aebb9014f1b2` | `archive/techi/v0350-release` | G | v03.5.0 release line: 8cb2d5d = deployed api 52ebfc2 + PROJECT_STATE (contains gateway f397d0b); proposed main target | Ancestor of techi/development | Production reference; main fast-forward (OD-29) | `git switch -c task/recover-v0350-release archive/techi/v0350-release` |
| `techi/v0350-research` | `f3b9807eaab01df690457907f8a559547771561f` | `archive/techi/v0350-research` | B | v03.5.0 research dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0350-research archive/techi/v0350-research` |
| `techi/v0350-scheduler` | `a7919a55a8f40d8627811e3c8a4b5488753de9c5` | `archive/techi/v0350-scheduler` | B | v03.5.0 scheduler dev line; every commit reachable from archive/techi/v0351-promotion | Superseded (release-line ports) | - | `git switch -c task/recover-v0350-scheduler archive/techi/v0350-scheduler` |
| `techi/v0351-promotion` | `38a957e2fa5d82288767ef93a7e2bef8091fba13` | `archive/techi/v0351-promotion` | E | Engine/dev line: 14 engine-only files (factory/engine, backtest, protocol, holdout_eval + tools/factory); would activate holdout-evaluate | Not merged (4 conflicts; feature-activating) | Engine integration task (A5), operator decision | `git switch -c task/recover-v0351-promotion archive/techi/v0351-promotion` |
| `techi/v0351-release` | `1a21bd9e1234fb57686557fe99a6dd0738a4380e` | `archive/techi/v0351-release` | G | v03.5.1 release line (prepared, not built, not deployed); base 1a21bd9 of techi/development | Ancestor of techi/development | Release reference v03.5.1 | `git switch -c task/recover-v0351-release archive/techi/v0351-release` |

## Kept

| Branch | Where | Reason |
|---|---|---|
| `main` | remote + local | Permanent branch (ruleset 27285875); unchanged |
| `techi/development` | remote + local | Permanent branch (ruleset 28296401) |
| `techi/ic2b-test-review` | local only (`work/a2a1-stage5/wt-ic2b-review`) | Never pushed; review worktree with an uncommitted test edit |
| `candidate/aq-development` | local only (`work/git-consolidation/wt-aq-dev-candidate`) | Consolidation candidate (= f706ba6) |
| `techi/binance-3-4`, `techi/docs`, `techi/docs-recovery`, `techi/ic2b-compat`, `techi/sf2a-release`, `techi/sf2c`, `techi/v03410-gen5`, `techi/v0348`, `techi/v0349-premium`, `techi/v0350`, `techi/v0350-aiconfig`, `techi/v0350-ea-bridge`, `techi/v0350-lifecycle`, `techi/v0350-release`, `techi/v0350-research`, `techi/v0350-scheduler`, `techi/v0351-promotion`, `techi/v0351-release` | local only | Checked out in local worktrees (`techi/binance-3-4` is the original dirty checkout); remote branch deleted, upstream unset; the archive tag is the recovery point |

No remote branch was kept for a blocker. Local-only branches are kept in their local worktrees and are not on GitHub; the other 20 local branches whose tip equalled a verified archive tag were removed locally (the tag is the recovery point).

## Two-branch cleanup (2026-11-30, operator direction)

Only `main` and `techi/development` remain as branches. Every removed branch is reachable from `techi/development`,
`main` or a pushed annotated tag. All local worktrees except the permanent checkouts were removed.

**New tags for branches whose work is not in `techi/development`:**

| Tag | Commit | Content | State |
|---|---|---|---|
| `archive/task/a2-backup-dashboard-release` | `99417a7` | Backup status dashboard on the deployed API baseline (OD-02 Stage B candidate) | candidate, not deployed |
| `archive/task/a2-od02-backup-release` | `d63b5fc` | Full PostgreSQL backup on the installed backup image (OD-02 candidate) | candidate, not deployed |
| `archive/task/a2-npm-migration` | `e316f35` | Inactive centralized NPM migration plan and templates (AQ #12, paused) | awaiting QA |
| `archive/task/a8-ui1-completion` | `2d86cde` | UI-1 completion (`c598b23`) and its docs (AQ #11) | awaiting QA |
| `archive/task/a8-ui1-release` | `3ac0653` | UI-1 release candidate on `52ebfc2` (image `v03.5.0-ui1-rc1`, RELEASE_STATUS §6a) | awaiting QA and deployment approval |
| `archive/task/a3-docker-first-architecture` | `1e93f94` | OD-20 documentation | integrated (merge `1eb4656`) |
| `archive/wip/a2-full-backup-external-proxy` | `ee9f08f` | Previously uncommitted `full_backup.py` and test change (`external_proxy_recovery`), on `e316f35` | unreviewed |
| `archive/wip/ic2b-compat-test` | `e5d9c93` | Previously uncommitted `test_factory_compat.py` change from two ic2b worktrees, on `606c23d` | unreviewed |

Historical `techi/*` branches deleted locally were already covered by their `archive/techi/*` tags (section above).

**Remote branches awaiting operator deletion** (deleting GitHub branches is operator-only, GOVERNANCE §7):
`task/a2-npm-migration`, `task/a3-docker-first-architecture`, `task/a8-ui1-completion`, `task/a8-ui1-release`.
Each is preserved by the tag of the same name above.
