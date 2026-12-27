# Runbook: Telegram or e-mail alerts from the health-check outbox and the external heartbeat (P1-08, OD-27)

**State (2026-12-22): Telegram is installed and enabled (section 1a). E-mail: prepared in Git, NOT installed, NOT enabled.** OD-27 is decided (e-mail; operator, 2026-11-30:
"For this release, journal and durable outbox are sufficient. Do not invent SMTP credentials or enable an unconfigured
sender."). No provider, account or credential exists. Until the operator supplies them, every mail action exits 3
(BLOCKED) and the alerts stay in the journal and the outbox. Nothing here is a second monitoring platform: the health
check (`techi-healthcheck`, timer every 5 minutes) is unchanged and still writes the outbox.

| Piece | Where | What it does |
|---|---|---|
| Drainer | `deploy/techi_ops/alerting.py`, entry point `deploy/bin/techi-alert` | `drain`: one mail per pending outbox alert over verified TLS; `test-alert`; `heartbeat` |
| Units | `deploy/systemd/techi-alert-mail.service` / `.timer` | TEMPLATES: `drain --execute` every 5 minutes |
| Config template | `deploy/config/alert-mail.json.example` | placeholders only: counts as "not configured" |
| Outbox | `/var/lib/techi-ops/alerts.jsonl` (root, 0600) | written by the health check, append-only; the drainer never changes it |
| Delivery ledger | `/var/lib/techi-ops/alert-mail-ledger.jsonl` (root, 0600) | append-only: `sending` / `delivered` / `failed` / `rejected` / `uncertain` / `requeued` / `acknowledged` / `expired` / `invalid` per alert |

Delivery rules (tested in `tests/test_alert_mail.py`): a delivered alert is never sent again. A transient failure
(connection, TLS or timeout error, a refused sender) is `failed`: the run stops and the next run retries it; after a 4xx
reply to one message the run goes on with the next alert and tries that one again later. A permanent
refusal of one message (5xx to RCPT or DATA, for example a spam filter) is `rejected` with the SMTP code only, never
retried, and the run continues with the next alert (three consecutive refusals stop the run: most likely a
configuration problem). Delivery is at most once: a connection lost during the data phase (`uncertain`), or a run
killed between `sending` and its outcome, makes the alert AMBIGUOUS; it is never retried automatically and every run
exits 4 until the operator decides (section 5). Alerts older than `max_alert_age_hours` (default 24) are recorded `expired`, not mailed (no backlog storm
at the first activation), except the last alert of a check that is still critical: it is sent however old it is; at most `max_per_run` (10) per run and `max_per_hour` (30) per rolling hour. STARTTLS or
implicit TLS only, certificate and host name always verified, TLS 1.2 or newer. The password is read only from the
credential file named in the config, never from the environment, and never printed.

No critical alert is lost (P1-15; installed 2026-12-22 22:46 UTC, `docs/evidence/ops/ALERT_TOOLS_20261222.json`):

- an alert the outbox did not take (full disk, locked file) is kept in the state file of the health check and written first by
  the next run, also when the check has recovered. Only when the state file cannot be written either can a short failure
  pass without a message; the unit then ends with exit 2 and the journal says so;
- a check that stays critical is reminded after one hour, then every six hours; a warning is not. Reminders missed during an
  outage arrive as one;
- a line torn by an interrupted write no longer takes the next alert with it. It is reported once as `alert_outbox: ok -> WARN`:
  an alert may be missing, so look at `techi-healthcheck`;
- Telegram only: a message refused with 400 or 413 is replaced at once by a short plain form. If that is refused too,
  the chat is the reason and every alert stays pending.

A used-up daily maximum is no fault (operator, 2026-12-22; installed with P1-15). The `scheduler` check stays ok, with
the reason in its text, while no scheduled run can be due: the maximum chosen in the dashboard is used up (UTC day), and for two
periods (120 minutes at 60) after 00:00 UTC or after a change of the schedule. It still warns when:

- the scheduler itself stopped: its own state row is older than two periods, or (FIXED_INTERVAL) names an error;
- an analysis is queued or running for more than 90 minutes, or the newest scheduled request never started;
- runs are possible again and none starts within two periods. Starts that begin to fail DURING the pause therefore show at the
  latest at 02:00 UTC of the next day; nothing can show them earlier, because nothing is started;
- a warning about missing runs was there before the schedule was changed: only a real run ends it.

**Install and rollback** (P1-15 and the daily maximum are ONE set; the six files import from each other). Needs the operator's
written approval of this exact action. `tools/release/alert_tools_install.sh` does the whole of it:

- it refuses, with nothing changed, a file that does not match the manifest, a full disk, a host where a backup or the daily
  summary runs or starts within ten minutes, and installed tools that do not load or whose own dry run already fails (an
  alert whose delivery is unclear counts: answer it first, section 5);
- it prints the way back before anything stops, keeps the old files and this script in the backup directory, stops the three timers for about a minute and exchanges `common.py`, `dbroles.py`, `telegram.py`,
  `alerting.py`, `monitor.py`, `daily_summary.py` by rename. A lost connection or Ctrl-C does not stop it from there on;
- it then loads every module, asks for a NEW health report (an import error ends with exit 1, which systemd counts as a
  success; one that takes more than four minutes is stopped), compares each check with before (a higher level is a failure) and
  repeats the dry runs. Any failure puts the old files back, and every end starts the timers; a timer that does not start is
  named and ends with an error;
- only a power loss or SIGKILL in that minute leaves work: run the printed rollback, or the same install again. Both start
  timers that stand still, also when they say `ALREADY INSTALLED` or that the old files are in use already;
- it changes no unit, schedule, setting, outbox line or delivery record and deletes nothing: the backup directory and
  `/opt/techi/deploy/.alert-tools-work` stay.

```bash
# developer machine, the commit whose full CI and Security passed
bash tools/release/alert_tools_install.sh stage <commit> /tmp/alert-tools-stage     # then copy the directory to the host
# host
sudo bash <stage>/alert_tools_install.sh install <stage>          # prints the backup directory /root/alert-tools-<time>
sudo bash <stage>/alert_tools_install.sh rollback <backup>        # the way back, at any later time
```

LAB proof (Ubuntu 24.04 and 26.04, real systemd, stand-ins for Docker, PostgreSQL and Telegram):
`bash tools/release/alert_tools_rehearsal.sh 18857ee <commit> ubuntu:26.04`.

Since 2026-12-22 the `backup` check is also `crit` when the backup or prune unit failed, and `worker` when the
research launcher unit is not running; `backup` warns when a backup job needs 70 % of its memory limit. Without a channel they
are visible only in the journal, the outbox and the dashboard. A planned restart of the launcher can show `crit` for one
check; it clears at the next one.

**Channel (operator direction 2026-12-22): Telegram first (section 1a); e-mail stays prepared (section 1) and is deferred.**

## 1a. Telegram: installed and enabled 2026-12-22 (`docs/evidence/ops/P0_BACKUP_TELEGRAM_20261222.json`)

One bot, one private chat, one direction: the tool sends and never reads or obeys a message. An alert holds the check
name, the levels, the time and the detail line; addresses and long numbers are removed, because bot messages are stored
by Telegram and are not end-to-end encrypted. Anyone with the bot token can send as the bot and read what is written to it.

The operator, in Telegram: open `@BotFather`, `/newbot`, choose a name; keep the token out of every chat, document and
command line. Open the new bot and press **Start**. Then on the host, after a written approval of the installation:

```bash
# files of the release commit through the manifest (host-tooling-install.md section 2):
#   techi_ops/common.py, techi_ops/telegram.py, techi_ops/alerting.py, techi_ops/monitor.py, bin/techi-alert
CRED=<absolute path outside /home and /root; not recorded in Git>
sudo install -o root -g root -m 0600 /dev/null "$CRED"
sudo bash -c 'read -rsp "Bot token: " p; printf "%s\n" "$p" > "$0"; unset p; echo' "$CRED"
sudo /opt/techi/deploy/bin/techi-alert telegram-chats --token-file "$CRED"        # prints: chat_id <number> (private)
sudo install -o root -g root -m 0644 /opt/techi/deploy/config/alert-telegram.json.example /etc/techi/alert-telegram.json
sudoedit /etc/techi/alert-telegram.json                                            # chat_id as a number, credential_file
T="--config /etc/techi/alert-telegram.json"; L="--ledger /var/lib/techi-ops/alert-telegram-ledger.jsonl"
sudo /opt/techi/deploy/bin/techi-alert drain $T $L                                 # dry run: the exact messages
sudo /opt/techi/deploy/bin/techi-alert test-alert $T --execute
sudo /opt/techi/deploy/bin/techi-alert drain $T $L --execute                       # the test alert reaches the chat
```

Then section 4 with `techi-alert-telegram.service` and `.timer`. Sections 5 and 6 apply with the same names; every
`drain` command takes `$T $L`. `HTTP 401` = wrong token, `400` = wrong chat id, `403` = the bot is blocked or was not
started, `429` = too many messages: the alert stays pending in all four cases. Revoke a leaked token in `@BotFather`
(`/revoke`). An alert reaches the chat within about 10 minutes. It cannot report that the VM itself is down (section 7).

## 1b. The daily PAPER summary (operator request 2026-12-22)

`techi-daily-summary` sends one message a day, ten minutes after the broker's close (17:10 New York time, Monday to
Friday): trades opened, closed, won and lost, net result, closing reasons and positions still open, for **Intraday** and
for **Scalping** apart. The two ledgers are never added up, nor are the evidence classes or experiments of Scalping;
crypto and the shadow experiments are not in it. A small chart shows the last five sessions (for Scalping only the
reliable class of the current experiment). It reports PAPER trades for the operator's monitoring. It is no
evidence for a rule, a parameter or a qualification: these trades lie in the protected period (GOVERNANCE.md section 3).

