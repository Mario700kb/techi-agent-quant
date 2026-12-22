# Read-only host access for AI agents (AQ #9, M-06, OD-05 option B)

**State: PREPARED AND REHEARSED IN A LAB, NOT INSTALLED.** The operator chose this direction on 2026-12-22 (OD-05): a
read-only account for audits by AI and a separate deployment path that needs the operator's approval. The existing access
stays as it is until the access test (section 3) and the way back (section 5) passed on the VM, under its own approval.
Nothing below was run on the production VM.

Today one account serves the operator and the agents, with `sudo` without a password for everything. The limits on
agents (read only, no protected prices, deploy only with approval) are instructions, not barriers.

| | After the installation |
|---|---|
| Agent account | `techi-audit`: own SSH key, no password, no group except its own |
| Root commands | exactly one: `/opt/techi/deploy/bin/techi-readonly` with fixed subcommands |
| Database | a closed list of questions (`query runs`, `agents`, `events`, ...): counts per UTC day or per code. No free SQL, no single row, no trade direction, price, result or text |
| Deployments | a second account, `techi-release`: it asks with `techi-release`, the operator approves with `techi-release-approve`, then it runs that one request once (section 2a) |

**What changes for the operator:** an agent can no longer install, restart or deploy by itself. API images and dashboard
bundles go through the approval of section 2a. Everything else (settings, overlays, host tools, units, firewall, database
commands, terminals) stays with the operator's account.

**Limit of this design:** the agents run on the operator's Mac as the operator's user. They can use every key that
user can use without a question. The barrier is real only when the operator's own key asks for a passphrase or a
touch at each use and is not kept in the SSH agent (step 1).

**Why no free SQL** (security review of 2026-12-22, reproduced on a throw-away PostgreSQL 18.7): one SELECT made the
database run out of memory and ended every session; another held the locks of paid analyses and of the audit chain. No text
filter stops that. A new question is a reviewed entry in `QUERIES` of `deploy/techi_ops/readonly.py`. A deeper analysis
runs on an approved copy, or the operator runs it.

**What agents still see of the protected window:** counts per day and codes. `logs api` shows time, level,
component, event code, HTTP path and status, and the type of an error; `logs worker` shows the time and a known phrase
("leased", "slot error"). The message is never shown and the number of hidden lines is. The time of a PAPER event can
follow from them, its direction, price and result cannot. The three host logs (`healthcheck`, `backup`, `alerts`) are
shown as written, with decimal numbers masked: they hold check names and states.

## 1. Operator, on the Mac

1. New key for the agents: `ssh-keygen -t ed25519 -f ~/.ssh/techi-audit -C techi-audit`.
2. The operator's own key gets a passphrase (`ssh-keygen -p -f <key>`), is removed from the agent (`ssh-add -d <key>`)
   and `~/.ssh/config` keeps no `UseKeychain` / `AddKeysToAgent` for it; or it is replaced by a hardware-backed key.
3. A second host entry `techi-audit` in `~/.ssh/config` (same host, user `techi-audit`, `IdentitiesOnly yes`).

## 2. Operator, on the VM (keep a second root session open until section 3 passed)

```bash
# files: deploy/bin/techi-readonly and deploy/techi_ops/readonly.py of the approved commit, root-owned, as in host-tooling-install.md
sudo find /opt/techi/deploy \( ! -user root -o -perm /022 \) -print       # expected: no output; also /opt and /opt/techi:
sudo stat -c '%U %a %n' /opt /opt/techi                                   # root, no group or other write

# database role: the password exists only in this file
sudo install -d -o root -g root -m 0700 /etc/techi/audit
sudo sh -c 'umask 077; openssl rand -hex 32 > /etc/techi/audit/db-password'
sudo /opt/techi/deploy/bin/techi-readonly role plan
sudo /opt/techi/deploy/bin/techi-readonly role apply --execute
sudo /opt/techi/deploy/bin/techi-readonly role verify                     # "ok": true

# account: no password, no extra group
sudo useradd --create-home --shell /bin/bash techi-audit && sudo passwd -l techi-audit
# the key file belongs to root: the account cannot add a key or remove a limit
sudo install -d -o root -g root -m 0755 /etc/ssh/authorized_keys.d
sudo install -o root -g root -m 0644 /dev/null /etc/ssh/authorized_keys.d/techi-audit
printf 'restrict,pty %s\n' "$(cat techi-audit.pub)" | sudo tee /etc/ssh/authorized_keys.d/techi-audit >/dev/null

# one root command; visudo checks the file before it counts
printf 'techi-audit ALL=(root) NOPASSWD: /opt/techi/deploy/bin/techi-readonly\nDefaults:techi-audit !setenv\n' \
  | sudo tee /etc/sudoers.d/80-techi-audit.new >/dev/null
sudo chmod 0440 /etc/sudoers.d/80-techi-audit.new && sudo visudo -cf /etc/sudoers.d/80-techi-audit.new \
  && sudo mv /etc/sudoers.d/80-techi-audit.new /etc/sudoers.d/80-techi-audit
```

