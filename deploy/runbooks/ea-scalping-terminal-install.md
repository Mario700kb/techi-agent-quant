# Runbook: install the second MT5 terminal `ea-scalping` (read-only validation first)

Status: 2026-12-02, **prepared, not authorized**.

| Item | State | Needs |
|---|---|---|
| Installing and connecting the terminal | not done | operator approval D-7 |
| Production migration 0021 | not deployed | operator approval D-5, for the exact digest |
| Trading | stays disabled | its own reviewed decision; no step here enables it |

Decisions: [OD-37](../../docs/phase-3/DECISIONS.md#od-37), [ADR-0022](../../docs/adr/0022-multi-terminal-execution.md).
Overlay: [`compose.onprem.mt5-ea-terminal.yaml`](../../compose.onprem.mt5-ea-terminal.yaml).

**Account (D-1, completed 2026-12-02):** a dedicated IC Markets MT5 **DEMO** account: Raw Spread, USD, leverage 1:500,
initial deposit 10,000 USD.

**Credential rules** (they apply to every step):
- The account number, the passwords and the tokens are never written to Git, a chat, a ticket or a log.
- They exist only as host files under `TECHI_SECRETS_DIR` (0400) and as host-only lines in `/opt/techi/techi.env`.
- The operator types them on the host. Nobody else asks for them.
- **The first connection uses the INVESTOR password** (read only). MT5 never lets an investor login trade. The master
  password is not provisioned by this runbook.

## 0. Preconditions (stop if any is missing)

1. **Written approval D-7** for this install, naming the gateway image digest.
2. **Migration 0021 in production** (D-5, `deploy/runbooks/migration-0021.md`) and its observation accepted.
3. **The v03.7.0 gateway image** (with `/deals`) is loaded on the host and verified by its archive sha256. Set it as
   `TECHI_MT5EA_IMAGE`.
   - The primary terminal keeps its own image (`TECHI_MT5_IMAGE`) until its own update is approved.
   - `--pull never` applies to every command.
4. **Capacity:** at least 4 GB RAM available and at least 8 GB unallocated in the VG
   (2026-12-01: 13.4 GB available, VG 25 GB free).
5. **DEMO server:** the account's trade server, exactly as IC Markets reports it, is in the DEMO allowlist
   (`MAQ_MT5_DEMO_SERVERS` / gateway `--demo-servers`; default `MetaQuotes-Demo`, `ICMarketsSC-Demo`). If it is
   not, stop: adding a server is a reviewed configuration change.

## 1. Volume (independent Wine prefix)

```bash
sudo lvcreate -L 6G -n lv_mt5_ea ubuntu-vg
sudo mkfs.ext4 -L techi-mt5-ea /dev/ubuntu-vg/lv_mt5_ea
sudo mkdir -p /srv/techi/mt5-ea && echo '/dev/ubuntu-vg/lv_mt5_ea /srv/techi/mt5-ea ext4 defaults,nodev,nosuid 0 2' | sudo tee -a /etc/fstab
sudo mount /srv/techi/mt5-ea && sudo chown 10004:10004 /srv/techi/mt5-ea && sudo chmod 0700 /srv/techi/mt5-ea
```

Never mount, copy or link the primary prefix (`TECHI_MT5_DIR`).

## 2. Secrets (typed on the host by the operator; nothing is echoed)

```bash
S=$(sed -n 's/^TECHI_SECRETS_DIR=//p' /opt/techi/techi.env)
sudo sh -c "umask 077; openssl rand -hex 32 > $S/techi_gateway_token_mt5ea"           # new random bytes
sudo cp $S/techi_gateway_token_mt5ea $S/techi_gateway_token_mt5ea_api
# INVESTOR password: typed at the prompt, never shown, never in shell history
sudo sh -c "umask 077; stty -echo; printf 'investor password: ' >&2; IFS= read -r P; stty echo; printf '%s' \"\$P\" > $S/techi_mt5ea_password; unset P; echo >&2"
sudo chown 10004:10004 $S/techi_gateway_token_mt5ea $S/techi_mt5ea_password
sudo chown 10001:10001 $S/techi_gateway_token_mt5ea_api
sudo chmod 0400 $S/techi_gateway_token_mt5ea $S/techi_gateway_token_mt5ea_api $S/techi_mt5ea_password
sudo stat -c '%n %U %a %s' $S/techi_*mt5ea*                                            # sizes only; never cat
```

**TLS certificate:** the terminal has a CA of its OWN (never the primary CA). Issue it with
`deploy/host/techi-terminal-tls`, which uses the primary's profile: the CA has a critical `keyUsage` (Certificate Sign,
CRL Sign) and `pathlen:0`; the server certificate has a critical `basicConstraints` and `keyUsage`. Python 3.13 refuses
a CA without `keyUsage` ("CA cert does not include key usage extension"; production 2026-12-02). The CA key is shredded
right after signing.

```bash
W=$(sudo mktemp -d); sudo sh deploy/host/techi-terminal-tls mt5-ea 172.31.253.10 $W
sudo install -o 10004 -g 10004 -m 0400 $W/tls.key $S/techi_mt5ea_tls_key
sudo install -o 10004 -g 10004 -m 0400 $W/tls.pem $S/techi_mt5ea_tls_cert
sudo install -o 10001 -g 10001 -m 0400 $W/ca.pem  $S/techi_mt5ea_ca
sudo shred -u $W/tls.key && sudo rm -rf $W
```