It reads PostgreSQL in a read-only transaction and appends one line to the outbox; the channels of this runbook deliver
it. The figures therefore stay in the outbox (root only) and, with Telegram, on Telegram's servers. The journal gets no
figure. A second run for the same session writes nothing. An unreadable or hanging database sends a warning and the runs
of 17:40 and 19:10 try again. After an outage only the last ended session is reported; to repeat a session by hand, start
the service before the next close (17:00 New York).

```bash
# files of the release commit through the manifest (host-tooling-install.md section 2):
#   techi_ops/common.py, techi_ops/telegram.py, techi_ops/alerting.py, techi_ops/daily_summary.py, bin/techi-daily-summary
# the manifest does not cover deploy/systemd: compare techi-daily-summary.{service,timer} by hand (section 2)
sudo bash -c 'set -a; . /etc/techi/compose-stack.env; exec /opt/techi/deploy/bin/techi-daily-summary'   # dry run
sudo install -o root -g root -m 0644 /opt/techi/deploy/systemd/techi-daily-summary.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start techi-daily-summary.service        # the last ended session; the alert timer delivers it
sudo systemctl enable --now techi-daily-summary.timer
```

Install `telegram.py` BEFORE `alerting.py` and roll back in the reverse order: the new `alerting.py` cannot send through
the old `telegram.py` (alerts would stay pending). An agent never displays the figures, the signs or the chart: it runs the
dry run, and a `techi-alert drain` dry run while a summary is pending, with `>/dev/null` and reads the exit status. Off again:
`sudo systemctl disable --now techi-daily-summary.timer`.