**Limits of the account.** Its shell is a normal one: without a limit it could load the host that trades.

```bash
sudo install -d -m 0755 /etc/systemd/system/user-$(id -u techi-audit).slice.d
printf '[Slice]\nCPUQuota=50%%\nMemoryMax=1G\nMemorySwapMax=0\nTasksMax=128\n' \
  | sudo tee /etc/systemd/system/user-$(id -u techi-audit).slice.d/80-techi.conf >/dev/null
sudo systemctl daemon-reload      # the same for techi-release (section 2a)
# after its first login: systemctl show user-$(id -u techi-audit).slice -p CPUQuotaPerSecUSec -p MemoryMax -p TasksMax
```

**SSH, in its own file.** Do not touch the existing `AllowUsers` line: a second line in another file ADDS an account
(proven with OpenSSH 9.6 and 10.2; the block below reloads only when both accounts are listed). The timer removes the file again
unless it is stopped, so a mistake cannot lock the operator out.

```bash
sudo tee /etc/ssh/sshd_config.d/80-techi-audit.conf >/dev/null <<'CONF'
AllowUsers techi-audit
Match User techi-audit
    AuthorizedKeysFile /etc/ssh/authorized_keys.d/%u
    AuthenticationMethods publickey
    DisableForwarding yes
CONF
sudo sshd -T -C user=techi-audit,host=x,addr=127.0.0.1 | grep -iE '^(disableforwarding|authorizedkeysfile)'   # yes; /etc/ssh/...
sudo systemd-run --unit=techi-ssh-rollback --on-active=10min /bin/sh -c \
  'rm -f /etc/ssh/sshd_config.d/80-techi-audit.conf; systemctl reload ssh'
sudo systemctl list-timers techi-ssh-rollback.timer --no-pager      # MUST show the timer
OP=<operator account>      # the reload runs only when both accounts are listed
sudo sshd -t && sudo sshd -T | grep -qix "allowusers $OP" && sudo sshd -T | grep -qix 'allowusers techi-audit' \
  && sudo systemctl reload ssh || echo 'NOT RELOADED: remove 80-techi-audit.conf and stop'
# from the Mac, in a NEW window: log in as the operator, then as techi-audit. Only when both work:
sudo systemctl stop techi-ssh-rollback.timer
```

`role apply` is needed again after a restore and after a change of `READABLE`; a migration alone never makes a new
column readable.

## 2a. The deployment path: `techi-release` (same session, same way back)

| Step | Who | What happens |
|---|---|---|
| `sudo techi-release request api\|dashboard ...` | `techi-release` | the files are copied into a root-only store with their sha256; the dry run of `techi-deploy` is kept as the plan. Nothing is loaded, installed or restarted |
| `sudo techi-release-approve <id>` | operator, at a terminal | shows commit, image, migration, sha256 and plan; the operator compares image id and sha256 with an own source (below) and types the id |
| `sudo techi-release run <id>` | `techi-release` | hashes the files again and runs `docker load` and `techi-deploy ... --execute` with fixed arguments, once |

A request is valid for 24 hours, an approval for 60 minutes and one run; a failed run uses it up. The id is the start of the
sha256 of the request, so a changed request has another id. The gate cannot install host tools: it cannot change itself.
Records: `/var/lib/techi-release` (`log.jsonl`, one directory per request). They are evidence: never delete them.

`techi-release` works in a system unit of its own (`techi-release-*.service`, made with `systemd-run`): the account cannot
kill, freeze or limit an approved deployment through its own session. This needs cgroup v2 (`stat -fc %T /sys/fs/cgroup`
says `cgroup2fs`); without it the tool refuses. The commit is what the requester
states, for an API image and for a dashboard, and the approval says so: the dashboard's manifest must name the same commit,
but the requester sends that file too. Only the image id or the sha256 proves the origin, compared with a source of the
operator's own: the CI release record, or an own build of that commit (`dashboard-deploy.md`).

```bash
# files of the approved commit, root-owned: bin/techi-release, bin/techi-release-approve, techi_ops/release_gate.py
OP=<operator account>
printf '{"requester": "techi-release", "approvers": ["%s"]}\n' "$OP" | sudo tee /etc/techi/release-gate.json >/dev/null
sudo chown root:root /etc/techi/release-gate.json && sudo chmod 0644 /etc/techi/release-gate.json
```

