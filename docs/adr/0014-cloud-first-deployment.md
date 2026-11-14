# ADR-0014: Cloud-first deployment on one Linode VM with Docker Compose

- Status: **Accepted** (2026-11-14, TECHI Agent Quant Phase 3.1B closure). Proposed the same
  day in the Phase 3.1B architecture review.
- Date: 2026-11-14
- **Operator approval record.** The operator approved:
  - the cloud-first direction (Phase 3.1B brief);
  - the five architecture decisions in the Phase 3.1B closure instruction of 2026-11-14:
    OD-2 Frankfurt, OD-4 public HTTPS with auth + mandatory TOTP + IP restrictions, OD-5
    protected host-file KEK, OD-6 encrypted off-site backups plus Linode VM snapshots, and
    OD-7 email alerts.

  That instruction directs that this ADR be marked Accepted if no unresolved architecture
  blocker remains; the review below found none.
- **Scope of acceptance.** It accepts the *architecture*. It does **not** authorise
  implementation, provisioning, deployment, commits, pushes, merges or any paid AI call. Each
  subphase (3.2a, 3.2b, 3.3 …) needs its own explicit approval.
- Supersedes: Phase 3.1 decision D-19 (Windows single host, loopback only) as the production
  target. D-19 stays in the decision log as the record of the local/development setup.
  Amends D-03, D-05, D-06 and D-07 (see Consequences).
- Details: `docs/phase-3/CLOUD_ARCHITECTURE.md` and the documents it links;
  `docs/phase-3/DECISIONS.md` D-26 … D-44.

## Context

Phase 3.1 approved running everything (MT5 terminal, gateway, API, dashboard, Binance
adapter, CLI agents) on one Windows machine, bound to loopback (Q6). The operator now wants one
web platform, used from macOS, Windows and mobile browsers, with Binance data and crypto paper
trading running 24/7, a central database, and no installation on user machines. The target
infrastructure is Akamai Linode with Docker.

Constraints found in the repository (`edc9d9c`):
- The API is one stateful process (in-process monitors, analysis executor, SSE state).
- There is no authentication, no Host/Origin check, and `/health` is detailed and public.
- Secrets come only from environment variables.
- The MetaTrader5 package is Windows-only.
- CLI agents run with `shell=True` on Windows.
- No Docker artefacts exist.

## Options

1. **Keep the Windows single host** and expose it through a tunnel. It needs no new
   infrastructure, but availability depends on a desktop PC, the Windows user's keyring and
   CLI sign-ins, and the dashboard would be published from a home machine.
2. **One Linode VM with Docker Compose** (proxy, api, postgres, one-shot migrate/backup),
   with MT5 on a Windows host reached through WireGuard and AI through official APIs.
3. **Kubernetes (LKE) or managed services per component** (managed DB, separate workers,
   queue). Rejected for a single operator: the operational surface is much larger, and no
   workload requires it.
4. **Everything on Linux including MT5 under Wine.** Not production-ready without evidence.
   Kept as a proof of concept (Phase 3.7).

## Decision

Option 2, with the operator's approved choices:

- **Region:** one Shared Linode in **Frankfurt** (4 GB to start, 8 GB from Phase 3.6). A
  mandatory no-key Binance reachability test from the real VM (Phase 3.2b) **blocks Binance
  activation and triggers a region review if it fails** (OD-2).
- **Containers:** Docker Compose with a minimal service set. Only the Caddy proxy publishes
  ports (80/443). PostgreSQL is the authoritative database on an internal network.
- **Access:** public HTTPS with operator authentication, **mandatory TOTP** and IP
  restrictions. A dark launch admits only allowlisted IPs, and an admin network is required
  for sensitive actions afterwards. Secure cookies, CSRF, Host/Origin validation, rate
  limits, an explicitly trusted reverse proxy, no public detailed health and no public Swagger
  (OD-4).
- **Secrets:** files (Compose secrets), never environment variables. A **protected host-file
  KEK** outside PostgreSQL, Git and images, mounted only into `api`. It is not
  hardware-backed protection (OD-5).
- **Backups:** age-encrypted off-site PostgreSQL dumps (authoritative, independent of the
  Linode account) **plus Linode VM snapshots** as an additional recovery layer. The
  snapshots knowingly contain the KEK together with the database files (OD-6).
