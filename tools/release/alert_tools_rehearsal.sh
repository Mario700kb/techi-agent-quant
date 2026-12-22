#!/usr/bin/env bash
# LAB only: rehearse alert_tools_install.sh in a throw-away Ubuntu container with a real systemd and no network. Docker,
# PostgreSQL and Telegram are stand-ins with invented data. Usage: alert_tools_rehearsal.sh OLD_COMMIT NEW_COMMIT [IMAGE]
set -euo pipefail
cd "$(dirname "$0")/../.."
OLD=$(git rev-parse --verify "$1^{commit}"); NEW=$(git rev-parse --verify "$2^{commit}"); IMAGE="${3:-ubuntu:26.04}"
NAME="techi-alert-lab-$$"; WORK=$(mktemp -d)
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT
LAB="techi-access-lab:$(printf %s "$IMAGE" | tr -c 'a-z0-9.' '-')"  # the same cached packages as access_rehearsal.sh
docker build -q --platform "linux/$(docker info --format '{{.Architecture}}' | sed 's/aarch64/arm64/;s/x86_64/amd64/')" -t "$LAB" - >/dev/null <<DOCKER
FROM $IMAGE
RUN apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y sudo openssh-server openssh-client python3 procps util-linux bsdutils systemd systemd-sysv dbus dbus-user-session libpam-systemd >/dev/null
DOCKER
mkdir "$WORK/old"; git archive "$OLD" deploy | tar -xf - -C "$WORK/old"
git show "$NEW:tools/release/alert_tools_install.sh" > "$WORK/tool.sh"; bash "$WORK/tool.sh" stage "$NEW" "$WORK/stage"
docker run -d --name "$NAME" --network none --privileged --cgroupns=private --tmpfs /run --tmpfs /run/lock "$LAB" /sbin/init >/dev/null
for _ in $(seq 40); do docker exec "$NAME" systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded' && break; sleep 0.5; done
docker exec "$NAME" mkdir -p /opt/techi
docker cp -q "$WORK/old/deploy" "$NAME:/opt/techi/deploy"; docker cp -q "$WORK/stage" "$NAME:/root/stage"
docker exec -i "$NAME" bash -s <<'LAB'
set -uo pipefail
fails=0
ok() { echo "  ok    $1"; }
bad() { echo "  FAIL  $1"; fails=$((fails + 1)); }
yes() { local what="$1"; shift; if "$@" >/tmp/out 2>&1; then ok "$what"; else bad "$what: $(tail -4 /tmp/out)"; fi; }
no() { local what="$1" text="$2"; shift 2; if "$@" >/tmp/out 2>&1; then bad "$what was accepted"
  elif grep -q -- "$text" /tmp/out; then ok "$what"; else bad "$what: other reason: $(tail -3 /tmp/out)"; fi; }
chown -R root:root /opt/techi /root/stage; D=/opt/techi/deploy; O=/var/lib/techi-ops; T=/root/stage/alert_tools_install.sh
mkdir -p $O /var/lib/techi-host-health /etc/techi/docker /var/lib/docker
cat > /usr/bin/docker <<'S'
#!/bin/sh
case "$*" in
  *"'scalping', jsonb"*) echo '{"intraday":{"opened":0,"open_now":0,"closed":[]},"scalping":{"opened":0,"open_now":0,"closed":[],"experiment":"x"}}' ;;
  *IPAddress*) echo 10.0.0.2 ;;
  *snapshot_age_s*) [ ! -e /srv/slow ] || sleep 3; case "$*" in *schedule_error*) [ ! -e /srv/new-query-hangs ] || sleep 987; [ ! -e /srv/new-query-fails ] || exit 1 ;; esac; cat /srv/ops.json ;;
  *psql*) [ ! -p /dev/stdin ] || ! grep -q pg_stat_activity || echo '{"sessions":2,"as_role":2,"superuser":0}' ;;
