#!/usr/bin/env bash
# LAB only: rehearse deploy/runbooks/agent-access.md (accounts, sudo rules, SSH file, way back) in a throw-away Ubuntu
# container with a real systemd, sshd and sudo. techi-deploy, docker and the database are stand-ins: this proves the ACCESS
# rules, not a deployment. Needs Docker and the Ubuntu package mirror. Never run it on a host.
set -euo pipefail
cd "$(dirname "$0")/../.."
IMAGE="${1:-ubuntu:24.04}"
NAME="techi-access-lab-$$"
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
# the packages are a cached image layer: only the first run downloads them
LAB="techi-access-lab:$(printf %s "$IMAGE" | tr -c 'a-z0-9.' '-')"
docker build -q --platform "linux/$(docker info --format '{{.Architecture}}' | sed 's/aarch64/arm64/;s/x86_64/amd64/')" -t "$LAB" - >/dev/null <<DOCKER
FROM $IMAGE
RUN apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y sudo openssh-server openssh-client python3 procps util-linux bsdutils systemd systemd-sysv dbus dbus-user-session libpam-systemd >/dev/null
DOCKER
# --privileged only so that systemd can run inside; the container mounts nothing of this computer
docker run -d --name "$NAME" --privileged --cgroupns=private --tmpfs /run --tmpfs /run/lock "$LAB" /sbin/init >/dev/null
for _ in $(seq 40); do docker exec "$NAME" systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded' && break; sleep 0.5; done
docker exec "$NAME" mkdir -p /opt/techi/deploy/bin /opt/techi/deploy/techi_ops
for f in bin/techi-readonly bin/techi-release bin/techi-release-approve techi_ops/__init__.py techi_ops/common.py \
         techi_ops/readonly.py techi_ops/dbroles.py techi_ops/release_gate.py; do
  [ ! -f "deploy/$f" ] || docker cp -q "deploy/$f" "$NAME:/opt/techi/deploy/$f"
done
docker exec -i "$NAME" bash -s <<'LAB'
set -uo pipefail
fails=0
ok() { echo "  ok    $1"; }
bad() { echo "  FAIL  $1"; fails=$((fails + 1)); }
yes() { local what="$1"; shift; if "$@" >/tmp/out 2>&1; then ok "$what"; else bad "$what: $(tail -2 /tmp/out)"; fi; }
no() { local what="$1"; shift; if "$@" >/tmp/out 2>&1; then bad "$what was possible"; else ok "$what refused"; fi; }
# sudo itself must refuse: a tool that fails for another reason proves nothing
deny() { local what="$1"; shift; if "$@" >/tmp/out 2>&1; then bad "$what was possible"
  elif grep -qiE 'password is required|not allowed|authentication (is )?required|afraid I can|a password' /tmp/out; then ok "$what refused by sudo"; else bad "$what: not refused by sudo: $(tail -2 /tmp/out)"; fi; }
has() { local what="$1" text="$2"; shift 2; "$@" >/tmp/out 2>&1; if grep -q -- "$text" /tmp/out; then ok "$what"; else bad "$what: $(tail -2 /tmp/out)"; fi; }