- **Alerts:** email through a host alert agent and an HTTPS email API, with an independent
  off-VM path for whole-VM outages (OD-7).
- **AI:** official metered APIs in the cloud; no subscription CLIs.
- **MT5:** the existing Windows gateway over WireGuard.
- **Delivery:** manual, digest-pinned deployments.

## Architecture-dependency review at acceptance

| Dependency | Status |
|---|---|
| Phase 3.1 approvals Q1–Q4 (auth, dependencies, read-only Binance keys, paper defaults) | still valid. Q2 amended (`keyring` withdrawn), Q1 amended (TOTP, `__Host-` cookie) |
| ADR-0004 (Windows gateway, rest on any platform) | consistent; reaffirmed |
| ADR-0010/0011/0012 (execution lock, confirmed paid analysis, DEMO-only gateway) | unchanged and required |
| ADR-0013 (freshness/provenance) | **remains Proposed** (REVISE). Needed before Phase 3.4, not for this ADR |
| Existing code reuse (gateway, client, Alembic/PostgreSQL, build metadata) | verified in the repository audit |

**Unresolved technical assumptions.** None is an architecture blocker: each has a validation
test and a defined consequence if it fails.

| Assumption | Validation | If it fails |
|---|---|---|
| Binance public data reachable from Frankfurt | T-BINR-01 on the VM (3.2b) | Binance activation blocked; region review (Milan/Stockholm) |
| Compose file secrets keep host ownership/mode; other containers cannot read them | T-SEC-C02 locally (3.2a) and on the VM (3.2b), before the credential store depends on it | adjust the mount design (root-owned mount + privilege drop) before implementation |
| Caddy replaces client `X-Forwarded-*` | T-PROXY-02 (3.2a) | explicit header stripping in the Caddyfile |
| Docker bridge → host WireGuard routing; peer source IP preserved for the admin network | T-NET-03, T-ADM-02 | host routing/iptables changes; WireGuard-only admin path |
| Linode console reachable when SSH is firewalled (recovery path) | checked in 3.2b | the Cloud Manager firewall edit remains the recovery path |
| PostgreSQL consistency of a snapshot restore | drill D6 with the pre-snapshot dump | snapshot layer limited to host state; DB from off-site dumps |
| Resource estimates (4 GB) | T-OPS-01 | earlier resize to 8 GB |
| Email delivery (provider, SMTP restrictions) | T-ALERT-01..08 | another provider; SMTP unblock via Linode Support |

## Consequences

- **Superseded or amended:**
  - D-19 (production target).
  - D-05: the KEK moves from the OS keyring to the host-file provider. The envelope format and
    fail-closed rules are kept.
  - D-06: `keyring` withdrawn.
  - D-07: CLI accounts are local-only.
  - D-03: `__Host-` cookie, `Secure` always, mandatory TOTP.
  - The `serve` bind policy (D-42).
  - The Phase 3.1B recommendation to leave Linode Backups off, overridden by OD-6 and kept in
    D-38 for traceability.
  - The roadmap, restructured (3.2a/3.2b … 3.8). The planned ADRs 0014–0016 become 0015–0017.
- **Kept:**
  - The execution lock (`BROKER_WRITES_LOCKED = True`).
  - DEMO-only, read-only MT5.
  - Read-only Binance keys, verified fail closed.
  - Operator-confirmed paid analysis with no retries.
  - Engine isolation and evidence-based backfill.
  - No live trading or real order execution.
- **Costs:**
  - About $35/month of infrastructure at the start, including snapshots (about $65/month on
    8 GB).
  - The email provider (likely free/low tier; unverified).
  - Metered AI usage under per-account budgets.
  - An optional Windows VPS (price unverified).
- **Risks accepted with controls:**
  - Internet exposure of the login page: dark launch, TOTP, admin network.
  - Binance regional restrictions: the blocking gate.
  - KEK and data on the same VM and in the same snapshots: Linode account 2FA, no stored API
    tokens, read-only exchange keys, rotation of source credentials after a compromise.
    Off-site dumps stay independent.
  - MT5 availability depends on a separate Windows host: reported honestly, never guessed.
- **Not authorised by this ADR:** creating any Linode resource, deploying, pushing, merging,
  committing, or any paid AI call.
