# MT5 in a Cloud-First Deployment (Phase 3.1B)

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** The Wine PoC on a disposable Linode
> (§3.1, §6) is replaced by a DEMO PoC in the single on-premises Ubuntu VM while it is
> pre-production (ADR-0016 Revision 2). D-34 and ADR-0004 remain in force until ADR-0016 is
> accepted. ADR-0016 and ADR-0017 Revision 2 are **Proposed** drafts; nothing is accepted,
> installed or deployed. The original text below is unchanged.

- Status: **Architecture accepted (ADR-0014, 2026-11-14).** Nothing is implemented or connected.
  Decisions: [D-34, D-35](DECISIONS.md#d-34).
- Invariants: the MT5 engine is **read-only** and **DEMO-only**; `BROKER_WRITES_LOCKED = True`;
  gateway write routes answer 403; the MT5 password never leaves the MT5 host (D-08).

---

## 1. Requirement

MT5 appears in the TECHI dashboard as a first-class engine (quotes, bars, account, positions,
freshness, analysis), so the operator needs no separate MT5 UI for routine analysis. The
MetaTrader5 Python package talks to a **running MT5 terminal** over local IPC, and its wheels
exist **only for Windows** (`pyproject.toml` marker `sys_platform == 'win32'`). The terminal
itself is a Windows application.

## 2. Option A — Windows MT5 gateway (existing code)

The MT5 terminal and `maq-gateway` (`services/mt5-gateway`) run on a Windows machine: the
operator's existing PC or a Windows VPS. The cloud api reaches it over a private tunnel.

| Aspect | Assessment |
|---|---|
| Code reuse | **Full.** Gateway (DEMO-only, writes 403, bearer token, private bind, optional TLS, server clock and offset detection) and api client (`Mt5GatewayBroker`, `MarketMonitor` with backoff, freshness, symbol resolution, diagnostics) exist and are tested, including against the real gateway app on a local socket. |
| Changes | small: classify the tunnel CIDR as encrypted (`services/endpoint.py`); bind the gateway to the tunnel address (ZeroTier since D-54); one token per gateway connection in the credential store (3.3); topology `cloud` |
| Reliability | as good as the Windows host. Windows Update reboots and terminal restarts are the main interruptions |
| Gateway authentication | **D-54:** ZeroTier member authorization (controller-managed) + gateway TLS with a pinned certificate (recommended under ZeroTier) + bearer token (≥ 16 chars, constant-time compare). *Was: WireGuard peer key.* |
| Connectivity | **D-54:** both sides connect outbound to ZeroTier (UDP 9993) and punch through NAT, with relays as fallback, so **neither side needs an inbound port**. *Was: Windows initiates the WireGuard handshake.* HTTP requests then flow api → gateway inside the tunnel |
| Heartbeats | ZeroTier peer liveness (transport, D-54) + the api's existing 10 s poll of `/status` and ticks (application) |
| Reconnection | ZeroTier reconnects automatically (D-54); `MarketMonitor` already implements backoff and the `rejected`/`unreachable` states |
| Data freshness | existing classifier with the gateway's server clock (`--server-offset-hours auto`) |
| Failure recovery | gateway down → MT5 engine `unreachable`, quotes `unavailable`, MT5 analysis refused (`no_data`); Binance and paper continue; nothing is guessed |
| Cost | existing PC: $0 hosting (electricity; availability depends on the PC staying on). Windows VPS: ≈ $15–45/month (**unverified range**; Linode does not offer Windows images as a standard product) |
| Windows updates/restarts | set Active Hours and a maintenance window; run the gateway as a scheduled task "at log on" for the user that owns the terminal session (the gateway prefers the logged-in terminal); auto-logon only on a dedicated VPS, never on a shared PC; the dashboard shows the outage honestly |

**Exposure.** The gateway binds only to its ZeroTier address (static, D-54); `bind_problem()`
already refuses `0.0.0.0` and public addresses. The Windows firewall admits TCP 8765 only from
the VM's ZeroTier address on the ZeroTier adapter. Nothing is opened on the public interface of the
Windows host.

## 3. Option B — MT5 under Wine on Linux/Docker

**What is documented.** MetaQuotes' help pages describe running the MT5 platform on Linux
**through Wine** and provide an install script. MT5 build 2085 announced Python integration
and Market/Signals support in Wine. The MetaTrader5 Python package runs inside a **Windows
Python installed in the Wine prefix**, not natively on Linux. Linux-native access is only
available through **third-party bridges** such as `mt5linux` (Wine + RPyC + a server process
inside Wine). Community reports show it working with specific versions; there is no vendor
support statement.

| Aspect | Assessment |
|---|---|
| Compatibility | terminal under Wine: documented by MetaQuotes; Windows Python + MetaTrader5 under Wine: community-reported; container packaging: community images only |
| Terminal initialisation | first start needs the GUI installer and broker selection; headless needs Xvfb (virtual display) |
| Login persistence | terminal stores the login in its profile inside the Wine prefix → needs a persistent volume; the MT5 password would live in the cloud (violates D-08 unless DEMO-only and accepted explicitly) |
| Headless operation | Xvfb + a window manager-less session; terminal updates may show dialogs that block headless runs |
| Data access | if the gateway runs in Wine Python, the existing HTTP API is reused unchanged (B1 below) |
| Memory | Wine + terminal + Windows Python ≈ 1–1.5 GB (estimate) |
| Restart behaviour | terminal auto-update and Wine prefix state are the main risk; unknown until measured |
| Package compatibility | `pydantic-core`, `uvicorn` etc. must have `win_amd64` wheels that run under Wine's Python; to be proven |
| Security | Wine runs Windows binaries in the container; RPyC (B2) exposes **remote Python object access** and must never leave the container's loopback; the image would include a broker terminal with stored credentials |
| Operational risk | high: every MT5 terminal update can break the setup; debugging needs GUI access (VNC) |
| Licensing / broker | MT5 terminal licence terms and the broker's terms for running the terminal on servers must be read; MetaQuotes-Demo is a demo server, real brokers may restrict VPS/IP usage. **Not verified.** |

**Verdict:** not production-ready. Worth a time-boxed **proof of concept** in Phase 3.7, never
on the production VM.

### 3.1 Proof-of-concept design (Phase 3.7, not implemented now)

- **Where:** a disposable hourly Linode (Shared 4 GB, ≈ $0.036/h) in the production region,
  deleted after the test; a separate Cloud Firewall admitting only SSH from the operator.
- **Variant B1 (preferred):** Wine prefix with Windows Python 3.11/3.13 + MetaTrader5 +
  the **existing `maq-gateway`**, running under Xvfb. The gateway binds to `127.0.0.1` in the
  container; the test harness reaches it through `docker exec` or an SSH tunnel. Reuses the
  tested HTTP contract.
- **Variant B2 (fallback):** `mt5linux`-style RPyC bridge with the server bound to
  container loopback only; a Linux-side adapter implementing the `Broker` read methods.
- **Account:** a **fresh MetaQuotes-Demo account** created for the PoC, never the operator's
  real or main demo credentials.
- **Acceptance criteria (all required):** (1) cold start to first tick ≤ 5 min without manual
  GUI steps after the initial setup; (2) 72 h continuous run with ≥ 99 % successful 10 s polls
  during market hours; (3) survives `docker restart` ×10 and a VM reboot without re-login;
  (4) survives a terminal auto-update or the update can be pinned/disabled; (5) bars and ticks
  match a Windows reference gateway for the same symbols and times (values identical, times
  within 1 s after offset correction); (6) memory ≤ 1.5 GB steady; (7) the gateway contract
  tests (`services/mt5-gateway/tests`) pass against it; (8) no listener outside container
  loopback (scan); (9) licence/broker terms reviewed.
- **Outputs:** a PoC report with measurements, the exact versions (Wine, terminal build,
  Python, MetaTrader5 package), and a go/no-go recommendation. Nothing merges into the
  production compose file on a "go" without a separate ADR.

## 4. Option C — direct broker API instead of the terminal

The current account is on **MetaQuotes-Demo** (gateway docstring, operator setup). MetaQuotes
offers no retail REST/FIX API for its demo server, and the MT5 Manager/Server APIs are licensed
to brokers, not to retail clients. **Option C is therefore not feasible for the current
broker.**

It becomes feasible only if the operator moves to a broker that provides its own API. That
would be a different engine (`engine_id` other than `mt5`), because instruments, sessions,
fills and the account model would come from that broker, not from MT5. Information needed
before evaluating any broker:

| Required information | Why |
|---|---|
| API type (REST/WebSocket/FIX), auth method, sandbox/demo availability | adapter design and testability |
| Read-only key scopes and whether they can be verified programmatically | the fail-closed read-only policy used for Binance (D-10) |
| Instruments and symbol naming vs the MT5 symbols in use (XAUUSD, majors) | continuity of history and analysis |
| Market-data entitlement and redistribution terms | showing data in a dashboard |
| Rate limits, server location, geographic restrictions | Linode region compatibility |
| Account data (balance, positions) endpoints | read-only account panel |
| Regulatory status and jurisdiction | operator eligibility |

## 5. Secure cloud-to-MT5 connectivity (for Option A)

| Criterion | WireGuard (host-level, self-managed) — **recommended** | Tailscale (WireGuard + coordination service) | Outbound authenticated gateway connection (gateway dials WSS to the api) |
|---|---|---|---|
| Authentication | static Curve25519 peer keys; each peer pinned by public key | device keys managed by the coordination server; ACLs; optional tailnet lock | mTLS or token on a new public API endpoint |
| Encryption | ChaCha20-Poly1305, built in | same (WireGuard) | TLS |
| Replay protection | built in (counters + handshake) | built in | must be designed (nonces/timestamps on each message) |
| Gateway identity | the peer's public key and tunnel IP | node identity + tailnet name | client certificate or token |
| Credential rotation | manual: generate new keypair, update peer, restart; documented runbook, every 12 months or on suspicion | automatic key expiry/rotation | token/cert rotation code |
| Firewall rules | Linode: 51820/udp open (silent to unauthenticated packets). Windows: no inbound rule (it initiates) | **no inbound port on either side** | Linode: only 443 (already open); Windows: none |
| Network interruption | re-handshake within seconds after connectivity returns; keepalive 25 s through NAT | same, plus DERP relays when UDP is blocked | reconnect logic to build |
| Third-party trust | none | the coordination service can add nodes unless tailnet lock is enabled | none |
| Code changes | none in the gateway; tunnel CIDR classification in the api | none (endpoint policy already recognises 100.64/10 and `*.ts.net`) | **large**: reverse request multiplexing, a new public endpoint and new auth; inverts the existing tested client/server roles |
| Observability | `wg show` (latest handshake, bytes); a host timer exports the handshake age as a system event | admin console + `tailscale status` | custom |
| Fit | best balance of simplicity, no third party, existing code | best convenience; acceptable alternative | rejected for Phase 3 |

> **Superseded by D-54 (2026-11-15): the operator chose ZeroTier.** It is not in the table
> above. Compared with WireGuard: no inbound port on either side (like Tailscale), its own
> encrypted protocol (not WireGuard), and a **third-party controller** that authorizes members
> and assigns IPs (like Tailscale's coordination server). The required mitigations are in
> D-54: private network, static member IPs, a VM-side `zt*` filter, and gateway TLS pinning.
> The paragraph below is kept for traceability.

**Recommendation (D-35): host-level WireGuard**, `10.77.0.0/24`, Linode `10.77.0.1`, Windows
gateway `10.77.0.2`, one peer per gateway. The api container reaches `10.77.0.2:8765` through
the host route (T-NET-03). An iptables `DOCKER-USER` rule allows `10.77.0.0/24` only from the
`edge` bridge subnet, so the proxy and postgres cannot reach the gateway (T-NET-04). Tailscale
is an acceptable alternative if the operator prefers no open UDP port (open decision OD-3).

Layered on top of the tunnel (no change to the gateway): the bearer token (stored in the
credential store from 3.3; rotated by changing it on both sides); optional gateway TLS
(`--ssl-certfile`) if defence in depth is wanted; the DEMO-only check and write 403 unchanged.
**Observability:** gateway peer not seen by `zerotier-cli peers` for > 3 min (D-54; was: handshake age) → MT5 link `tunnel_down` event; poll failures
follow the existing `MarketMonitor` states. Both raise email alerts (`mt5.tunnel_down`,
`mt5.unreachable`; CLOUD_OPERATIONS §5.1, D-43).

**Third-party MT5 cloud bridges** (MetaApi-type services that host the terminal and expose an
API) were already rejected in [ADR-0004](../adr/0004-mt5-deployment.md) option 3: the
account credentials would be handed to a third party, and they cost money. Nothing in the
cloud move changes that.

## 6. Recommendation

This reaffirms [ADR-0004](../adr/0004-mt5-deployment.md) (accepted 2026-11-03): a thin
gateway on native Windows, everything else on any platform. ADR-0004 used Wine only for
development and CI. Option B evaluates whether Wine could also serve production.

| Role | Choice |
|---|---|
| **Preferred production architecture** | **Option A**: existing Windows gateway + MT5 terminal on a Windows host, reached over **ZeroTier** (D-54; was WireGuard). Start with the operator's existing Windows PC (no cost, already configured); move to a Windows VPS if availability measurements in 3.7 fall short (target ≥ 99 % of market hours). |
| **Experimental alternative** | **Option B1**: the existing gateway under Wine on a disposable Linode, PoC with the acceptance criteria in §3.1. |
| **Fallback strategy** | If the Windows host is down, the MT5 engine shows `unreachable` and MT5 analysis is refused. Binance, paper trading and history stay available. The legacy local stack (Windows single host, D-19) remains runnable for MT5 work until the cloud link is accepted. |
| Not feasible now | **Option C** for MetaQuotes-Demo; re-evaluated only if the broker changes (§4). |