chown -R root:root /opt/techi; chmod 0755 /opt/techi/deploy/bin/*
# stand-ins: they only say what they were asked to do
cat > /opt/techi/deploy/bin/techi-deploy <<'S'
#!/bin/sh
echo "techi-deploy $*" | tee -a /root/deploy.calls
case "$*" in *--execute*) ulimit -f > /root/limit; echo migrate >> /root/steps; sleep "$(cat /root/seconds)"; echo recreate >> /root/steps;; esac
S
echo 0 > /root/seconds
printf '#!/bin/sh\necho "docker $*" | tee -a /root/deploy.calls\n' > /usr/bin/docker
chmod 0755 /opt/techi/deploy/bin/techi-deploy /usr/bin/docker

echo "== before: the operator's access as it is today"
useradd -m -s /bin/bash opuser; usermod -p '*' opuser
printf 'opuser ALL=(ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/90-techi-claude; chmod 0440 /etc/sudoers.d/90-techi-claude
mkdir -p /root/keys; for k in opuser techi-audit techi-release; do ssh-keygen -q -t ed25519 -N '' -f /root/keys/$k; done
install -d -o opuser -g opuser -m 0700 /home/opuser/.ssh
install -o opuser -g opuser -m 0600 /root/keys/opuser.pub /home/opuser/.ssh/authorized_keys
printf 'AllowUsers opuser\nPasswordAuthentication no\n' > /etc/ssh/sshd_config.d/10-operator.conf
snap() { sha256sum /etc/sudoers /etc/sudoers.d/90-techi-claude /etc/ssh/sshd_config /etc/ssh/sshd_config.d/10-operator.conf \
  /home/opuser/.ssh/authorized_keys; id opuser; }
snap > /root/before
systemctl restart ssh; reload() { systemctl reload ssh; sleep 1; }
as() { local who="$1"; shift; ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  -o IdentitiesOnly=yes -i /root/keys/"$who" "$who"@127.0.0.1 "$@"; }
yes "operator logs in" as opuser true
yes "operator has root" as opuser sudo -n true
forward() { local u="$1" rc=0; ssh -n -N -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o IdentitiesOnly=yes \
  -i /root/keys/"$u" -L 9999:127.0.0.1:22 "$u"@127.0.0.1 >/tmp/fwd 2>&1 & local pid=$!; sleep 1
  timeout 3 bash -c 'exec 3<>/dev/tcp/127.0.0.1/9999; read -t 2 -u 3 line; [ -n "$line" ]' || rc=1; kill $pid 2>/dev/null; wait $pid 2>/dev/null; return $rc; }
yes "control: the forwarding test works for the operator" forward opuser

echo "== install (agent-access.md section 2)"
for u in techi-audit techi-release; do useradd --create-home --shell /bin/bash $u; usermod -p '*' $u; done
install -d -m 0755 /etc/ssh/authorized_keys.d /etc/techi
for u in techi-audit techi-release; do
  printf 'restrict,pty %s\n' "$(cat /root/keys/$u.pub)" > /etc/ssh/authorized_keys.d/$u; chmod 0644 /etc/ssh/authorized_keys.d/$u
done
printf '{"requester": "techi-release", "approvers": ["opuser"]}\n' > /etc/techi/release-gate.json; chmod 0644 /etc/techi/release-gate.json
cat > /etc/sudoers.d/80-techi-agents <<'S'
techi-audit ALL=(root) NOPASSWD: /opt/techi/deploy/bin/techi-readonly
techi-release ALL=(root) NOPASSWD: /opt/techi/deploy/bin/techi-release
Defaults:techi-audit,techi-release !setenv
S
for u in techi-audit techi-release; do d=/etc/systemd/system/user-$(id -u $u).slice.d; install -d -m 0755 "$d"
  printf '[Slice]\nCPUQuota=50%%\nMemoryMax=1G\nMemorySwapMax=0\nTasksMax=128\n' > "$d/80-techi.conf"; done; systemctl daemon-reload
chmod 0440 /etc/sudoers.d/80-techi-agents; yes "visudo accepts the rules" visudo -c
cat > /etc/ssh/sshd_config.d/80-techi-agents.conf <<'S'
AllowUsers techi-audit techi-release
Match User techi-audit,techi-release
    AuthorizedKeysFile /etc/ssh/authorized_keys.d/%u
    AuthenticationMethods publickey
    DisableForwarding yes
S
yes "sshd accepts the file" /usr/sbin/sshd -t
for u in opuser techi-audit techi-release; do has "$u is listed" "allowusers $u" /usr/sbin/sshd -T; done
reload

echo "== the timed way back of the SSH file"
cp /etc/ssh/sshd_config.d/80-techi-agents.conf /root/80.conf
systemd-run --quiet --unit=techi-ssh-rollback --on-active=3s --timer-property=AccuracySec=100ms /bin/sh -c 'rm -f /etc/ssh/sshd_config.d/80-techi-agents.conf; systemctl reload ssh'
yes "techi-audit logs in before it" as techi-audit true
sleep 5; no "techi-audit: login after it" as techi-audit true
yes "operator still logs in after it" as opuser true
cp /root/80.conf /etc/ssh/sshd_config.d/80-techi-agents.conf; reload

echo "== access of each account"
yes "operator still logs in" as opuser true
yes "operator still has root" as opuser sudo -n true
for u in techi-audit techi-release; do
  yes "$u logs in" as $u true
  tool=/opt/techi/deploy/bin/techi-$([ $u = techi-audit ] && echo readonly || echo release)
  rights="$(as $u sudo -n -l 2>&1 | grep NOPASSWD | sed 's/^ *//')"
  [ "$rights" = "(root) NOPASSWD: $tool" ] && ok "$u: sudo lists exactly one command" || bad "$u: rights: $rights"
  deny "$u: root shell" as $u sudo -n bash -c true
  deny "$u: docker as root" as $u sudo -n /usr/bin/docker ps
  deny "$u: techi-deploy as root" as $u sudo -n /opt/techi/deploy/bin/techi-deploy apply
  deny "$u: approve" as $u sudo -n /opt/techi/deploy/bin/techi-release-approve 0000000000000000
  deny "$u: another account" as $u sudo -n -u opuser true
  deny "$u: environment into root" as $u sudo -n PYTHONPATH=/tmp $tool --help
  has "$u: its own tool starts" "usage: techi-" as $u sudo -n $tool --help
  no "$u: change its own key file" as $u "echo x >> /etc/ssh/authorized_keys.d/$u"
  has "$u: limits of the account" "TasksMax=128" systemctl show "user-$(id -u $u).slice" -p TasksMax
  no "$u: key in its home" sh -c "su $u -c 'mkdir -p ~/.ssh && ssh-keygen -q -t ed25519 -N \"\" -f ~/.ssh/own && cp ~/.ssh/own.pub ~/.ssh/authorized_keys' && echo made > /tmp/own.$u && ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o IdentitiesOnly=yes -i /home/$u/.ssh/own $u@127.0.0.1 true"
  yes "control: $u could write a key in its home" test -f /tmp/own.$u
  no "$u: port forwarding" forward $u
