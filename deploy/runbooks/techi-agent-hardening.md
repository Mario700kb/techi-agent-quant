# techi-agent: remove the plaintext token, harden the unit, record the OD-04 risk acceptance (P0-03)

Status: **prepared, NOT executed. Operator-only, requires written approval** (AGENTS.md: rotating or revoking a
credential and any change on the production VM beyond read-only checks are operator actions; BROKER_WRITES_LOCKED stays
True throughout and nothing here touches a trading lock). Agents never run these steps and never read the unit file.
The templates were checked against the live unit's properties (`systemctl show`, file mode, process option NAMES only)
on 2026-12-08; no token value was read or printed.

## Execution card (one page; the numbered sections below hold the exact commands)

Readiness re-checked 2026-12-08 (documentation and templates only; nothing was executed, no unit was read).
**H** = the operator's host shell, **W** = the operator workstation, **P** = the provider console.

**Preconditions (all true before step 1, otherwise do not start)**

| # | Precondition |
|---|---|
| P1 | Written operator approval naming steps 1-7 (and "Re-enrolment" if it becomes necessary). BROKER_WRITES_LOCKED stays True; no trading lock, container or database is touched |
| P2 | P access: the device is visible online and the enrolment token can be revoked there |
| P3 | A second SSH session to the VM is open and stays open until step 7; the hypervisor console is reachable as the last way in |
| P4 | Window: no release running, no backup cycle within 20 minutes (`systemctl list-timers 'techi-backup*'`) |
| P5 | `agent-check.sh` saved on W; the section 1 baseline recorded (gate values, exposure score) |
| P6 | The new unit prepared on W from `deploy/host/techi-agent/techi-agent.service`, placeholders replaced, the section 3 grep prints `0`, its sha256 recorded |
| P7 | The "Known effects of Phase 1" below accepted by the operator |

**Sequence**

| Step | Where | Action (section) | Continue only if |
|---|---|---|---|
| 1 | H + W | read-only baseline (1) | output recorded, no value printed |
| 2 | H | private 0600 backup of the unit (2) | `600 root` |
| 3 | W then H | install the new unit, `systemd-analyze verify`, `daemon-reload` (3); no restart yet | verify prints nothing |
| 4 | H then W | restart; gates at +90 s (G1-G3) and +5 min (G4-G5) (4) | all of G1-G5 pass |
| 5 | - | decide (5) | G1-G5 passed: go to 6; else Rollback A |
| 6 | P then H + W | revoke the old token; after 10 min a cold-start restart; G1-G5 again (6) | all of G1-G5 pass |
| 7 | H | verify, record the score, `shred` the backup (7); evidence record under `docs/evidence/deploy/` | score below baseline, counts `0` |

**Stop criteria (stop at once; do not continue to the next step)**

- S1 step 3: `systemd-analyze verify` prints anything: do not reload; nothing has changed yet (reinstall the backup copy).
- S2 step 4: G1 fails (not `active`/`running`, `NRestarts` > 0) or G2 shows no `operational` within 90 s: Rollback A.
- S3 step 4: G3 ends on `disconnected`, G5 shows auth or enrolment errors > 0, or the device is offline in P: Rollback A.
- S4 step 6: any gate fails after the revocation: Re-enrolment (variant B). Never reinstall the old unit.
- S5 any step: a command prints a token value: stop, treat it as an incident (AGENTS.md "Secret handling"), recommend
  rotation to the operator; do not continue with step 6 on a leaked token's evidence.
- S6 any step: the second SSH session is lost: stop where you are and restore access first.

**Rollback**

- A (before step 6, under 2 minutes): restore the 0600 backup over the unit (keep it 0600), `daemon-reload`, restart,
  G1-G3 (`startup flag: enrollment_token=present` again).
- B (after step 6): "Re-enrolment" with a new short-lived token and the Phase 1 unit.
- One Phase 1 directive breaks a needed remote function: remove that single line, `daemon-reload`, restart, G1-G5.

**Known effects of Phase 1 (accept or adjust the template before P7)**

- `ProtectSystem=full`: remote commands that install packages or write `/usr`, `/boot` or `/etc` (outside the state
  directory) fail. `NoNewPrivileges` / `RestrictSUIDSGID`: set-uid helpers started by the agent do not gain privileges.