esac
S
chmod 0755 /usr/bin/docker
# invented: the maximum (44) is used up, the last run started three hours ago, the scheduler ticks
cat > /srv/ops.json <<'J'
{"snapshot_age_s":5,"schedule":{"enabled":true,"max_runs_per_day":44},"mode":{"mode":"ADAPTIVE_HYBRID","periodic_context_minutes":60},"last_scheduled_run_age_s":10800,"last_scheduled_request_age_s":10800,"runs_today":44,"runs_yesterday":0,"schedule_changed_age_s":999999,"schedule_state_age_s":10800,"mode_state_age_s":9,"open_request_age_s":null,"schedule_error":false}
J
echo 'TECHI_COMPOSE_OVERLAYS=compose.onprem.yaml' > /etc/techi/compose-stack.env
touch /opt/techi/techi.env /opt/techi/compose.yaml /opt/techi/compose.onprem.yaml /etc/techi/external-npm.env
mkdir -p /etc/techi/alert; echo '1234567:invented-invented-invented-invent' > /etc/techi/alert/token; chmod 0600 /etc/techi/alert/token
python3 - <<'P'
import json
c=json.load(open("/opt/techi/deploy/config/alert-telegram.json.example"))
c["chat_id"]=1234567; c["credential_file"]="/etc/techi/alert/token"
json.dump(c,open("/etc/techi/alert-telegram.json","w"))
P
for u in techi-healthcheck techi-alert-telegram techi-daily-summary; do cp $D/systemd/$u.service $D/systemd/$u.timer /etc/systemd/system/; done
sed -i 's/^Requires=docker.service$//;s/^After=docker.service$//' /etc/systemd/system/techi-healthcheck.service /etc/systemd/system/techi-daily-summary.service
mkdir -p /etc/systemd/system/techi-healthcheck.service.d
printf '[Service]\nEnvironmentFile=/etc/techi/compose-stack.env\nReadWritePaths=/var/lib/techi-host-health\nExecStart=\nExecStart=/opt/techi/deploy/bin/techi-healthcheck --state %s/health.json --notify stdout --notify outbox:%s/alerts.jsonl --disk / --report /var/lib/techi-host-health/health.json\n' $O $O > /etc/systemd/system/techi-healthcheck.service.d/onprem.conf
printf '[Service]\nType=oneshot\nExecStart=/bin/sleep 5\n' | tee /etc/systemd/system/techi-backup.service > /etc/systemd/system/techi-backup-prune.service
printf '[Timer]\nOnCalendar=2099-01-01\n[Install]\nWantedBy=timers.target\n' | tee /etc/systemd/system/techi-backup.timer > /etc/systemd/system/techi-backup-prune.timer
systemctl daemon-reload; systemctl enable -q --now techi-backup.timer techi-backup-prune.timer techi-healthcheck.timer techi-alert-telegram.timer techi-daily-summary.timer 2>/dev/null
# the real summary timer may be due while the rehearsal runs: its only start is moved far away
mkdir -p /etc/systemd/system/techi-daily-summary.timer.d; printf '[Timer]\nOnCalendar=\nOnCalendar=2099-01-01\n' > /etc/systemd/system/techi-daily-summary.timer.d/lab.conf; systemctl daemon-reload; systemctl restart techi-daily-summary.timer
# an alert of last month expires without a connection: the delivery record is not empty
printf '%s\n' '{"check": "lab", "detail": "invented", "from": "ok", "to": "warn", "ts": "2026-11-01T00:00:00Z"}' > $O/alerts.jsonl; chmod 0600 $O/alerts.jsonl
systemctl start techi-healthcheck.service 2>/dev/null; $D/bin/techi-alert drain --execute --config /etc/techi/alert-telegram.json --ledger $O/alert-telegram-ledger.jsonl >/tmp/drain.log 2>&1
level() { python3 -c 'import json;print(next(c["status"]+" "+c["detail"] for c in json.load(open("/var/lib/techi-host-health/health.json"))["checks"] if c["name"]=="scheduler"))'; }
check() { systemctl reset-failed techi-healthcheck.service 2>/dev/null; systemctl start techi-healthcheck.service 2>/dev/null; }
files() { (cd $D/techi_ops && sha256sum common.py dbroles.py telegram.py alerting.py monitor.py daily_summary.py); }
rest() { (cd / && find opt/techi etc/systemd/system etc/techi -type f ! -name '*.pyc' ! -path 'opt/techi/deploy/techi_ops/*' ! -path 'opt/techi/deploy/.alert-tools-work/*' -print0 | sort -z | xargs -0 sha256sum); }
timers() { [ "$(systemctl is-active techi-healthcheck.timer techi-alert-telegram.timer techi-daily-summary.timer | sort -u)" = active ] \
  && [ "$(systemctl list-timers --no-legend techi-healthcheck.timer techi-alert-telegram.timer techi-daily-summary.timer | grep -vc '^-')" = 3 ]; }