To replace the files of a running stack, write them IN PLACE (`sudo sh -c "cat new > $S/<file>"`). Compose file secrets
are bind mounts, and a new inode would stay invisible to a running container.

## 3. Host configuration (host-only lines; previous file kept)

Add these lines to `/opt/techi/techi.env`, and keep `techi.env.pre-ea-scalping`:

```
TECHI_MT5EA_IMAGE=sha256:<approved v03.7.0 gateway image id>
TECHI_MT5_EA_DIR=/srv/techi/mt5-ea
TECHI_MT5EALINK_SUBNET=<a free private /24, not TECHI_MT5LINK_SUBNET>
TECHI_MT5EA_GATEWAY_IP=<an address inside it>
TECHI_MT5EAEGRESS_SUBNET=<a free private /24, not TECHI_MT5EGRESS_SUBNET>
TECHI_MT5EA_LOGIN=<the D-1 account number>
TECHI_MT5EA_SERVER=<its allowlisted DEMO server>
```

**Egress filter:** install the repository's `deploy/host/techi-mt5-egress-firewall`. It applies the same rules to
`TECHI_MT5EAEGRESS_SUBNET`, and without that variable it applies exactly the old rules. Then run
`sudo systemctl restart techi-mt5-egress-firewall` and `techi-mt5-egress-firewall status`. Expect 14 tagged rules.

**API kill switch for the terminal:** halted from the start.

```bash
sudo install -d -o 10001 -g 10001 -m 0750 /var/lib/docker/volumes/techi_api_state/_data/terminals
sudo -u '#10001' touch /var/lib/docker/volumes/techi_api_state/_data/terminals/ea-scalping.halt
```

## 4. Render, then install the terminal (no account connection yet)

```bash
cd /opt/techi && . /etc/techi/compose-stack.env
F="-f compose.yaml"; for o in $TECHI_COMPOSE_OVERLAYS; do F="$F -f $o"; done; F="$F -f compose.onprem.mt5-ea-terminal.yaml"
E="--env-file techi.env"; for e in $TECHI_EXTRA_ENV_FILES; do E="$E --env-file $e"; done
sudo docker compose --project-directory /opt/techi -p techi $E $F config >/dev/null && echo render-ok
sudo docker compose --project-directory /opt/techi -p techi $E $F --profile mt5-ea-install run --rm --pull never mt5-ea-install
```

Pass the installer with `TECHI_MT5_INSTALLER` and `TECHI_MT5_INSTALLER_SHA256`, the same verified `mt5setup.exe` as
for primary.

## 5. Register the terminal (reviewed data step; not installed yet)

As the owner role, in one transaction, insert the row `trading_terminals`:
- `id = 'ea-scalping'`, `role = 'ea_scalping'`, `environment = 'demo'`;
- `installed = false`;
- `label = 'EA scalping MT5'`.

The guard refuses `real`. MT-6 adds the host command for this step and for the binding. Until then no binding
exists, and the identity check stays `unbound` or `not_installed`.

## 6. Start and validate read-only connectivity (investor login)

```bash
sudo docker compose --project-directory /opt/techi -p techi $E $F up -d --no-deps --no-build --pull never mt5-ea
sudo docker compose --project-directory /opt/techi -p techi $E $F up -d --no-deps --no-build --pull never api   # adds the terminal file
```

Every check below must pass:
- `techi-mt5-ea-1` is **healthy**: its own TCP health check, and no `NON-DEMO-REFUSED` sentinel.
- The gateway `/status` (from the api container, over TLS with the CA): `account_connected` true,
  `account_kind = demo`, the expected server, the login masked, `execution: locked`.
- The trade server matches the allowlist.
- `docker stats --no-stream techi-mt5-ea-1`: at most 1.5 CPU and 2.5 GB.
- `/api/v1/terminals` (signed in):
  - `configured_gateways` contains `ea-scalping`;
  - its monitor is `connected` with a fresh heartbeat;
  - the observed account is the D-1 account (masked);
  - every effective permission is false, and the terminal kill switch is engaged.
- **Deal history:** `deals_supported: true`. The investor login reads history; the new account has no deals.
- **Primary unchanged:** `techi-mt5-1` healthy, its identity verified, the scheduler running.

## 7. After validation (each step its own approval)

- **Mark the terminal installed:** `UPDATE trading_terminals SET installed = true WHERE id = 'ea-scalping'`. This is
  an allowed column.
- **Bind the D-1 account:** with the MT-6 host command (audited).
- **Record the EA Scalping risk declaration** (D-4: 0.25 % per trade, `enforced = false`).
- **Assign the Gold Bot** to `ea-scalping` (D-8). No activation.
- **Master password:** the Gold Bot trades inside the terminal, so it needs the master password. Provisioning it is
  part of a future trading authorization; monitoring never needs it.

## 8. Rollback (independent of primary)

```bash
sudo docker compose --project-directory /opt/techi -p techi $E $F rm -sf mt5-ea
sudo docker compose --project-directory /opt/techi -p techi $E $(echo "$F" | sed 's# -f compose.onprem.mt5-ea-terminal.yaml##') up -d --no-deps --no-build --pull never api
```

- **Firewall:** remove the `TECHI_MT5EAEGRESS_SUBNET` line and re-apply.
- **Data:** the volume and the secrets stay until the operator decides. Then run `shred -u` on the secrets, and
  `lvremove` only after a written decision.
- **Primary:** never touched by any step here.