- `ProtectClock=yes` (per systemd.exec) implies `DeviceAllow=char-rtc r`, and any `DeviceAllow=` limits the service to the
  listed devices plus the standard pseudo-devices: a remote command that reads block devices (disk inventory, SMART)
  fails, and setting the clock is blocked. `ProtectKernelTunables` makes `/proc/sys` read-only (sysctl through the agent
  fails). Whether the agent uses any of these is **NOT VERIFIED** (add it to the vendor questions). After step 3,
  `systemctl show techi-agent.service -p DevicePolicy -p DeviceAllow` shows the effective device policy.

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
| The agent runs as root with no `NoNewPrivileges`, no `ProtectSystem`, `Restart=always`; the unit is world-readable | observed 2026-12-08 (`systemctl show`, file mode 0644, `systemd-analyze security` 9.6 UNSAFE) |
| The unit is `Type=simple`, `RestartUSec=10s`, `Wants=network-online.target`, `WantedBy=multi-user.target`, journal output, no drop-in, no `EnvironmentFile`, no `WorkingDirectory` | observed 2026-12-08 (`systemctl show`); the template matches (Restart delay corrected from 5 s to 10 s) |
| The command line has exactly two options: the configuration option and the enrolment-token option (names only; `-config` and `--config` are the same to the agent's flag parser) | observed 2026-12-08 (option names printed, values never) |
| The binary and its directory are root-owned 0755 under `/usr/local`; the agent's configuration, state and telemetry files are 0600 root inside a 0755 directory **under `/etc`** | observed by name, owner and mode only. Consequence: with `ProtectSystem=full` both `<AGENT_BINARY_DIR>` (self-update, which leaves a `.old` copy) and `<AGENT_STATE_DIR>` (telemetry and state writes) **must** be in `ReadWritePaths`, as the template has them |
| The agent already enrolled (0600 configuration and state file, `agent_id=present` in its start-up line) | observed 2026-12-08 |
| Precedent for a restart: after the vendor-triggered self-update on 2026-12-07 the agent restarted itself and was `operational` in the same second (journal `lifecycle: first_heartbeat -> operational`, `[command-channel] connected`). Heartbeat interval 4m10s, telemetry upload every 15 min, the channel reconnects by itself after an abnormal close (9 close/reconnect pairs in 2 days) | observed in the journal (counts and timestamps only) |
| The start-up line prints `enrollment_token=present` today | observed; after step 4 the value changing to `absent` is the proof that the agent started without the option |
| The agent still needs the token at run time | **NOT VERIFIED** (step 4 gate G1-G5 decides it before anything is revoked) |
| An agent function (`rustdesk_manage`) tries every few minutes to set a per-device password on a remote-support tool that is not installed (220 failures in 3 days) | observed; relevant to OD-04: see the risk text |
| Which remote commands the channel can run; whether it works as a non-root user; whether self-update can be disabled | **NOT VERIFIED** (ask the vendor) |
| Whether revoking the old token at the provider also de-registers the enrolled agent | **NOT VERIFIED** (hence the order below and the cold-start test in step 6) |
| Exposure score after Phase 1 / Phase 1 + 2 (no `User=`) | offline estimate 9.4 to 7.6 / 5.2 on a workstation systemd (versions differ); the live score recorded in step 7 is the evidence |

## 0. Preconditions

- Written approval for the exact steps (OD-04 stays the decision of record; DECISIONS.md and PENDING.md are updated by
  the operator afterwards).
- Provider console access to the enrolment tokens of this agent (to see the agent online, and to revoke).
- A second, independent way into the VM (an open SSH session that stays open, because the restart interrupts the very
  channel being changed).
- A maintenance window outside any release and outside a backup run (`systemctl list-timers 'techi-backup*'`).
- The connectivity check below saved as `agent-check.sh` on the operator workstation (it is run through
  `ssh <host> 'bash -s -- <since>' < agent-check.sh`, so nothing is installed on the VM).

### The connectivity check (prints states, counts and timestamps only)

```sh
# agent-check.sh <journal-since>   default -10min. No journal line is ever shown, so no token-bearing line can reach the screen.
SINCE="${1:--10min}"
systemctl show techi-agent.service -p ActiveState -p SubState -p NRestarts -p ActiveEnterTimestamp
PID=$(systemctl show techi-agent.service -p MainPID --value)
J() { sudo journalctl -u techi-agent.service --since "$SINCE" --no-pager -o cat; }
echo "established sockets of the agent: $(sudo ss -Htn state established -p | grep -c "pid=$PID,")"
echo "heartbeat succeeded:              $(J | grep -c 'heartbeat succeeded')"
echo "became operational:               $(J | grep -c 'first_heartbeat -> operational')"
echo "command-channel connected:        $(J | grep -c '\[command-channel\] connected')"
echo "command-channel disconnected:     $(J | grep -c '\[command-channel\] disconnected')"
echo "last channel event:               $(J | grep -E '\[command-channel\] (connected|disconnected)' | tail -1 | awk '{print $2, $4}')"
echo "last heartbeat at:                $(J | grep 'heartbeat succeeded' | tail -1 | awk '{print $2}')"
echo "auth or enrolment errors:         $(J | grep -ciE 'unauthori[sz]ed|forbidden|revoked|invalid token|token (expired|invalid)|enrol[l]?ment (failed|required|error)|(^|[^0-9])(401|403)([^0-9]|$)')"
echo "startup flag:                     $(J | grep 'startup diagnostics' | tail -1 | grep -oE 'enrollment_token=[a-z]+')"
```

Baseline output observed on 2026-12-08 with `-12min` (healthy, no restart in the window): `ActiveState=active`,
`SubState=running`, `NRestarts=0`, established sockets 2, heartbeat succeeded 3 (one per 4m10s), became operational 0,
channel events 0 (the window has no change), auth or enrolment errors **0**, startup flag empty. With `-2d`: heartbeat 690,
became operational 1, connected 10, disconnected 9, last channel event `connected`, errors 0, startup flag
`enrollment_token=present`.

Pass criteria used below (a window that starts at the restart time):

| Gate | Criterion |
|---|---|
| G1 | `ActiveState=active`, `SubState=running`, `NRestarts=0`, `ActiveEnterTimestamp` = the restart |
| G2 | `became operational` = 1 within 90 s of the restart, and `startup flag` shows the token option is gone (`enrollment_token=absent`) |
| G3 | `command-channel connected` is at least 1 and the `last channel event` is `connected` (a later `disconnected` without a following `connected` is a FAIL) |
| G4 | `heartbeat succeeded` is at least 2 after 5 minutes (one per 4m10s) and `last heartbeat at` is less than 5 minutes old |
| G5 | `auth or enrolment errors` = 0, established sockets at least 1, and the provider console shows the device online |

## 1. Read-only baseline (no secret is printed)

```sh
systemctl show techi-agent.service -p User -p NoNewPrivileges -p ProtectSystem -p Restart -p RestartUSec -p Type -p MainPID
stat -c '%a %U:%G %n' <UNIT_FILE>            # mode and owner only
# is a token-like option present? prints a count, never the value:
systemctl show techi-agent.service -p ExecStart --value | grep -ciE 'enrollment-token'     # expect 1 today, 0 after step 4
systemd-analyze security techi-agent.service --no-pager | tail -1       # baseline exposure score (9.6 UNSAFE on 2026-12-08)
ssh <host> 'bash -s -- -12min' < agent-check.sh      # record the output (the connected baseline)
```

Do not print the unit or its `ExecStart` value at any step (never `systemctl cat`, never `systemctl status`, never a bare
`ps`: all of them show the token). To learn `<AGENT_BINARY>` and `<AGENT_CONFIG_FILE>`, read them with a filter that prints only those two
arguments, for example
`systemctl show techi-agent.service -p ExecStart --value | grep -oE 'path=[^ ;]+'` for the binary and, for the
configuration file, `tr '\0' '\n' </proc/<MainPID>/cmdline | awk 'p ~ /^--?config$/ {print} {p=$0}'` (prints the value
after the configuration option only; the live unit spells it `-config`, which the agent treats like `--config`; the
`-config=<file>` form is not used today, NOT VERIFIED for future units). `<AGENT_BINARY_DIR>` is the binary's directory; `<AGENT_STATE_DIR>` is the directory of
the configuration file (list it by name, owner and mode only).

## 2. Back up the current unit, privately

The backup contains the old token until it is revoked, so it is created 0600 and is deleted in step 7.

```sh
sudo install -m 0600 -o root -g root <UNIT_FILE> \
  <UNIT_FILE>.pre-<STAMP>
sudo chmod 0600 <UNIT_FILE>.pre-<STAMP>
stat -c '%a %U %n' <UNIT_FILE>.pre-<STAMP>   # expect 600 root
```

## 3. Prepare the new unit (on the operator workstation, never containing a token)

Copy `deploy/host/techi-agent/techi-agent.service` and replace the placeholders from step 1. The live unit is
`Type=simple` with a 10 s restart delay, which the template already uses, so no `Type=` change is needed. Remove the
`-config` option only if the running unit does not use it (it does). Check:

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

What Phase 1 changes in behaviour (so that nothing surprises the operator): `ProtectSystem=full` makes `/usr`, `/boot`
and `/etc` read-only for the agent except `ReadWritePaths`, so a remote command that installs or upgrades packages or
edits system files will fail; `NoNewPrivileges` stops set-uid escalation by its child commands; `UMask=0077` makes files
the agent creates private (its own files are already 0600). Everything the agent does today (heartbeat, telemetry,
inventory, self-update, command channel) writes only to the two read-write paths or to the journal.

## 4. Restart the agent and run the connectivity gate (one maintenance action)

```sh
sudo systemctl restart techi-agent.service
sleep 90
ssh <host> 'bash -s -- -3min' < agent-check.sh       # gates G1, G2, G3 (the since-window is the restart)
sleep 240
ssh <host> 'bash -s -- -6min' < agent-check.sh       # gate G4, G5
systemctl show techi-agent.service -p ExecStart --value | grep -ciE 'enrollment-token'    # expect 0
```

Expected (healthy), second run: `ActiveState=active`, `SubState=running`, `NRestarts=0`, sockets at least 1, heartbeat
succeeded 2, became operational 1, connected at least 1, last channel event `connected`, errors 0,
`startup flag: enrollment_token=absent` (the exact text is NOT VERIFIED: any value other than `present` proves the option
is gone), and the provider console shows the device online. The old token is still valid at this point, so this proves
only that the agent **does not send it**; steps 5 and 6 prove it is not needed.

## 5. Decide whether the agent still needs a token

- All of G1-G5 pass: **the agent authenticates from its own configuration and state, not from the option.** No new
  token is created. Go to step 6.
- G2 or G3 fails (the agent starts but does not connect, or the journal asks to enrol): roll back (section "Rollback",
  variant A; the old token still works because it has not been revoked), confirm G1-G5 pass again on the old unit, then
  use the re-enrolment path (section "Re-enrolment") with a **new, short-lived** token, and only then continue.

## 6. Revoke the old token at the provider (operator, in the provider console)

Revoke or expire the old enrolment token (keep a screenshot of the console showing the token as revoked, with no value
in it). Then:

```sh
sleep 600
ssh <host> 'bash -s -- -10min' < agent-check.sh       # expect heartbeat succeeded 2 or 3, errors 0, no new disconnect
# cold-start test AFTER revocation (this is what proves revocation did not de-register the agent):
sudo systemctl restart techi-agent.service ; sleep 90
ssh <host> 'bash -s -- -3min' < agent-check.sh        # G1, G2, G3 again
sleep 240
ssh <host> 'bash -s -- -6min' < agent-check.sh        # G4, G5 again
```

If any gate fails after revocation, the revocation de-registered the agent: follow "Re-enrolment" with a new token
(Variant B). The previous unit is useless then. Never place the new value in the unit file.

## 7. Verify and clean up

```sh
systemctl show techi-agent.service -p NoNewPrivileges -p ProtectSystem -p User
systemd-analyze security techi-agent.service --no-pager | tail -1     # lower than the step 1 baseline (estimate 7.6)
systemctl show techi-agent.service -p ExecStart --value | grep -ciE 'enrollment-token'   # expect 0
sudo grep -ci 'enrollment-token' <UNIT_FILE>        # expect 0
tr '\0' '\n' </proc/$(systemctl show techi-agent.service -p MainPID --value)/cmdline | grep -ci 'enrollment'   # expect 0 (count only)
stat -c '%a %U %n' <UNIT_FILE>
sudo shred -u <UNIT_FILE>.pre-<STAMP>               # only after step 6 is confirmed
```

Also remove the old token from anywhere an operator copied it (password manager entry marked revoked, ticket text) and
tell the operators that earlier audit output exposed the old value (finding F-05): revocation, not deletion, is the
control.

Acceptance (roadmap P0-03): the old token is revoked; the unit holds no secret; the agent is connected (G1-G5 after
step 6); a `systemd-analyze security` score below the baseline is recorded; OD-04 is recorded (section "Risk acceptance").
Record the result in a deployment record under `docs/evidence/deploy/` (values: the unit's sha256, the two scores, the
gate outputs, the time; no token, no address).

## Rollback

- **Variant A (before the old token is revoked):**
  `sudo install -m 0600 -o root -g root <UNIT_FILE>.pre-<STAMP> <UNIT_FILE>`
  `&& sudo systemctl daemon-reload && sudo systemctl restart techi-agent.service`,
  then `agent-check.sh -3min` shows G1-G3 (and `startup flag: enrollment_token=present` again). Time: under 2 minutes.
  The restored unit carries the old token, so it stays 0600 (systemd reads units as root; the former world-readable
  0644 mode was finding A1-01 and is not restored).
- **Variant B (after revocation):** the old unit is useless; use "Re-enrolment" with a new token and the Phase 1 unit.
- A change that breaks a remote command is removed by deleting the Phase 2 drop-in (or the single line), then
  `systemctl daemon-reload && systemctl restart techi-agent.service`.
- If the VM cannot be reached through the agent's channel, the second SSH session or the hypervisor console is the way
  back; the agent is not the only way into the host.

## Re-enrolment (only if step 5 or 6 requires it)

1. In the provider console create a new token with the shortest expiry the provider allows.
2. Install `deploy/host/techi-agent/techi-agent-enroll.service` (placeholders replaced) to
   the systemd unit directory, `systemctl daemon-reload`.
3. Create `<ENROLLMENT_CREDENTIAL_FILE>` (0600 root, empty), put the token into it with an editor (never on a command
   line), `systemctl start techi-agent-enroll.service`, then `shred -u <ENROLLMENT_CREDENTIAL_FILE>`.
4. Start the normal unit, run the connectivity gate (G1-G5), expire the token at the provider, remove the enrolment unit
   (`rm`, `daemon-reload`).
Limit: the agent takes the token only as a command-line option, so it is visible in the process arguments for the
seconds the one-shot runs (NOT VERIFIED whether the vendor offers a file or environment option: ask).

## Phase 2 (optional, separate approval)

`deploy/host/techi-agent/techi-agent.hardening-phase2.conf` is a drop-in with a stricter file-system view, a private
`/tmp`, namespace and address-family limits, and commented-out `User=` / `CapabilityBoundingSet=` lines. Install it only
after the vendor confirmed what the channel needs (otherwise a remote command may fail silently). Test: install, restart,
run `agent-check.sh` (G1-G5), run one harmless command through the provider console, compare `systemd-analyze security`
(offline estimate 5.2 without `User=`). Remove it on any failure. `MemoryDenyWriteExecute=yes` is the line most likely to
break a Go agent that loads plugins; it is the first one to remove.

## Self-update policy (part of the OD-04 text)

The agent replaces its own binary (observed: vendor-triggered update to a new version on 2026-12-07, checksum verified by
the agent, old binary kept as a `.old` copy). Phase 1 keeps that possible (the binary directory is writable), so the
operator decides one of: **(a) approved updates**: make the binary directory read-only for the service (drop it from
`ReadWritePaths`; updates then fail and are performed by the operator after review); **(b) monitored updates**:
keep it writable and review `journalctl -u techi-agent.service | grep self_update` weekly, recording
`sha256sum <AGENT_BINARY>` after each change. Recommendation: (b) now, (a) when the vendor can sign or pin versions.

## Risk acceptance text for OD-04 (the operator signs, DECISIONS.md and PENDING.md then record it)

> OD-04, option B (keep with reduced privileges), risk acceptance dated `<DATE>` by `<OPERATOR>`.
> The TECHI Agent remains installed on the production VM because the operator requires remote management. It holds an
> outbound command channel to its vendor and runs with root privileges; what remote commands it can execute, and whether
> it can run without root, are NOT VERIFIED. One of its functions repeatedly tries to configure a remote-support tool that
> is not installed on the VM; installing such a tool is a host change that requires the operator's written approval, and
> whether the agent can install it by itself is NOT VERIFIED (asked of the vendor on `<DATE>`). The following controls
> apply: the enrolment token is no longer present in any unit file or process argument, the old token was revoked on
> `<DATE>` and the agent was re-verified connected after the revocation, the unit runs with the Phase 1 restrictions of
> `deploy/host/techi-agent/techi-agent.service` (which also make package installation and system-file edits by remote
> commands fail), self-updates follow policy `<(a) or (b)>`, and every `self_update` and `command-channel` journal event
> is reviewed `<weekly>`. The residual risk is that a compromise of the vendor channel or of the operator's provider
> account gives root command execution on the trading host, which bypasses every container control. It is accepted for
> the PAPER-only, broker-writes-locked state of the system. This acceptance does not cover lifting any trading lock, any
> DEMO activation or any REAL account: before one of those, Phase 2 hardening or removal of the agent (OD-04 option A) is
> re-decided. Review date: `<DATE + 90 days>`, or earlier on any vendor security notice. Owner: `<OPERATOR>`.
