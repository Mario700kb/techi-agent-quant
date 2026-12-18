# Host reboot and Docker upgrades

What starts by itself (host `techi-bot`, since 2026-12-18):

| Part | Started by |
|---|---|
| Disks | `/etc/fstab`; `docker.service` requires the database volume (`docker-techi-mounts.conf`), so PostgreSQL never sees an empty directory. Without that mount Docker stays down on purpose |
| postgres, api, research worker, proxy | Docker (`unless-stopped`) |
| Both MT5 terminals | Docker after a power cut; `techi-mt5-autostart.service` after a normal reboot or a Docker upgrade |

The terminals keep `restart: on-failure:5` (ADR-0016): a terminal that was logged into a non-DEMO account must stay down. The
autostart service refuses a terminal with the `NON-DEMO-REFUSED` sentinel or without its volume, and then ends as `failed`.

## Install or update (no container is touched)

```
sudo install -o root -g root -m 0755 deploy/host/techi-mt5-autostart /opt/techi/deploy/host/
sudo install -o root -g root -m 0644 deploy/host/techi-mt5-autostart.service /etc/systemd/system/
sudo install -D -o root -g root -m 0644 deploy/host/docker-techi-mounts.conf /etc/systemd/system/docker.service.d/10-techi-mounts.conf
sudo systemctl daemon-reload && sudo systemctl enable --now techi-mt5-autostart.service
```

## Keep a terminal down on purpose

Docker's own `stop` is not remembered for the terminals. For maintenance write the container name (or `all`) into
`/etc/techi/mt5-autostart.hold` BEFORE a reboot or a Docker upgrade, and delete the file afterwards:

```
echo all | sudo tee /etc/techi/mt5-autostart.hold
```

## Check after a reboot

`systemctl is-system-running` (running), `systemctl status techi-mt5-autostart`, six healthy containers in `docker ps`, both
DEMO accounts in the dashboard. A terminal installs a self-update it has downloaded at its next start (`MT5-LU`).
