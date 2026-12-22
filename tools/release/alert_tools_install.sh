#!/usr/bin/env bash
# Install or take back the health-check and alert tools as ONE set (P1-15 and the scheduler's daily maximum, AQ #14).
# Runbook: deploy/runbooks/alerting.md. Only after the operator's written approval of this exact action.
#
#   alert_tools_install.sh stage COMMIT DIR      developer machine: the six files of COMMIT, their hashes, this script
#   alert_tools_install.sh install DIR           host, root: replaces the files; any failure puts the old ones back
#   alert_tools_install.sh rollback BACKUP       host, root: BACKUP is the directory that install printed
#
# It changes no unit, schedule, setting, outbox line or delivery record, restarts no container and deletes nothing. The three
# timers stand still for about a minute. Everything that needs disk space is written before they stop; the exchange is then six
# renames, and so is the way back. From there on a lost connection, Ctrl-C or TERM does not stop it, and every end starts the
# timers. It prints check names and levels only: no figure, address, path of a credential or token.
set -uo pipefail
ROOT=/opt/techi; WORK=/opt/techi/deploy/.alert-tools-work; OPS=/var/lib/techi-ops; ENV=/etc/techi/compose-stack.env
REPORT=/var/lib/techi-host-health/health.json
FILES=(common dbroles telegram alerting monitor daily_summary)  # they import from each other: this order, back in reverse
TIMERS=(techi-healthcheck.timer techi-alert-telegram.timer techi-daily-summary.timer)
UNITS=(techi-healthcheck.service techi-alert-telegram.service techi-daily-summary.service)
say() { echo "alert-tools: $*" 2>/dev/null || true; }
die() { say "REFUSED, no installed file was changed: $*"; exit 2; }
paths() { printf 'deploy/techi_ops/%s.py\n' "${FILES[@]}"; }
py() { python3 -I "$@"; }  # -I: nothing is imported from the current directory

state() { systemctl show -P ActiveState "$1"; }
quiet_host() {  # nothing that imports these files may run or start during the exchange
  local unit next
  for unit in techi-backup techi-backup-prune techi-daily-summary; do
    # its timer stands still only after a killed run of this tool: the way back must work then
    [ $unit != techi-daily-summary ] || [ "$(state $unit.timer)" = active ] || [ "$(state $unit.service)" = activating ] || continue
    [ "$(systemctl show -P LoadState $unit.timer)" = loaded ] || die "$unit.timer is not known on this host"
    case "$(state $unit.service)" in activating | active | deactivating) die "$unit runs: try again when it has ended" ;; esac
    next=$(systemctl show -P NextElapseUSecRealtime $unit.timer)
    [ -n "$next" ] && [ "$next" != n/a ] || die "$unit.timer has no next start"
    next=$(date -d "$next" +%s) || die "the next start of $unit is not readable"
    [ $((next - $(date +%s))) -gt 600 ] || die "$unit starts within ten minutes: try again after it"
  done
}
# several starts in ten seconds meet systemd's start limit: the counters are cleared first
check_now() {  # the unit has no time limit of its own. KILL: every child ignores TERM from the trap on
  local rc=0
  systemctl reset-failed techi-healthcheck.service 2>/dev/null
  timeout -s KILL 240 systemctl start techi-healthcheck.service 2>/dev/null || rc=$?
  [ $rc -lt 124 ] && return  # 124 or 137: the limit
  say "the health check does not end"
  systemctl kill -s KILL techi-healthcheck.service; systemctl stop techi-healthcheck.service
}
start_timers() { systemctl reset-failed "${UNITS[@]}" "${TIMERS[@]}" 2>/dev/null
  systemctl start "${TIMERS[@]}" || { say "ATTENTION: start the timers by hand: ${TIMERS[*]}"; return 1; }; }
