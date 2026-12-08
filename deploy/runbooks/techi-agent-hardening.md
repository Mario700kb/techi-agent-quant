# techi-agent: remove the plaintext token, harden the unit, record the OD-04 risk acceptance (P0-03)

Status: **prepared, NOT executed. Operator-only, requires written approval** (AGENTS.md: rotating or revoking a
credential and any change on the production VM beyond read-only checks are operator actions; BROKER_WRITES_LOCKED stays
True throughout and nothing here touches a trading lock). Agents never run these steps and never read the unit file.

Scope: the service that gives the operator remote management of the production VM (decision OD-04: retention approved
2026-11-29, risk acceptance pending; findings A1-01 and A2-05 of the 2026-12-08 audit). The unit currently carries the
enrolment token in its command line, is world-readable, runs as root and replaces its own binary.

**Never write a token value anywhere in Git, in a ticket, in chat, in shell history or in a report.** Every command
below either avoids the value or masks it. Placeholders: `<AGENT_BINARY>`, `<AGENT_BINARY_DIR>`,
`<AGENT_CONFIG_FILE>`, `<AGENT_STATE_DIR>`, `<ENROLLMENT_CREDENTIAL_FILE>`, `<UNIT_FILE>` (the installed unit of the agent), `<UNIT_DROPIN_DIR>`, `<STAMP>`; Phase 2 only: `<AGENT_USER>` (a dedicated non-login account) and
`<CAPABILITY_LIST>` (the capabilities the vendor confirms the agent needs). Their values
are read from the running unit and the agent's help output by the operator, not stored in Git.

## What is known and what is not

| Fact | State |
|---|---|
| The agent runs as root with no `NoNewPrivileges`, no `ProtectSystem`, `Restart=always`; the unit is world-readable | observed 2026-12-08 (`systemctl show`, file mode) |
| The agent replaces its own binary (journal `[self_update] binary replaced`, 2026-12-07) and holds an outbound command channel | observed in the audit journal |
| The agent accepts the options `-config`, `-enrollment-token`, `-once` (`-help` output) | observed |
| It already enrolled (a 0600 configuration and state file exist since the first install) | observed by name, owner and mode only |
| The agent still needs the token at run time | **NOT VERIFIED** (step 5 decides it) |
| Which remote commands the channel can run; whether it works as a non-root user; whether self-update can be disabled | **NOT VERIFIED** (ask the vendor) |
| Whether revoking the old token at the provider also de-registers the enrolled agent | **NOT VERIFIED** (hence the order below) |

## 0. Preconditions

- Written approval for the exact steps (OD-04 stays the decision of record; DECISIONS.md and PENDING.md are updated by
  the operator afterwards).
- Provider console access to the enrolment tokens of this agent.
- A second, independent way into the VM (an open SSH session that stays open, because the restart interrupts the very
  channel being changed).
- A maintenance window outside any release and outside a backup run (`systemctl list-timers 'techi-backup*'`).

## 1. Read-only baseline (no secret is printed)

```sh
systemctl show techi-agent.service -p User -p NoNewPrivileges -p ProtectSystem -p Restart -p MainPID
stat -c '%a %U:%G %n' <UNIT_FILE>            # mode and owner only
# the unit with the token masked (never `systemctl cat`, never `cat`):
sudo sed -E 's/(enrollment-token[= ]+)[^ ]+/\1<masked>/' <UNIT_FILE>
systemd-analyze security techi-agent.service --no-pager | tail -1       # baseline exposure score
journalctl -u techi-agent.service --since '-24h' --no-pager | grep -E 'command-channel|self_update' | tail -5
```

Note the masked `ExecStart=` line: its arguments minus the token option are the values for `<AGENT_BINARY>` and
`<AGENT_CONFIG_FILE>`; `ReadWritePaths` needs the directory of the binary and the agent's state directory
(`<AGENT_BINARY_DIR>`, `<AGENT_STATE_DIR>`; list the state directory by name, owner and mode only).

## 2. Back up the current unit, privately

The backup contains the old token until it is revoked, so it is created 0600 and is deleted in step 7.

```sh
sudo install -m 0600 -o root -g root <UNIT_FILE> \
  <UNIT_FILE>.pre-<STAMP>
sudo chmod 0600 <UNIT_FILE>.pre-<STAMP>
stat -c '%a %U %n' <UNIT_FILE>.pre-<STAMP>   # expect 600 root
```

## 3. Prepare the new unit (on the operator workstation, never containing a token)

Copy `deploy/host/techi-agent/techi-agent.service`, replace the placeholders from step 1, remove the `-config` option if
the running unit does not use it, copy `Type=` from the running unit if it is not `simple`, and check:

```sh
grep -vE '^[[:space:]]*#' techi-agent.service | grep -ciE 'token|secret|password|<[A-Z_]+>'   # expect 0 (comments excluded)
sha256sum techi-agent.service                              # record it
```

Copy the
file to the VM by `scp` to a root-only scratch path, mode 0600, then install:

```sh
sudo install -m 0644 -o root -g root <scratch>/techi-agent.service <UNIT_FILE>
systemd-analyze verify <UNIT_FILE>      # must print nothing
sudo systemctl daemon-reload
```

## 4. Restart the agent (one maintenance action)

```sh
sudo systemctl restart techi-agent.service
sleep 20
systemctl is-active techi-agent.service
journalctl -u techi-agent.service --since '-2min' --no-pager | grep -E 'command-channel|error|enroll' | tail -10
```