grown() { cmp -s -n "$(stat -c %s "$1")" "$1" "$2"; }
files > /root/old.sha; rest > /root/rest.sha; cp $O/alerts.jsonl /root/outbox.before; cp $O/alert-telegram-ledger.jsonl /root/ledger.before
is_old() { files | cmp -s - /root/old.sha; }
backup() { ls -d /root/alert-tools-* | tail -1; }
yes "control: the delivery record is not empty" test -s /root/ledger.before || cat /tmp/drain.log
yes "control: the old check warns about the used-up maximum" bash -c "$(declare -f level); level | grep -q '^warn schedule ON but no scheduled real run'"

echo "== refusals: nothing changes"
cp -r /root/stage /root/bad; echo '#' >> /root/bad/tree/deploy/techi_ops/monitor.py
no "a changed file is refused" "does not match the manifest" bash $T install /root/bad
systemctl start --no-block techi-backup.service; sleep 1
no "a running backup is waited for" "techi-backup runs" bash $T install /root/stage
while systemctl is-active -q techi-backup.service || [ "$(systemctl show -P ActiveState techi-backup.service)" = activating ]; do sleep 1; done
mkdir -p /etc/systemd/system/techi-backup.timer.d; printf '[Timer]\nOnCalendar=\nOnCalendar=%s\n' "$(date -u -d '+5 min' '+%F %T UTC')" > /etc/systemd/system/techi-backup.timer.d/x.conf
systemctl daemon-reload; systemctl restart techi-backup.timer
no "a backup in five minutes is waited for" "within ten minutes" bash $T install /root/stage
rm -r /etc/systemd/system/techi-backup.timer.d; systemctl daemon-reload; systemctl restart techi-backup.timer
yes "the old files are untouched" is_old; yes "the timers run" timers

echo "== a set that breaks at run time puts the old files back"
broken() { rm -rf /root/bad; cp -r /root/stage /root/bad; sed -i "$2" /root/bad/tree/deploy/techi_ops/$1.py
  (cd /root/bad/tree && awk '{print $2}' ../manifest.sha256 | xargs sha256sum > ../m && mv ../m ../manifest.sha256); }
