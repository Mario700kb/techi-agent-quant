# Mac ↔ Windows connection (Phase 2)

**Audience:** the operator connecting the Mac dashboard to the Windows MT5 Demo machine.

```
Windows: MT5 terminal (DEMO) ──► maq-gateway (read-only, bearer token)
                                        │  private network only (Tailscale / SSH tunnel / LAN+TLS)
Mac:     maq-api (holds the token, server-side) ──► dashboard in the browser (never sees the token)
```

## Rules

- **The gateway is never public.** `maq-gateway` refuses to bind to `0.0.0.0`, `::` or any public address. It accepts only loopback, RFC 1918 (10/8, 172.16/12, 192.168/16), Tailscale (100.64/10) or IPv6 ULA addresses.
- **The Mac API refuses public or unverifiable gateway URLs** before sending any request:

  | `MAQ_GATEWAY_URL` | Result |
  |---|---|
  | public IP | refused |
  | `http://` + an arbitrary hostname | refused |
  | plain HTTP on a LAN | allowed, flagged "unencrypted" on the dashboard |
  | loopback, Tailscale, `https://` | allowed |

- **The bearer token stays server-side.** It lives only in the Windows gateway's environment and the Mac API's environment, never in browser code, URLs or logs.
- **DEMO only.** The gateway refuses to start on a non-DEMO account (exit code 3). If the terminal switches account while running, it answers 423 to every data request. The Mac shows `rejected` and keeps no figures from that account.
- **Nothing here opens ports automatically.** No script creates firewall rules, port forwarding or UPnP mappings. If a rule is needed, the operator creates it by hand, scoped to the Mac's address.

## Shared token (both machines)

Generate one random token on either machine and set the same value on both:

```powershell
# Windows PowerShell 5.1 or 7
$bytes = New-Object byte[] 32; [System.Security.Cryptography.RNGCryptoServiceProvider]::new().GetBytes($bytes)
$token = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+","-").Replace("/","_")
setx MAQ_GATEWAY_TOKEN $token      # Windows; open a new terminal afterwards
$token | Set-Clipboard             # paste it into the Mac's environment, then clear the clipboard
```

```bash
# Mac: in the shell that runs maq-api (do not commit it; ~/.zshrc or a password manager)
export MAQ_GATEWAY_TOKEN='<the same value>'
```

## Option A — Tailscale (recommended)

Tailscale uses WireGuard, so traffic is encrypted end to end without any port forwarding.

1. Install Tailscale on both machines and sign both into the same tailnet. Note the Windows machine's `100.x.y.z` address, or its MagicDNS name `win-mt5.<tailnet>.ts.net`.
2. In the Tailscale admin console, add an ACL that allows only the Mac to reach the Windows machine on port 8765.
3. On Windows:

   ```powershell
   .\scripts\windows\Start-TechiGateway.ps1 -BindAddress 100.x.y.z -ServerOffsetHours 2
   ```

4. On the Mac:

   ```bash
   export MAQ_GATEWAY_URL=http://100.x.y.z:8765   # or http://win-mt5.<tailnet>.ts.net:8765
   uv run maq-api serve
   ```

## Option B — SSH tunnel

This keeps the gateway on loopback on Windows. It needs the Windows OpenSSH Server feature, enabled by the operator.

1. On Windows, run `.\scripts\windows\Start-TechiGateway.ps1`. It defaults to 127.0.0.1:8765.
2. On the Mac:

   ```bash
   ssh -N -L 8765:127.0.0.1:8765 <windows-user>@<windows-host>   # keep it running
   export MAQ_GATEWAY_URL=http://127.0.0.1:8765
   uv run maq-api serve
   ```

## Option C — LAN with TLS

Use this only on a trusted LAN.

1. Create a certificate for the Windows machine's LAN IP, for example with `mkcert 192.168.1.50`, or with your own CA.
2. On Windows:

   ```powershell
   .\scripts\windows\Start-TechiGateway.ps1 -BindAddress 192.168.1.50 -CertFile gw.pem -KeyFile gw-key.pem
   ```

3. If the Windows firewall blocks it, the operator creates a rule by hand that allows TCP 8765 from the Mac's IP only. Do not allow "Any".
4. On the Mac:

   ```bash
   export MAQ_GATEWAY_URL=https://192.168.1.50:8765
   export MAQ_GATEWAY_CA_BUNDLE=/path/to/rootCA.pem   # for a self-signed / mkcert certificate
   uv run maq-api serve
   ```

Plain `http://192.168.x.x` also works, but the dashboard flags it as unencrypted: the token would cross the LAN in clear text.

## Check the link

- Dashboard: **System Health → Gateway diagnostics → Run diagnostics**, or `curl -s http://127.0.0.1:8000/api/v1/gateway/diagnostics | python3 -m json.tool`. The steps are:

  | Step | What it checks |
  |---|---|
  | configuration | gateway URL and token are set |
  | endpoint policy | the URL is not public or unverifiable |
  | reachability | `/health` answers |
  | execution lock | the gateway reports execution locked |
  | authentication | the token is accepted |
  | MT5 terminal | the terminal is connected to the trade server |
  | account type | DEMO |
  | market data | the first instrument resolves to a broker symbol and has a fresh quote |

- **System Health → Connection map** shows each hop.
- **Trading Monitor → Broker connection** shows:
  - transport, last success and latency;
  - consecutive failures, and the next retry time while backing off;
  - whether the terminal is connected to the trade server.

## Timeouts, reconnection and stale data

| Setting | Default | Effect |
|---|---|---|
| `MAQ_GATEWAY_TIMEOUT_SECONDS` | 5 | per-request timeout |
| `MAQ_API_MARKET_POLL_SECONDS` | 10 | poll interval |
| `MAQ_API_STALE_SECONDS` | 120 | age above which a quote is STALE |

- After a failure, polls back off exponentially (10 s, 20 s, 40 s … up to 120 s). The dashboard shows the next attempt time.
- On reconnection, the failure count resets.
- While disconnected, positions and deals are **unknown** (never empty), account figures disappear, and quotes kept from before are marked STALE.

## Broker symbol names

Instruments are matched to the broker's names automatically: exact match first, then the shortest name that starts with the instrument, e.g. `XAUUSD → XAUUSD.a`. When a broker offers several variants, set the mapping explicitly:

```bash
export MAQ_API_SYMBOL_MAP="XAUUSD=XAUUSD.a,EURUSD=EURUSD.pro"
```