## 5. Decide whether the agent still needs a token

- `command-channel ... connected` in the journal and the agent visible as online in the provider console: **the token
  is not needed at run time.** No new token is created. Go to step 6.
- It does not connect and the journal asks to enrol: roll back (section "Rollback", variant A, the old token still
  works because it has not been revoked yet), then use the re-enrolment path (section "Re-enrolment") with a
  **new, short-lived** token, and only then continue.

## 6. Revoke the old token at the provider (operator, in the provider console)

Revoke or expire the old enrolment token. Then wait 10 minutes and repeat the connected check of step 4. If the agent
dropped out (revocation de-registered it), follow "Re-enrolment" with a new token. Never place the new value in the
unit file.

## 7. Verify and clean up

```sh
systemctl show techi-agent.service -p NoNewPrivileges -p ProtectSystem -p User
systemd-analyze security techi-agent.service --no-pager | tail -1     # lower than the step 1 baseline
sudo grep -ci 'enrollment-token' <UNIT_FILE>        # expect 0
ps -o args= -C techi-agent | grep -ci 'enrollment'                              # expect 0 (match count only)
stat -c '%a %U %n' <UNIT_FILE>
sudo shred -u <UNIT_FILE>.pre-<STAMP>               # only after step 6 is confirmed
```

Acceptance (roadmap P0-03): the old token is revoked; the unit holds no secret; the agent is connected; a
`systemd-analyze security` score below the baseline is recorded; OD-04 is recorded (section "Risk acceptance"). Record the
result in a deployment record under `docs/evidence/deploy/` (values: the unit's sha256, the two scores, the time; no
token, no address).

## Rollback

- **Variant A (before the old token is revoked):**
  `sudo install -m 0600 <UNIT_FILE>.pre-<STAMP> <UNIT_FILE>`
  `&& sudo chmod 0644 <UNIT_FILE> && sudo systemctl daemon-reload && sudo systemctl restart techi-agent.service`.
- **Variant B (after revocation):** the old unit is useless; use "Re-enrolment" with a new token and the Phase 1 unit.
- A change that breaks a remote command is removed by deleting the Phase 2 drop-in (or the single line), then
  `systemctl daemon-reload && systemctl restart techi-agent.service`.

## Re-enrolment (only if step 5 or 6 requires it)

1. In the provider console create a new token with the shortest expiry the provider allows.
2. Install `deploy/host/techi-agent/techi-agent-enroll.service` (placeholders replaced) to
   the systemd unit directory, `systemctl daemon-reload`.
3. Create `<ENROLLMENT_CREDENTIAL_FILE>` (0600 root, empty), put the token into it with an editor (never on a command
   line), `systemctl start techi-agent-enroll.service`, then `shred -u <ENROLLMENT_CREDENTIAL_FILE>`.
4. Start the normal unit, check the connected state, expire the token at the provider, remove the enrolment unit
   (`rm`, `daemon-reload`).
Limit: the agent takes the token only as a command-line option, so it is visible in the process arguments for the
seconds the one-shot runs (NOT VERIFIED whether the vendor offers a file or environment option: ask).

## Phase 2 (optional, separate approval)

`deploy/host/techi-agent/techi-agent.hardening-phase2.conf` is a drop-in with a stricter file-system view, a private
`/tmp`, namespace and address-family limits, and commented-out `User=` / `CapabilityBoundingSet=` lines. Install it only
after the vendor confirmed what the channel needs (otherwise a remote command may fail silently). Test: install, restart,
run one harmless command through the provider console, compare `systemd-analyze security`. Remove it on any failure.

## Self-update policy (part of the OD-04 text)

The agent replaces its own binary. Phase 1 keeps that possible (the binary directory is writable), so the operator
decides one of: **(a) approved updates**: make the binary directory read-only for the service (drop it from
`ReadWritePaths`; updates then fail and are performed by the operator after review); **(b) monitored updates**:
keep it writable and review `journalctl -u techi-agent.service | grep self_update` weekly, recording
`sha256sum <AGENT_BINARY>` after each change. Recommendation: (b) now, (a) when the vendor can sign or pin versions.

## Risk acceptance text for OD-04 (the operator signs, DECISIONS.md and PENDING.md then record it)

> OD-04, option B (keep with reduced privileges), risk acceptance dated `<DATE>` by `<OPERATOR>`.
> The TECHI Agent remains installed on the production VM because the operator requires remote management. It holds an
> outbound command channel to its vendor and runs with root privileges; what remote commands it can execute, and whether
> it can run without root, are NOT VERIFIED. The following controls apply: the enrolment token is no longer present in any
> unit file or process argument, the old token was revoked on `<DATE>`, the unit runs with the Phase 1 restrictions of
> `deploy/host/techi-agent/techi-agent.service`, self-updates follow policy `<(a) or (b)>`, and every `self_update` and
> `command-channel` journal event is reviewed `<weekly>`. The residual risk is that a compromise of the vendor channel or of
> the operator's provider account gives root command execution on the trading host, which bypasses every container
> control. It is accepted for the PAPER-only, broker-writes-locked state of the system. This acceptance does not cover
> lifting any trading lock, any DEMO activation or any REAL account: before one of those, Phase 2 hardening or removal of
> the agent (OD-04 option A) is re-decided. Review date: `<DATE + 90 days>`, or earlier on any vendor security notice.
> Owner: `<OPERATOR>`.