broken monitor '0,/^import json$/s//import json, nothere/'
no "an import error in monitor.py" "a module does not load" bash $T install /root/bad
yes "the old files are back" is_old; yes "the timers run" timers
broken alerting '0,/^import json$/s//import json, nothere/'
no "an import error in alerting.py" "a module does not load" bash $T install /root/bad
yes "the old files are back" is_old; yes "the timers run" timers
broken dbroles '0,/^import /s//import nothere, /'
no "an import error in dbroles.py, which no check would show" "a module does not load" bash $T install /root/bad
yes "the old files are back" is_old; yes "the timers run" timers
broken monitor 's/^def main(/def main(*_a, **_k):\n    return 1\n\n\ndef old_main(/'
no "a health check that ends without a report (systemd calls it a success)" "wrote no new report" bash $T install /root/bad
yes "the old files are back" is_old; yes "the timers run" timers
touch /srv/new-query-fails
no "a new query that the database refuses" "worse than before: gateway_data scheduler" bash $T install /root/stage
mv /srv/new-query-fails /srv/was-failing
yes "the old files are back" is_old; yes "the timers run" timers
sleep 1; python3 - <<'P'
import json
p="/var/lib/techi-ops/health.json"; v=json.load(open(p)); v["disk"]="crit"; json.dump(v,open(p,"w"))
P
flock -o $O/alerts.jsonl sleep 60 & held=$!
no "an alert that the locked outbox does not take" "an alert could not be written" bash $T install /root/stage
kill $held; wait $held 2>/dev/null
yes "... is kept" bash -c "grep -q disk $(backup)/data/health.unsent.json"
yes "the old files are back" is_old; yes "the timers run" timers
broken dbroles 's/return 0 if ok else 1$/return 1/'
no "an API role check that passed before and fails now" "the api role check failed" bash $T install /root/bad
yes "the old files are back" is_old; yes "the timers run" timers
sed 's/-s KILL 240 /-s KILL 8 /' $T > /root/short.sh; yes "control: a shorter limit for the next case" bash -c "! cmp -s $T /root/short.sh"
touch /srv/new-query-hangs
no "a health check that never ends" "the health check does not end" bash /root/short.sh install /root/stage
mv /srv/new-query-hangs /srv/was-hanging
yes "... is stopped" bash -c "! pgrep -f '[s]leep 987'"
yes "the old files are back" is_old; yes "the timers run" timers
broken telegram '1s/^/def (:\n/'
no "a syntax error" "no valid Python" bash $T install /root/bad
yes "the old files are untouched" is_old

echo "== no space"
mount -t tmpfs -o size=1m,mode=0700 tmpfs $D/.alert-tools-work; dd if=/dev/zero of=$D/.alert-tools-work/fill bs=1k 2>/dev/null
no "a full disk is refused before the timers stop" "no space for the new files" bash $T install /root/stage
yes "the old files are untouched" is_old; yes "the timers run" timers
umount -l $D/.alert-tools-work

echo "== install"
sleep 1; count=$(ls -d /root/alert-tools-* | wc -l); : > /tmp/install.log
touch /srv/slow  # the health check takes three seconds: the signals meet a running exchange
setsid bash $T install /root/stage > /tmp/install.log 2>&1 &
until grep -qE 'way back|REFUSED' /tmp/install.log; do sleep 0.05; done; sleep 0.3
P=$(pgrep -of 'alert_tools_install.sh install'); sent=0
for s in HUP TERM INT TERM; do kill -$s "$P" 2>/dev/null && sent=$((sent + 1)); sleep 0.1; done; wait $!
yes "control: the four signals met a running installation" [ $sent = 4 ]
yes "HUP, TERM and INT do not stop it" grep -q '^alert-tools: INSTALLED' /tmp/install.log
yes "the new files are in use" bash -c "cd /opt/techi && sha256sum --quiet -c /root/stage/manifest.sha256"
yes "the timers run" timers
yes "control: the API role was checked" grep -qx ok "$(backup)/role"
yes "the used-up maximum is no warning any more" bash -c "$(declare -f level); level | grep -q '^ok daily maximum reached (44/44'"
level
sed -i 's/"mode_state_age_s":9/"mode_state_age_s":9000/' /srv/ops.json; check
yes "a scheduler that stopped during the pause is a warning" bash -c "$(declare -f level); level | grep -q '^warn schedule ON but no scheduled real run'"
yes "units, settings and the other tools are unchanged" bash -c "$(declare -f rest); rest | cmp - /root/rest.sha"
yes "the outbox only grew" grown /root/outbox.before $O/alerts.jsonl
B=$(backup)
yes "a second install changes nothing" bash -c "bash $T install /root/stage | grep -q 'ALREADY INSTALLED'"
yes "... and makes no second backup" [ "$(ls -d /root/alert-tools-* | wc -l)" = $((count + 1)) ]

