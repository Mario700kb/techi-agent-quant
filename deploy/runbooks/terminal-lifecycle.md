# Runbook: v03.7.1 dashboard-managed ea-scalping (account management, lifecycle service)

Status: 2026-12-02, **prepared, not authorized**. It installs with the v03.7.1-rc1 api image. The gateway stays
`b455c49a`, and the schema stays 0021.

## What changes

| Part | Change |
|---|---|
| api | Per-terminal account management, retry control, sanitized errors, and the lifecycle request routes `/terminals/{id}/restart` and `/terminals/{id}/bootstrap` |
| `compose.onprem.mt5-ea-terminal.yaml` | ea-scalping is dashboard-managed: no host bootstrap login and no host password secret. It has its own gateway admin token. The api gets the lifecycle directory and the host public key. |
| host | `techi-terminal-lifecycle` (root, `.path` + `.service`): restart, or a one-time first login, of an ALLOWLISTED terminal only. It runs a fixed command and never receives a Docker socket or a free command from the api. |

Primary is untouched: same gateway, same account flow, never on the lifecycle allowlist.

## 1. Host preparation (administration; no account credential involved)

```bash
S=/etc/techi/secrets
# gateway admin token for ea-scalping (two copies: gateway 10004, api 10001)
sudo sh -c "umask 077; openssl rand -hex 32 > $S/techi_gateway_admin_token_mt5ea; cp $S/techi_gateway_admin_token_mt5ea $S/techi_gateway_admin_token_mt5ea_api"
sudo chown 10004:10004 $S/techi_gateway_admin_token_mt5ea; sudo chown 10001:10001 $S/techi_gateway_admin_token_mt5ea_api
sudo chmod 0400 $S/techi_gateway_admin_token_mt5ea $S/techi_gateway_admin_token_mt5ea_api
# lifecycle key pair: the private key stays root-only on the host; the api gets the public key
sudo openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out /etc/techi/terminal-lifecycle.key
sudo chmod 0600 /etc/techi/terminal-lifecycle.key
sudo sh -c "openssl pkey -in /etc/techi/terminal-lifecycle.key -pubout > $S/techi_terminal_lifecycle_pub"
sudo chown 10001:10001 $S/techi_terminal_lifecycle_pub && sudo chmod 0400 $S/techi_terminal_lifecycle_pub
```

Write `/etc/techi/terminal-lifecycle.json` (root 0644). Start from `deploy/config/terminal-lifecycle.json.example`
and add:

```json
"bootstrap": {"ea-scalping": {"volume_dir": "/srv/techi/mt5-ea", "uid": 10004, "network": "techi_mt5eaegress",
              "image_env": "TECHI_MT5EA_IMAGE", "servers": ["ICMarketsSC-Demo", "MetaQuotes-Demo"]}},
"private_key": "/etc/techi/terminal-lifecycle.key"
```

Install the script and the units from the release commit:

```bash
sudo install -m 0755 deploy/host/techi-terminal-lifecycle /opt/techi/deploy/host/
sudo install -m 0644 deploy/host/techi-terminal-lifecycle.{service,path} /etc/systemd/system/
sudo -u '#10001' mkdir -p /var/lib/docker/volumes/techi_api_state/_data/terminal-lifecycle   # through docker exec in the api
sudo systemctl daemon-reload && sudo systemctl enable --now techi-terminal-lifecycle.path
sudo /opt/techi/deploy/host/techi-terminal-lifecycle show      # prints the one fixed command per terminal
```

## 2. Deploy (one command; the api only)

1. Install the updated overlay and terminal file from the release commit.
2. Run `techi-deploy apply --label v0371-rc1 --api-image sha256:<approved digest> --execute`. There is no
   `--migrate`, because the schema stays 0021.
3. Recreate `mt5-ea` with the new overlay (`up -d --no-deps --no-build --pull never --force-recreate mt5-ea`). It
   starts without a login and waits for the dashboard.

## 3. Operator, from the dashboard (Terminals → ea-scalping)

1. **Store the account:** Settings → MT5 accounts → add the account number, the server and the INVESTOR password
   (tick "investor"). Re-auth is required.
2. **Bind it:** Terminals → ea-scalping → Bind account (re-auth).
3. **First login (host):** re-auth. This is needed once. The sealed credential reaches the host, and the result
   appears under "Last host action".
4. **Wrong credentials:** if the result is `Invalid account`, rotate the password (Settings), wait for the retry
   window, and request the first login again.
5. **Connect / Reconnect** then work through the terminal's own gateway.
6. **Restart terminal** recovers a stopped container (rate limited).

## 4. Cleanup after the dashboard takeover

The host password file of the earlier manual provisioning is no longer mounted. Remove it:
`sudo shred -u /etc/techi/secrets/techi_mt5ea_password`. Then remove the `TECHI_MT5EA_LOGIN` / `TECHI_MT5EA_SERVER`
lines from `techi.env` (keep `techi.env.pre-v0371`).

## 5. Rollback

- **api:** `techi-deploy apply --label v0371-rc1-rollback --api-image sha256:89686e32… --execute`. There is no
  schema change.
- **Lifecycle service:** `systemctl disable --now techi-terminal-lifecycle.path`.
- **Overlay:** restore the previous overlay file and recreate `mt5-ea`, or stop it.
- **Primary:** needs no action.