## 1c. The automatic record of the A7 decision scorecard (OD-07, operator request 2026-12-27)

`techi-scorecard.timer` starts the existing command `maq-api a7 scorecard-update` inside the running api container, every hour, at the
lowest priority. The command decides everything: it takes only sessions that are over, records each once and changes no rule of the
measurement. Then it writes the file that the dashboard shows (AI & Fusion, Controls). No provider call, no restart of the api or of MT5.

- **Times:** a session ends at 17:00 New York time and can be recorded 4 h 07 min later. The first start after that records it: 03:42 in
  Tirana (02:42 UTC in winter, 01:42 UTC in summer), and 02:42 in Tirana in the weeks when only one side has changed its clock. A start
  missed while the server was off is made up, and every start records all sessions still missing.
- **No duplicates:** three separate guards: a recorded session is no longer listed, its record can only be version 1, and the database holds
  (kind, session, version) once.
- **Failure:** a message (`scorecard_od07`) at the first failed start, once a day while it lasts, and one when it works again. It covers a
  session that failed, a command that ended with an error or did not end, and a missing container or database. A session recorded without one
  usable quote gives one message of its own (`scorecard_od07_session`): it is final and is not tried again. The message cannot report that the server itself is down (section 7) or that the timer was switched off: the page then says "overdue".
- The quotes stay for weeks (`A7_DECISION_SCORECARD.md`), so a failure of some days loses nothing.

