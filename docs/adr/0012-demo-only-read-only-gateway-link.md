# ADR-0012: DEMO-only, read-only gateway link over a private network

- Status: Accepted (2026-11-14, TECHI Agent Quant Phase 2)
- Date: 2026-11-14

## Context

The Mac dashboard must monitor the Windows MT5 Demo account. The gateway exposes an MT5 terminal over HTTP. A misconfigured bind address, a wrong account, or a token in the browser would each be serious.

## Decision

- **Gateway:**
  - binds only to loopback or private ranges (RFC 1918, Tailscale 100.64/10, IPv6 ULA); `0.0.0.0` and public addresses are refused;
  - refuses to start on a non-DEMO account (exit 3);
  - data routes answer 423 for any non-DEMO account type (re-checked every 30 s; since v03.4.8 read fresh on every request, bounded by
    `account_read_timeout`);
  - `/account` never carries the login; `/status` reports it masked;
  - writes stay 403 (ADR-0010);
  - optional TLS.
- **Mac API:**
  - refuses public or unverifiable gateway URLs before any request;
  - holds the bearer token server-side only;
  - treats failures as unavailable (never zero or empty), with exponential backoff;
  - moves to a `rejected` state for non-DEMO accounts and keeps no data from them;
  - resolves broker symbol suffixes, with an operator override.
- **No automation of network exposure.** Scripts never create firewall rules or port forwarding. The documented options are Tailscale (recommended), an SSH tunnel, or LAN with TLS.

## Consequences

- Real-account data cannot appear on the dashboard in Phase 2, not even read-only. Phase 1 showed it read-only; this is stricter.
- An operator must pick one of the documented private transports. Plain HTTP on a LAN works but is flagged as unencrypted.
- The terminal's own algo-trading setting is irrelevant to safety: nothing is ever sent.