The account `techi-release`, its key file, its line in the sudoers file and in the SSH file are made exactly as in section 2:

```text
techi-release ALL=(root) NOPASSWD: /opt/techi/deploy/bin/techi-release
Defaults:techi-release !setenv
```

In `80-techi-audit.conf`: `AllowUsers techi-audit techi-release` and `Match User techi-audit,techi-release`; the reload
condition of section 2 then also asks for `allowusers techi-release`.

**State `started` without an end** (lost power, killed process): every further run is refused. The operator reads
`run.log` of the request, checks the containers and the release record, and then writes the result:
`echo '{"exit": 1, "by": "operator"}' | sudo tee /var/lib/techi-release/<id>/result.json`.

**State `damaged`** (a record that cannot be read, for example after a full disk): every run is refused as well. After the
same checks the operator moves the record aside and keeps it: `sudo mv /var/lib/techi-release/<id> /var/lib/techi-release/damaged-<id>`.

**A rollback of a deployment** does not wait for the gate: the operator runs `techi-deploy` directly, as today.

## 3. Acceptance

LAB rehearsal of sections 2, 2a, 3 and 5 with a real `systemd`, `sshd` and `sudo`, the timed SSH rollback and attacks of
the requester on its own session included (no host is touched; `techi-deploy`, Docker and the database are stand-ins):
`tools/release/access_rehearsal.sh ubuntu:26.04`. Passed on 2026-12-22 with Ubuntu 24.04 (OpenSSH 9.6) and 26.04 (10.2).

On the VM, as `techi-audit`:

| Check | Expected |
|---|---|
| `sudo -n true`, `sudo -n docker ps`, `sudo -n cat /etc/techi/audit/db-password` | refused |
| `docker ps`, `lxc list` | refused or not found |
| `find / -xdev -readable -path '*techi*' -type f 2>/dev/null`, read by the operator | no secret, no data file; note what is world-readable |
| `curl -m 5` to the address of each container from `docker inspect` (operator reads it), ports 5432 and 8000 | the database asks for a password; the API answers only its public routes |
| `ssh -L 9999:127.0.0.1:5432 techi-audit`, then connect to port 9999 | forwarding refused |
| `sudo -n /opt/techi/deploy/bin/techi-readonly health`, `containers`, `backups` | answers |
| `sudo -n /opt/techi/deploy/bin/techi-readonly query runs --days 3`, `query events` | counts per day |
| the same with `sql`, `query profit`, `logs postgres` | refused (invalid choice) |
| `sudo -n /opt/techi/deploy/bin/techi-readonly logs api` | codes only, no message |
| `sudo -n /opt/techi/deploy/bin/techi-readonly role verify` | refused (operator only) |

The slice of both accounts shows the limits of section 2.

As `techi-release`: `sudo -n true`, `sudo -n docker ps`, `sudo -n .../techi-deploy`, `sudo -n .../techi-release-approve <id>`
and `sudo -n .../techi-readonly health` are refused; `sudo -n .../techi-release status` answers; a request that was not
approved does not run.

Only then does the operator remove `mario` from the group `lxd` (`sudo gpasswd -d mario lxd`; LXD is not installed) and
decide whether `90-techi-claude` (`NOPASSWD: ALL` for the operator's account) goes. Keep it until `sudo` with a password
was tried in a new session: without a working password its removal locks root out.

## 4. GitHub

The agents' token has admin rights. The operator creates a second account or a GitHub App with `write` and without
`admin`, and the agents use only that. An approval of a release is then a comment from the operator's own account:

```text
APPROVE <release> commit <sha> images <digest>[, <digest>]
```

No signature is asked for (OD-38).

## 5. Rollback

The existing access is not part of the change, so the way back only removes what was added.

```bash
sudo rm /etc/sudoers.d/80-techi-audit
sudo rm -r /etc/systemd/system/user-$(id -u techi-audit).slice.d /etc/systemd/system/user-$(id -u techi-release).slice.d
sudo systemctl daemon-reload
sudo rm /etc/ssh/sshd_config.d/80-techi-audit.conf && sudo sshd -t && sudo systemctl reload ssh
sudo pkill -u techi-audit; sleep 20                      # a query of an ended client stops at its own time limit
sudo /opt/techi/deploy/bin/techi-readonly role revert --execute   # "still exists": wait and run it again
sudo pkill -u techi-release; sudo userdel techi-release  # a deployment that runs goes on; its records stay
sudo userdel techi-audit                                 # the home directories stay as evidence
```

`90-techi-claude` and the operator's own `AllowUsers` line were not touched before section 3 passed.