done
deny "techi-audit: release command" as techi-audit sudo -n /opt/techi/deploy/bin/techi-release status
deny "techi-release: audit command" as techi-release sudo -n /opt/techi/deploy/bin/techi-readonly health

echo "== a deployment: request, approval, one run"
G=/opt/techi/deploy/bin/techi-release; IMG=sha256:$(printf 'a%.0s' $(seq 64)); C=$(printf 'c%.0s' $(seq 40))
as techi-release 'echo image > api.tar.gz; ln -s /etc/shadow shadow.tar.gz'
R="as techi-release sudo -n $G"
no "request with a link to a root file" $R request api --label lab1 --commit $C --api-image $IMG --archive shadow.tar.gz
no "request with a file of root" $R request api --label lab1 --commit $C --api-image $IMG --archive /etc/shadow
no "request with a setting" $R request api --label lab1 --commit $C --api-image $IMG --set MAQ_API_PASSKEYS=0
$R request api --label lab1 --commit $C --api-image $IMG --archive api.tar.gz >/tmp/out 2>&1; ID=$(awk '/^request/{print $2}' /tmp/out)
[ ${#ID} = 16 ] && ok "request made" || bad "request: $(cat /tmp/out)"
yes "control: the store exists" test -f "/var/lib/techi-release/$ID/request.json"
for u in techi-audit techi-release; do no "$u: read the store" as $u ls /var/lib/techi-release; done
no "run before the approval" $R run "$ID"
if grep -q -- --execute /root/deploy.calls; then bad "something ran before the approval"; else ok "nothing ran before the approval"; fi
no "approval without a terminal" as opuser sudo -n /opt/techi/deploy/bin/techi-release-approve "$ID"
approve() { (sleep 1.5; echo "$1"; sleep 1) | script -qec "ssh -tt -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o IdentitiesOnly=yes -i /root/keys/opuser opuser@127.0.0.1 sudo -n /opt/techi/deploy/bin/techi-release-approve $1" /dev/null >/tmp/out 2>&1
  grep -q "approved: $1" /tmp/out; }
approve "$ID" && ok "the operator approves at a terminal" || bad "approval: $(tail -3 /tmp/out)"
yes "the approved request runs" $R run "$ID"
[ "$(grep -c -- --execute /root/deploy.calls)" = 1 ] && grep -q "^docker load" /root/deploy.calls && ok "one load, one deployment" || bad "calls: $(cat /root/deploy.calls)"
has "second run refused" "is done, not approved" $R run "$ID"

echo "== the requester attacks its own session (security review 2026-12-22)"
fresh() { rm -f /root/steps /root/limit; $R request api --label "$1" --commit $C --api-image $IMG --archive api.tar.gz >/tmp/out 2>&1; ID=$(awk '/^request/{print $2}' /tmp/out); }
CG='/sys/fs/cgroup$(systemctl --user show -p ControlGroup --value atk)'
echo 4 > /root/seconds; fresh lab2; approve "$ID" || bad "approval: $(tail -3 /tmp/out)"
as techi-release "systemd-run --user --unit=atk --collect -q sudo -n $G run $ID; sleep 2; echo 1 > $CG/cgroup.kill" >/tmp/out 2>&1
[ "$(cat /root/steps 2>/dev/null)" = migrate ] && ok "control: it was in the middle" || bad "steps: $(cat /root/steps /tmp/out 2>&1 | tail -3)"
sleep 4; [ "$(tr '\n' ' ' < /root/steps)" = "migrate recreate " ] && ok "kill of the session: the deployment finished" || bad "steps: $(cat /root/steps)"
has "and has its result" "$ID  done" $R status
echo 0 > /root/seconds; fresh lab3; approve "$ID" || bad "approval: $(tail -3 /tmp/out)"
yes "run with small limits" as techi-release "ulimit -f 1; ulimit -n 60; sudo -n $G run $ID"
has "the limits do not reach the deployment" unlimited cat /root/limit
as techi-release "head -c 1500000000 /dev/zero > big.tar; systemd-run --user --unit=atk --collect -q --working-directory=/home/techi-release sudo -n $G request api --label lab4 --commit $C --api-image $IMG --archive big.tar; sleep 1; echo 1 > $CG/cgroup.freeze; cat $CG/cgroup.freeze" >/tmp/out 2>&1
[ "$(tail -1 /tmp/out)" = 1 ] && ok "control: the session is frozen" || bad "freeze: $(tail -2 /tmp/out)"
grep -qs lab4 /var/lib/techi-release/*/request.json && bad "control: the request was already finished, the freeze proves nothing" || ok "control: the request was still at work"
for n in $(seq 60); do grep -qs lab4 /var/lib/techi-release/*/request.json && break; sleep 1; done
echo "        (finished $n s after the freeze)"
yes "a frozen session: the request is finished" grep -qs lab4 /var/lib/techi-release/*/request.json
sleep 1; yes "and the lock is free" $R status

echo "== way back (agent-access.md section 5)"
rm /etc/sudoers.d/80-techi-agents /etc/ssh/sshd_config.d/80-techi-agents.conf; rm -r /etc/systemd/system/user-*.slice.d; systemctl daemon-reload; /usr/sbin/sshd -t && reload
for u in techi-audit techi-release; do loginctl terminate-user $u; pkill -KILL -u $u; done; sleep 1
for u in techi-audit techi-release; do no "$u: login after the way back" as $u true; userdel $u; done
yes "operator logs in" as opuser true
yes "operator has root" as opuser sudo -n true
snap > /root/after; cmp -s /root/before /root/after && ok "the operator's files and groups never changed" || bad "operator files changed"
echo "== $fails failure(s) on $(. /etc/os-release; echo "$PRETTY_NAME"), $(ssh -V 2>&1 | cut -d, -f1)"
[ "$fails" = 0 ]
LAB
