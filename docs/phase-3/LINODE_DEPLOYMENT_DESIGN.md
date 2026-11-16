# Linode Deployment Design (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14).** *(Corrected R5-B10, 2026-11-16:
  the VM exists since 2026-11-15, D-53; the sentence that follows describes 2026-11-14.)*
  No Linode resource had been created then. Provisioning needs separate operator approval at the start of Phase 3.2b
  (PHASE_3_REVISED_ROADMAP). Region **Frankfurt approved** (OD-2), subject to the blocking
  reachability gate in §2.
- Decisions: [D-26, D-27, D-28, D-30](DECISIONS.md#d-26).
- **Update 2026-11-15 ([D-53](DECISIONS.md#d-53)):** the operator has created the VM in
  **Frankfurt** (1 vCPU / 1 GB / 25 GB for now; resize to 4 GB later). A read-only audit
  was run on it. No TECHI component is deployed, and 3.2b is still not authorized. The edge
  proxy is **Nginx Proxy Manager** instead of Caddy. Its consequences for this design are
  listed in D-53.

---

## 1. Shape of the deployment

One Linode Compute Instance runs the whole Compose project (DOCKER_TOPOLOGY). MT5 runs on a
separate Windows host reached through ZeroTier (D-54; MT5_CLOUD_OPTIONS). There is no Kubernetes,
no load balancer and no managed database:

- **Single operator, single tenant.** One administrator, a handful of sessions, two Binance
  symbols on M15, eight MT5 instruments, AI analysis that the operator confirms run by run.
  Nothing here needs more than one VM.
- **Managed PostgreSQL** (Linode Managed Databases) was considered. It is not recommended
  initially: it costs more than the whole VM at this scale (price not verified in this
  review), and it puts the database on a network path that needs its own allowlist. It is
  the upgrade path if the operator later wants provider-run HA and PITR (§6).
- **LKE (Kubernetes)**: rejected. It adds a control plane, ingress, secret and storage
  abstractions with no requirement that needs them.

## 2. Region

| Criterion | Requirement |
|---|---|
| Binance access | `data-api.binance.vision`, `data-stream.binance.vision` and (optional) `api.binance.com` must answer from the VM's IP without HTTP 451/403. |
| Operator eligibility | The operator's own Binance account must be permitted where the operator resides. That is an account question, not a server one, and TECHI cannot verify it. |
| Latency | Operator browser ↔ VM and VM ↔ Windows gateway; the operator works in CET (commit timestamps +01:00). |
| Data residency | EU region keeps operator data in the EU. |

**Verification status.** Binance's API docs state that the data-only hosts "do not require
any authentication … and serve only public market data" (developers.binance.com, Market Data
Only FAQ, last modified 2026-11-12). The same docs **do not document** HTTP 451 or geographic
blocking; the general API page lists only 403 (WAF), 418 (IP ban) and 429 (rate limit).
Binance's Terms page did not return its body text during this review, so **the current
restricted-location list is unverified**. Community reports (Binance developer forum, Linode
community, Vercel community) describe 451 responses from US-located and some datacenter IPs,
and quote Terms that list the United States and Ontario. Separately, Binance withdrew from
the Netherlands in 2023 (prior public reporting; not re-verified today).

**✅ Approved (OD-2, D-27): Frankfurt.** Binance connectivity from Frankfurt is **not yet
proven**. The following no-key, public-market-data reachability test (T-BINR-01) is
**mandatory** on the actual VM in Phase 3.2b, before any work depends on the region:

```bash
# Run on the newly created VM (Phase 3.2b), before any Binance work. Public, no key, weight 1-20.
for url in \
  https://data-api.binance.vision/api/v3/ping \
  https://data-api.binance.vision/api/v3/time \
  "https://data-api.binance.vision/api/v3/exchangeInfo?symbols=%5B%22BTCUSDT%22,%22ETHUSDT%22%5D" \
  https://api.binance.com/api/v3/ping; do
  printf '%s -> ' "$url"; curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 "$url"
done
# Expect 200 for all. 451 or 403 => stop; delete the VM and try the next region.
```

The WebSocket check (`wss://data-stream.binance.vision/ws/btcusdt@kline_15m`, read three
messages and close) runs in the same step through a one-off container. Record the region,
IPv4/IPv6 and results in the Phase 3.2b report.

**Result, 2026-11-15 (D-53):** HTTP part **PASS** from the Frankfurt VM: all four URLs
returned 200. The WebSocket part is **Pending**. T-BINR-02 still repeats the check in 3.4.

**Gate semantics.**
- **Any failure blocks Binance activation.** No Binance connection may be enabled in the
  Configuration Center, and Phase 3.4 does not start.
- It also triggers a **region review**: re-test from Milan or Stockholm on a temporary
  hourly VM, then the operator decides. Moving costs little at that point, because the
  staging DB is disposable.
- A pass is recorded with the date, because Binance's restrictions can change. T-BINR-02
  repeats the check in 3.4.
- If the operator's own account is ineligible, the private-account feature stays off, while
  public market data and paper trading continue.

## 3. Resource estimate

Assumptions: Ubuntu 24.04 LTS, Docker Engine + Compose v2; images are built in CI, not on the
VM; one uvicorn worker; two Binance symbols (one combined WS stream); MT5 polled every 10 s
for eight instruments; analysis runs are operator-confirmed (single digits to tens per day);
AI inference is remote (no local model, no CLI in the image). Figures are **estimates to be
replaced by measurements** in Phase 3.2b (T-OPS-01).

| Component | Steady RSS | Peak | CPU (steady) | Basis |
|---|---|---|---|---|
| Ubuntu + sshd + journald + unattended-upgrades | 250–350 MB | 400 MB | ~0 | typical minimal server |
| dockerd + containerd + shims | 120–200 MB | 250 MB | ~0 | per-daemon baseline |
| ZeroTier (`zerotier-one`, D-54) | ≈ 10–30 MB (estimate, to measure) | — | ~0 | user-space daemon (WireGuard was a kernel module, < 5 MB) |
| proxy (Nginx Proxy Manager, D-53) | ≈ 105 MB (measured 2026-11-15, idle, no proxy host) | ≈ 150–200 MB (estimate) | ~0 | nginx + Node.js admin backend in one container (Caddy was estimated at 30–60 MB) |
| api (Python 3.13, FastAPI, SQLAlchemy, numpy, legacy modules, openai SDK) | 250–450 MB | 800 MB (analysis with 4 provider threads, 100-bar contexts, JSON) | 2–10 % of 1 vCPU | imports + in-memory snapshots |
| Binance WS + REST inside api | +30–80 MB | +120 MB (gap backfill of 1,000 candles) | < 5 % | 2 streams × 2 symbols |
| postgres (`shared_buffers=256MB`, `max_connections=30`) | 300–500 MB incl. page cache use | 900 MB (pg_dump, VACUUM) | < 5 % | small DB, mostly cached |
| backup one-shot (pg_dump + age + S3 upload) | 0 | 150 MB | 1 vCPU for seconds | runs every 6 h |
| **Total** | **≈ 1.0–1.6 GB** | **≈ 2.5–2.8 GB** | well under 1 vCPU | — |

**What does not fit in 4 GB:** building images on the VM (Node + Vite + uv ≈ 1.5–2 GB);
running Node-based CLI runtimes for several concurrent calls (several hundred MB each);
MT5 + Wine (≈ 1–1.5 GB; it would go on a separate PoC VM anyway). None of these is part of the
recommended design.

**Disk (80 GB on the 4 GB plan).**

| Item | Size | Growth |
|---|---|---|
| OS + Docker engine | 5–8 GB | slow |
| Images, keeping 3 releases for rollback | 2–4 GB | pruned to N=3 |
| `market_candles` (2 symbols × M15, 96/day each) | < 30 MB/year | negligible |
| `market_snapshots` (capped, `MAQ_API_SNAPSHOT_RETENTION=50000`) | < 100 MB | capped |
| `system_events` (capped 20,000) | < 50 MB | capped |
| `analysis_runs` + `agent_outputs` (prompt ≈ 25 KB, outputs, provenance; 4 agents × 50 runs/day as an upper planning figure) | ≈ 5–6 MB/day ≈ 2 GB/year | **main growth** |
| `config_audit_events`, paper ledger | < 50 MB/year | slow |
| PostgreSQL WAL (`max_wal_size=1GB`) | ≤ 1–2 GB | bounded |
| Container logs (json-file, 10 MB × 5 per container) | ≤ 200 MB | bounded |
| Local backup staging | ≤ 1 GB | deleted after upload |
| **Total year 1** | **≈ 12–18 GB** | ample headroom |

**Network.** Binance WS ≈ a few KB/s (< 15 GB/month), MT5 polling over ZeroTier < 5 GB/month (more if the path is relayed),
AI calls ≈ 25–40 KB per call, dashboards < 5 GB/month, backups < 10 GB/month. The 4 TB
monthly transfer of the 4 GB plan is not a constraint. Egress overage is US$0.005/GB.

## 4. VM options and recommendation

Prices from the official Akamai pricing pages (fetched 2026-11-14; `linode.com/pricing`
redirects to `akamai.com/cloud/pricing`; the pages show no "last updated" date and note that
**some plans are priced differently by region**):

| Plan | vCPU | RAM | SSD | Transfer | $/month | $/hour | Backups add-on |
|---|---|---|---|---|---|---|---|
| Shared Linode 2 GB | 1 | 2 GB | 50 GB | 2 TB | 12.00 | 0.018 | 2.50 |
| **Shared Linode 4 GB** | 2 | 4 GB | 80 GB | 4 TB | **24.00** | 0.036 | **5.00** |
| **Shared Linode 8 GB** | 4 | 8 GB | 160 GB | 5 TB | **48.00** | 0.072 | **10.00** |
| Shared Linode 16 GB | 6 | 16 GB | 320 GB | 8 TB | 96.00 | 0.144 | 20.00 |
| Dedicated G6 4 GB / 8 GB | 2 / 4 | 4 / 8 GB | 80 / 160 GB | 4 / 5 TB | 36 / 72 | — | — |

| | 2 vCPU / 4 GB | 4 vCPU / 8 GB |
|---|---|---|
| Fits the steady state | yes, ≈ 2.4–3.0 GB headroom | yes, large headroom |
| Fits the peaks (dump + analysis + VACUUM at once) | yes, ≈ 1.2 GB headroom | yes |
| On-VM image builds, CLI runtimes, Wine | no | marginal / yes |
| OOM risk | low with memory limits (DOCKER_TOPOLOGY §4) and a 1 GB swap file | very low |
| Monthly (compute + backups) | $29 | $58 |

**Recommendation (D-28):** start on **Shared Linode 4 GB** for Phases 3.2–3.5. That covers the
foundation, Configuration Center, Binance data and paper trading with no paid AI. **Resize to
Shared 8 GB at the Phase 3.6 gate** (AI workload), or earlier if any trigger fires:

- steady memory (excluding page cache) above 70 % for 24 h, or any OOM kill;
- steady CPU steal above 10 % or load above 1.5 for 1 h;
- the operator enables a CLI runtime or more than two concurrent providers;
- disk above 70 %.

Linode resizes up in place (with a reboot and a disk resize). Resizing down needs the disk
to fit the smaller plan, which is why starting small is the reversible choice. Shared CPU is
enough: the workload is I/O-bound and inference is remote. Dedicated CPU is only the answer to
measured steal.

## 5. Monthly cost model

| Item | 4 GB start | 8 GB (from 3.6) | Verified? |
|---|---|---|---|
| Linode compute | 24.00 | 48.00 | ✅ official page |
| Linode Backups add-on (**approved**, OD-6; CLOUD_OPERATIONS §2.3) | 5.00 | 10.00 | ✅ official page |
| Object Storage (base, 250 GB + 1 TB transfer included) | 5.00 | 5.00 | ✅ official page ($0.02/GB above 250 GB) |
| Block Storage | 0 (not needed) | 0 | ✅ $0.10/GB-month if ever added |
| Cloud Firewall, VLAN | 0 | 0 | ✅ "no additional charge" (Akamai product pages) |
| Domain name | ≈ 1–2 (≈ $10–20/year) | ≈ 1–2 | ⚠ registrar-dependent, unverified |
| TLS certificates (Let's Encrypt via NPM, D-53) | 0 | 0 | ✅ |
| Monitoring (Linode alerts + free external uptime ping) | 0 | 0 | ⚠ third-party free tiers change |
| Email alert provider (HTTPS API, alert volume only; OD-7) | ≈ 0–15 | ≈ 0–15 | ⚠ provider not chosen; pricing unverified |
| Container registry (GHCR private) | 0–? | 0–? | ⚠ storage quota/pricing unverified; fallback `docker save \| ssh docker load` costs nothing |
| **Infrastructure subtotal** (with snapshots; email at the low end) | **≈ 35–36** | **≈ 64–65** | |
| Windows VPS for MT5 (optional; a Windows license is included by VPS vendors) | ≈ 15–45 | ≈ 15–45 | ⚠ unverified range; $0 if the existing Windows PC is used |
| Wine PoC VM (temporary, hourly 4 GB, e.g. 40 h) | ≈ 1.50 one-off | — | ✅ hourly price |
| **AI API usage** | metered, see below | metered | see CLOUD_AI_RUNTIME §4 |

**AI: subscription vs metered.** A ChatGPT or Claude subscription is a flat consumer fee for
the vendor's own apps and CLIs. It is **not** used by the cloud runtime (CLOUD_AI_RUNTIME §3).
The cloud runtime uses API keys that are **billed per token** to the key owner. Planning figures
(one provider call ≈ 8k input tokens measured from the prompt size, 1–3k output tokens
including thinking; Anthropic rates cached 2026-11-03):

| Model | $/call (8k in, 3k out) | 20 confirmed runs/day | Automated M15 on 4 instruments (384 calls/day) |
|---|---|---|---|
| Claude Opus 5.5 ($4 / $20 per MTok) | ≈ 0.092 | ≈ $55/month | ≈ $1,060/month |
| Claude Sonnet 5.5 ($2 / $10) | ≈ 0.046 | ≈ $28/month | ≈ $530/month |
| Claude Haiku 5.5 ($0.10 / $0.50) | ≈ 0.0023 | ≈ $1.40/month | ≈ $27/month |
| OpenAI (Codex models) | price not verified in this review | — | — |

The last column shows why automated, unconfirmed analysis stays out of scope (ADR-0011): the
per-run confirmation is also the cost control. Per-account monthly budgets are enforced
before a call (CLOUD_AI_RUNTIME §6).

## 6. Upgrade path

1. Resize the shared plan (4 → 8 → 16 GB) in place.
2. Move PostgreSQL to a Block Storage volume (independent of the VM disk) if the disk becomes
   a constraint or for faster VM replacement.
3. Split `market-data` + paper into their own container (DOCKER_TOPOLOGY §1.2 criteria).
4. Replace `pg_dump`-only backups with WAL archiving (pgBackRest or WAL-G to Object Storage)
   to reach an RPO of minutes (CLOUD_OPERATIONS §2.4).
5. Linode Managed Databases for PostgreSQL if provider-run HA/PITR is wanted (price to verify).
6. A second VM only for an isolated workload (Wine PoC, CLI sandbox), never for the core app.

## 7. Host baseline (applied in Phase 3.2b)

> **State on 2026-11-15 ([D-53](DECISIONS.md#d-53)):** the VM does not yet meet this baseline.
> The open items are kept in the operator's notes, not in this public repository. Host
> hardening is the operator's own work. `"userland-proxy": false` has been applied. The proxy
> is NPM, forwarding directly to the api (D-53, topology b), so the `Caddyfile` does not apply
> to the VM.

- Ubuntu 24.04 LTS image; `unattended-upgrades` for security updates with **no automatic
  reboot**. The operator reboots in a maintenance window.
- A non-root admin user with SSH key only; `PermitRootLogin no`, `PasswordAuthentication no`;
  Linode Lish console as the break-glass path. The Linode account has 2FA.
- **Cloud Firewall** (Linode, applied at the network edge): inbound 443 and 80 (80 only for
  ACME/redirect); 22 from the operator's current IPs only; no tunnel port (ZeroTier connects outbound on UDP
  9993, D-54; opening `9993/udp` is optional and only helps a direct path); default deny. Outbound: allow (needed for
  Binance, AI APIs, ACME, Object Storage, OS updates).
- **Docker bypasses `ufw`** for published ports, so the host firewall cannot be the only
  filter. That is why the design (a) publishes only the proxy's ports and (b) relies on the
  Cloud Firewall at the edge.
- Docker daemon: `"live-restore": true`, `"userland-proxy": false`, default log driver
  `json-file` with `max-size`/`max-file`, `"no-new-privileges": true`; no TCP socket.
- **Dark launch:** the Cloud Firewall admits 443/80 only from the operator allowlist until the
  CLOUD_SECURITY §2.1 gate passes (OD-4). Allowlist management and travel access: CLOUD_SECURITY §2.9.
- **Boot:** `docker.service` enabled; a `techi.service` unit starts the Compose project after
  Docker, the network and `zerotier-one.service` (D-54); the KEK is read from the host file with no manual
  step (CLOUD_SECURITY §4.3).
- **Outbound SMTP** (25/465/587) may be restricted on the account (Akamai "Send email" docs);
  the alert design uses the provider's HTTPS API, so no unblock is needed (CLOUD_OPERATIONS §5.1).
- **Linode account:** TOTP 2FA, scratch code offline, no SSO login, no stored API tokens on
  the VM (CLOUD_OPERATIONS §2.3).
- Swap: 1 GB swap file with `vm.swappiness=10` (a cushion against OOM, not capacity).
- Time: `systemd-timesyncd` (Binance signed calls need a skew below 5 s; D-10).
- Directory layout: `/opt/techi/` (compose files, `.env` without secrets; no Caddyfile on the
  VM since D-53, because NPM keeps its config in the `npm_data` volume),
  `/etc/techi/secrets/` (root:root 0700; files owned by the container UIDs, 0400),
  Docker volumes for data.