echo "== rollback"
python3 - <<'P'
import json
p="/var/lib/techi-ops/health.json"; v=json.load(open(p))
v["_unsent"]=[{"ts":"2026-12-22T00:00:00Z","check":"lab","from":"ok","to":"crit","detail":"kept in the state"}]
v["_reminders"]={"backup":{"at":"2026-12-22T00:00:00Z","sent":2}}; json.dump(v,open(p,"w"))
P
printf '%s\n' '{"check": "backup", "detail": "invented", "from": "crit", "reminder": true, "to": "crit", "ts": "2026-12-22T00:00:01Z"}' >> $O/alerts.jsonl
mv /root/stage /root/stage.gone; : > /tmp/rollback.log
mount -t tmpfs -o size=8k tmpfs "$B/data"; dd if=/dev/zero of="$B/data/fill" 2>/dev/null   # nothing more can be kept there
setsid bash "$B/alert_tools_install.sh" rollback "$B" > /tmp/rollback.log 2>&1 & sleep 1
P=$(pgrep -of 'alert_tools_install.sh rollback'); sent=0
for s in HUP TERM INT; do kill -$s "$P" 2>/dev/null && sent=$((sent + 1)); sleep 0.1; done; wait $!
umount -l "$B/data"; mv /root/stage.gone /root/stage
yes "control: the three signals met a running rollback" [ $sent = 3 ]
yes "rollback from the backup alone, with signals and no space" grep -q '^alert-tools: ROLLED BACK$' /tmp/rollback.log
yes "the old files are back" is_old; yes "the timers run" timers
yes "the alert kept in the state was written first" grep -q 'kept in the state' $O/alerts.jsonl
check
yes "the old check runs on the newer state" bash -c "$(declare -f level); level | grep -q '^warn'"
yes "units, settings and the other tools are unchanged" bash -c "$(declare -f rest); rest | cmp - /root/rest.sha"
yes "the delivery record only grew" grown /root/ledger.before $O/alert-telegram-ledger.jsonl
no "a foreign directory is no backup" "no backup of this tool" bash $T rollback /root/stage
yes "installed again after the rollback" bash $T install /root/stage

echo "== a killed run, and a timer that does not start"
stopped() { ! systemctl is-active techi-healthcheck.timer techi-alert-telegram.timer techi-daily-summary.timer | grep -q '^active'; }
in_use() { (cd /opt/techi && sha256sum --quiet -c /root/stage/manifest.sha256 >/dev/null 2>&1); }
sleep 1; yes "back to the old files" bash $T rollback "$(backup)"
killed() { sleep 1; setsid bash $T install /root/stage > /tmp/killed.log 2>&1 &
  until in_use; do sleep 0.05; done; sleep 0.5; kill -9 "$(pgrep -of 'alert_tools_install.sh install')"; wait $! 2>/dev/null
  until flock -n /run/techi-alert-tools.lock true; do sleep 0.2; done; }
killed; yes "control: kill -9 leaves the timers stopped" stopped
yes "the printed way back works" bash $T rollback "$(backup)"
yes "the old files are back" is_old; yes "the timers run" timers
killed; yes "control: kill -9 leaves the timers stopped" stopped
yes "the same install again starts them" bash $T install /root/stage; yes "the timers run" timers
yes "back to the old files" bash $T rollback "$(backup)"
mkdir /etc/systemd/system/techi-alert-telegram.timer.d; printf '[Timer]\nOnBootSec=\nOnUnitActiveSec=\n' > /etc/systemd/system/techi-alert-telegram.timer.d/x.conf
systemctl daemon-reload; sleep 1
no "a timer that does not start is no success" "ATTENTION: start the timers" bash $T install /root/stage
mv /etc/systemd/system/techi-alert-telegram.timer.d /root/x.d; systemctl daemon-reload
yes "... and the next call starts it" bash $T install /root/stage; yes "the timers run" timers
echo "failures: $fails"; exit $((fails > 0))
LAB