timers_run() {  # a killed run leaves them stopped: the next call of this tool starts them
  local t
  for t in "${TIMERS[@]}"; do systemctl is-active -q "$t" || { say "a timer stood still: starting the three"; start_timers; return; }; done
}
stop_timers() {
  local unit
  systemctl stop "${TIMERS[@]}" || return 1
  for unit in "${UNITS[@]}"; do
    for _ in $(seq 120); do case "$(state "$unit")" in activating | active | deactivating) sleep 1 ;; *) break ;; esac; done
    case "$(state "$unit")" in activating | active | deactivating) say "$unit does not end"; return 1 ;; esac
  done
}
prepare() {  # TREE new|old: complete copies on the same file system as the files in use (an earlier run's are overwritten)
  local f
  mkdir -p "$WORK/$2/deploy/techi_ops" && [ "$(stat -c %d "$WORK/$2/deploy/techi_ops")" = "$(stat -c %d $ROOT/deploy/techi_ops)" ] || return 1
  for f in $(paths); do install -m 0644 -o root -g root "$1/$f" "$WORK/$2/$f" && cmp -s "$1/$f" "$WORK/$2/$f" || return 1; done
}
exchange() { local f; for f in $(paths); do mv -f "$WORK/new/$f" "$ROOT/$f" || return 1; done; }
put_back() { local i f; for ((i = ${#FILES[@]} - 1; i >= 0; i--)); do f="deploy/techi_ops/${FILES[i]}.py"; mv -f "$WORK/old/$f" "$ROOT/$f"; done; }
matches() { (cd $ROOT && sha256sum --quiet -c "$1" >/dev/null 2>&1); }
levels() { py -c 'import json,sys
for c in sorted(json.load(open(sys.argv[1]))["checks"], key=lambda c: c["name"]):
    print(c["name"], c["status"], "unreadable" if "not readable" in c["detail"] else "-")' $REPORT; }
alert_dry_run() { $ROOT/deploy/bin/techi-alert drain --config /etc/techi/alert-telegram.json --outbox $OPS/alerts.jsonl \
  --ledger $OPS/alert-telegram-ledger.jsonl >/dev/null 2>&1; }  # sends and writes nothing
with_env() { (set -a; . $ENV; set +a; "$@" >/dev/null 2>&1); }  # the summary's figures are never shown
summary_dry_run() { with_env timeout -s KILL 60 $ROOT/deploy/bin/techi-daily-summary; }
api_role() { with_env timeout -s KILL 60 $ROOT/deploy/bin/techi-dbroles check-api; }
unsent() { py -c 'import json,sys
v=json.load(open(sys.argv[1])).get("_unsent"); print(len(v) if isinstance(v,list) else 0)' $OPS/health.json 2>/dev/null || echo 0; }
flush() {  # the older check does not know alerts that wait in the state file: let the newer one write them first
  [ "$(unsent)" = 0 ] || check_now
  [ "$(unsent)" = 0 ] && return
  if cp -p $OPS/health.json "$1/data/health.unsent.json" 2>/dev/null; then
    say "ATTENTION: $(unsent) alert(s) could not be written; they are kept in $1/data/health.unsent.json"
  else
    say "ATTENTION: these alerts could not be written:"
    py -c 'import json,sys
for e in json.load(open(sys.argv[1]))["_unsent"]: print("  ", e.get("ts"), e.get("check"), e.get("from"), "->", e.get("to"))' $OPS/health.json
  fi
}
fresh_levels() {  # an import error ends with exit 1, which systemd counts as a success: ask for a NEW report
  local before; before=$(stat -c '%i %z' $REPORT)
  check_now  # a critical check fails the unit; that is no reason by itself
  [ "$(stat -c '%i %z' $REPORT)" != "$before" ] || { say "the health check wrote no new report"; return 1; }
  NOW=$(levels)
}
worse() { py -c 'import sys
old, new = ({l.split()[0]: l.split()[1:] for l in text.splitlines()} for text in sys.argv[1:])
rank = {"ok": 0, "warn": 1, "crit": 2}
print(*sorted(n for n in old.keys() | new.keys() if n not in new or n not in old or rank[new[n][0]] > rank[old[n][0]]
              or (new[n][1] != "-" == old[n][1])))' "$1" "$2"; }
loads() { py -c 'import importlib,pathlib,sys
sys.path.insert(0, sys.argv[1])
for p in sorted(pathlib.Path(sys.argv[1], "deploy/techi_ops").glob("[a-z]*.py")): importlib.import_module("deploy.techi_ops." + p.stem)' \
  $ROOT >/dev/null 2>&1; }
healthy() {  # LEVELS-BEFORE ROLE: every module loads, a new report with no check worse than before, the dry runs
  local bad
  loads || { say "a module does not load"; return 1; }
  fresh_levels || return 1
  bad=$(worse "$1" "$NOW") || return 1
  if [ -n "$bad" ]; then sleep 10; fresh_levels || return 1; bad=$(worse "$1" "$NOW") || return 1; fi
  [ -z "$bad" ] || { say "worse than before: $bad"; return 1; }
  diff <(echo "$1") <(echo "$NOW") | sed -n 's/^> \([^ ]* [^ ]*\).*/alert-tools: level changed, now: \1/p' 2>/dev/null
  alert_dry_run || { say "the alert dry run ends with $?"; return 1; }
  summary_dry_run || { say "the summary dry run failed"; return 1; }
  [ "$2" != ok ] || api_role || { say "the api role check failed"; return 1; }
}
lock() { exec 9>/run/techi-alert-tools.lock && flock -n 9 || die "another run of this tool is active"; }

case "${1:-}" in
stage)
  set -e
  [ $# = 3 ] || die "stage COMMIT DIR"
  commit=$(git rev-parse --verify "$2^{commit}"); mkdir "$3"; mkdir "$3/tree"
  paths | xargs git archive "$commit" -- | tar -xf - -C "$3/tree"
  git show "$commit:tools/release/alert_tools_install.sh" > "$3/alert_tools_install.sh"
  (cd "$3/tree" && paths | xargs shasum -a 256) > "$3/manifest.sha256"; echo "$commit" > "$3/commit"
  say "staged $commit in $3; manifest sha256 $(shasum -a 256 "$3/manifest.sha256" | cut -d' ' -f1)"
  ;;
install)
  [ $# = 2 ] && [ "$(id -u)" = 0 ] || die "install DIR, as root on the host"
  umask 077; lock
  given=$(cd "$2" 2>/dev/null && pwd) && [ "$(awk '{print $2}' "$given/manifest.sha256")" = "$(paths)" ] || die "the manifest names other files"
  if matches "$given/manifest.sha256"; then say "ALREADY INSTALLED, nothing was changed"; timers_run; exit; fi
  quiet_host
  backup="/root/alert-tools-$(date -u +%Y%m%dT%H%M%SZ)-$$"
  mkdir "$backup" "$backup/data" "$backup/tree" || die "no backup directory"
  # the stage is copied first and used from there: nobody can change it after the check
  cp -RL "$given" "$backup/stage" && stage="$backup/stage" && cp "$stage/alert_tools_install.sh" "$backup/" || die "the stage is not complete"
  (cd "$stage/tree" && sha256sum --quiet -c "$stage/manifest.sha256" >/dev/null 2>&1) || die "a staged file does not match the manifest"
  say "commit $(cat "$stage/commit"), manifest sha256 $(sha256sum "$stage/manifest.sha256" | cut -d' ' -f1)"
  py -c 'import ast,sys
for f in sys.argv[1:]: ast.parse(open(f).read(), f)' "$stage"/tree/deploy/techi_ops/*.py 2>/dev/null || die "a staged file is no valid Python for this host"
  before=$(levels) && [ -n "$before" ] && echo "$before" > "$backup/levels" || die "the health report is not readable"
  { (cd $ROOT && paths | xargs sha256sum) > "$backup/before.sha256" && (cd $ROOT && paths | xargs tar -cf -) | tar -xf - -C "$backup/tree" \
    && (cd "$backup/tree" && sha256sum --quiet -c "$backup/before.sha256"); } || die "the old files could not be kept"
  loads || die "a module of the installed tools does not load"
  alert_dry_run || die "the alert dry run of the installed tools ends with $? (an open question for the operator? runbook section 5)"
  summary_dry_run || die "the summary dry run of the installed tools fails"
  if api_role; then role=ok; else role=unknown; fi; echo $role > "$backup/role"
  prepare "$stage/tree" new && prepare "$backup/tree" old || die "no space for the new files"
  say "way back at any time: bash $backup/alert_tools_install.sh rollback $backup"
  trap '' HUP PIPE INT TERM; trap 'start_timers || exit 1' EXIT
  stop_timers || die "the timers run again"
  cp -p $OPS/health.json $OPS/alerts.jsonl $OPS/alert-telegram-ledger.jsonl "$backup/data/" || die "the state could not be kept"  # evidence, never put back
  if exchange && matches "$stage/manifest.sha256" && healthy "$before" $role; then
    if [ "$(unsent)" = 0 ]; then say "INSTALLED $(cat "$stage/commit")"; exit 0; fi
    say "an alert could not be written"
  fi
  say "FAILED: the old files come back"
  flush "$backup"; put_back
  if matches "$backup/before.sha256"; then say "NOT INSTALLED: the old files are back and match their hashes"
  else say "NOT COMPLETE: run the rollback above"; fi
  exit 1
  ;;
rollback)
  [ $# = 2 ] && [ "$(id -u)" = 0 ] || die "rollback BACKUP, as root on the host"
  umask 077; lock
  backup=$(cd "$2" 2>/dev/null && pwd) && [ -f "$backup/before.sha256" ] || die "this is no backup of this tool"
  (cd "$backup/tree" && sha256sum --quiet -c "$backup/before.sha256" >/dev/null 2>&1) || die "the backup does not match its hashes"
  if matches "$backup/before.sha256"; then say "the files of this backup are in use already, nothing was changed"; timers_run; exit; fi
  quiet_host
  before=$(levels) || before=""
  prepare "$backup/tree" old || die "no space for the old files"
  trap '' HUP PIPE INT TERM; trap 'start_timers || exit 1' EXIT
  stop_timers || die "the timers run again"
  flush "$backup"; put_back
  matches "$backup/before.sha256" || { say "NOT COMPLETE: run the same rollback again"; exit 1; }
  # the older check knows no used-up maximum: its scheduler level may be worse than a moment ago
  healthy "$(echo "$before" | sed 's/^scheduler ok /scheduler warn /')" "$(cat "$backup/role")" || { say "ROLLED BACK: the old files are in use, but look at the line above"; exit 1; }
  say "ROLLED BACK"
  ;;
*) die "stage | install | rollback" ;;
esac