```bash
# compare the three files with the commit first: bin/techi-scorecard-record, systemd/techi-scorecard.{service,timer}
sudo install -o root -g root -m 0600 /dev/null /etc/techi/scorecard.env    # TECHI_SCORECARD_OPERATOR=<an enrolled operator>
sudo install -o root -g root -m 0755 techi-scorecard-record /opt/techi/deploy/bin/
sudo install -o root -g root -m 0644 techi-scorecard.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo /opt/techi/deploy/bin/techi-scorecard-record                          # dry run: the status only
sudo systemctl start techi-scorecard.service && sudo systemctl enable --now techi-scorecard.timer
```

The api image must know `--display` (v03.39.0 or later). Off again: `sudo systemctl disable --now techi-scorecard.timer`. The records stay.

## 1. What the operator provides for e-mail (nothing is invented by an agent)

1. An SMTP submission service (a mail provider or the organisation's relay) and its **host name**, **port** and
   **security**: `starttls` (usually port 587) or `tls` (implicit TLS, usually port 465). Plain SMTP is refused.
2. The **sender address** (`from`) the provider allows for that account, and **1 to 5 recipient mailboxes** (`to`).
3. The SMTP **user name** and its **password**. The password goes into a root-owned file with mode 0600 that holds
   only that one ASCII line; its path is written in the config (choose it on the host, outside `/home` and `/root`,
   which the unit's `ProtectHome=yes` hides; do not record it in Git).
   A relay without authentication: leave out both `username` and `credential_file`.
4. Only for a private certificate authority: a CA file (`ca_file`). Public providers need none.

## 2. Install (operator, after a written approval of this exact action)

Stage the release commit's `deploy/techi_ops/common.py`, `telegram.py`, `alerting.py`, `monitor.py` and
`deploy/bin/techi-alert` through the host tooling manifest (`host-tooling-install.md` section 2: it covers `deploy/bin`, `deploy/techi_ops` and
`deploy/host`, and their sha256 lines are checked before installing). The manifest does NOT cover `deploy/systemd`:
before section 4 compare each unit template by hand with the release commit
(`sha256sum <staged file>` against `git show <release-commit>:deploy/systemd/<name> | sha256sum`).

```bash
# 1. config (non-secret values only), then edit the placeholders
sudo install -o root -g root -m 0644 /opt/techi/deploy/config/alert-mail.json.example /etc/techi/alert-mail.json
sudoedit /etc/techi/alert-mail.json
# 2. credential file: typed, never echoed, never in the shell history (CRED = the path written in the config)
sudo install -o root -g root -m 0600 /dev/null "$CRED"
sudo bash -c 'read -rsp "SMTP password: " p; printf "%s\n" "$p" > "$0"; unset p; echo' "$CRED"
# 3. dry run: validates config + credential mode, prints the exact messages of the next run, no connection
sudo /opt/techi/deploy/bin/techi-alert drain
```

The first dry run lists the outbox alerts of the last 24 hours that would be mailed; older ones would be recorded
`expired`. If that is not wanted, lower `max_alert_age_hours` for the first run and raise it again afterwards.

## 3. Test alert (acceptance: "a test alert reaches the mailbox")

```bash
sudo /opt/techi/deploy/bin/techi-alert test-alert --execute   # appends one synthetic test_alert line to the outbox
                                                              # (exit 3 BLOCKED while /etc/techi/alert-mail.json is absent)
sudo /opt/techi/deploy/bin/techi-alert drain                  # dry run: shows "... test_alert ok -> OK (TEST)"
sudo /opt/techi/deploy/bin/techi-alert drain --execute        # sends it; then check the mailbox (and spam folder)
sudo tail -n 2 /var/lib/techi-ops/alert-mail-ledger.jsonl     # "sending" then "delivered"
```

Exit 1 with `SSLCertVerificationError` (also a host-name mismatch), `SMTPAuthenticationError 535` or
`SMTPNotSupportedError: server does not offer STARTTLS` means a wrong host, port, security mode or credential: nothing was delivered, the alert stays pending.

## 4. Enable the timer (separate approval; only after section 3 succeeded)

```bash
sudo install -o root -g root -m 0644 /opt/techi/deploy/systemd/techi-alert-mail.service \
  /opt/techi/deploy/systemd/techi-alert-mail.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/techi-alert-mail.service
sudo systemctl daemon-reload
sudo systemctl start techi-alert-mail.service && journalctl -u techi-alert-mail -n 20 --no-pager
sudo systemctl enable --now techi-alert-mail.timer
systemctl list-timers techi-alert-mail.timer
```

An alert written by the health check reaches the mailbox within about 10 minutes (two 5-minute timers).

## 5. Operation

Exit status of `drain`: 0 done; 1 a transient failure (retried by the next run) or a permanent rejection (recorded);
2 refused (configuration, credential file, ledger mismatch); 3 BLOCKED (no sender configured); 4 ambiguous alerts
wait for the operator (takes precedence over 1).


- **Exit 4, `AMBIGUOUS alert(s)` in the journal** (the unit shows as failed): the named alerts may or may not have
  reached the mailbox. Check the mailbox (the alert id is in the `X-TECHI-Alert-Id` header and the `alert id:` line
  of the body), then record the decision as a NEW ledger record (the ledger is never edited; a dry run without `--execute`
  shows what would be written):
  - it arrived: `sudo /opt/techi/deploy/bin/techi-alert drain --execute --acknowledge <id>` (never sent again);
  - it did not: `sudo /opt/techi/deploy/bin/techi-alert drain --execute --requeue <id>` (sent by this run);
  - `all` instead of an id applies to every ambiguous alert.
- **Exit 1 with `rejected: RCPT 5xx` or `DATA 5xx`**: the provider refused that message permanently; it is recorded
  and not retried. Repeated rejections point at the sender address, the recipients or the provider's policy.
- **Refused: the outbox no longer matches the delivery ledger**: someone rewrote or truncated the outbox. Nothing is
  sent (a re-send could duplicate every alert). Never edit the outbox or the ledger. To start over deliberately: stop
  the timer, rename both files with the same date suffix (they are evidence; never delete them), start the timer.
- Size: one outbox line per state change or reminder (a few hundred bytes); no rotation is needed in normal operation.

## 6. Rollback

```bash
sudo systemctl disable --now techi-alert-mail.timer
sudo rm /etc/systemd/system/techi-alert-mail.service /etc/systemd/system/techi-alert-mail.timer
sudo systemctl daemon-reload
sudo mv /etc/techi/alert-mail.json /etc/techi/alert-mail.json.disabled   # the drainer is BLOCKED again (exit 3)
```

The health check, the journal and the outbox are untouched by every step. The ledger stays as evidence. Revoking the
SMTP password at the provider and removing the credential file are operator-only actions.

## 7. External heartbeat (dead-man check): plan for operator approval, nothing built outside the VM

Goal (roadmap P1-08): an alert when the VM or its health check stops, from **outside** the VM, within 15 minutes.
Mail from the VM cannot report the VM's own death.

What exists in Git now:
- the health check writes its sanitized report (`--report /var/lib/techi-host-health/health.json`, 0644, names and
  levels only) at every timer run, so the report's `generated_at` is the heartbeat;
- `techi-alert heartbeat [--max-age-minutes 15] [--json]` is the probe: exit 0 while the report is fresh, exit 2 when it
  is stale, missing or unreadable; it prints one line (`HEARTBEAT OK age=180s overall=warn`), no detail.

What is missing is the checker on another machine. Options, each needing the operator's approval:

| Option | How | Needs | Covers |
|---|---|---|---|
| A (recommended) push | a VM timer every 5 minutes runs `techi-alert heartbeat` and, only on exit 0, makes one HTTPS request to the push URL of a dead-man monitor outside the VM (for example the monitoring tool on the NPM host, or a hosted dead-man service); the monitor e-mails when no ping arrives for 5 minutes past the expected 5-minute interval | the monitor; the push URL kept as a root 0600 file (it is a token); an egress rule for that one destination; a small unit (about 10 lines, not written yet) | VM down, Docker or timer stopped, report stale, network loss |
| B pull | the checker on the NPM host connects to the VM with a dedicated key restricted to `command="/opt/techi/deploy/bin/techi-alert heartbeat --json",restrict` and alerts on exit not 0 or no answer | a host user and key (host access change), the checker | the same, but adds inbound access to the VM |
| C liveness only (no VM change) | the NPM host's existing checker polls the public `/api/v1/livez` through NPM | nothing on the VM | API reachable; does NOT see a dead health-check timer |

Timing for the acceptance "a missed heartbeat alerts in at most 15 minutes": report every 5 minutes; push every
5 minutes; the monitor's grace period 5 minutes, so the alert fires 10 to 15 minutes after the last good run. C can run
together with A or B.
