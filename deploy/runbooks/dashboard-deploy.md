# Dashboard deployment without recreating the API (P1, 2026-12-21)

The API process runs the trading engines, so a UI change must not recreate it. With `compose.onprem.dashboard.yaml` the
API serves the files in `/srv/techi/dashboard` (read-only mount) instead of the ones in its image. `techi-deploy
dashboard` installs a release there and runs no docker or systemctl command.

Change class A applies only when nothing but presentation changed (`tools/release/delivery.py plan`). A dashboard that
needs a new or changed API answer is shipped after the API release that provides it. The operator approves every
deployment.

## Build

From a clean commit:

```sh
python3 tools/release/release.py build --image dashboard --npm-audit --out DIR
```

It writes `techi-dashboard-<commit12>.tar`, `.manifest.json` and `.sha256`. The same files give the same bytes.

## Deploy

Copy the three files to the host, then:

```sh
sha256sum -c techi-dashboard-<commit12>.sha256
sudo /opt/techi/deploy/bin/techi-deploy dashboard --bundle techi-dashboard-<commit12>.tar --sha256 <sha256>            # dry run
sudo /opt/techi/deploy/bin/techi-deploy dashboard --bundle techi-dashboard-<commit12>.tar --sha256 <sha256> --execute
```

Every file is checked against the manifest, the release is staged next to the current one, and `dist` is switched by one
rename. The previous release's `assets/` are kept in the new one, so open tabs keep working. The record is in the ops
state directory (`dashboard/current.json`, `dashboard/records/`).

## Roll back

```sh
sudo /opt/techi/deploy/bin/techi-deploy dashboard --rollback            # dry run
sudo /opt/techi/deploy/bin/techi-deploy dashboard --rollback --execute
```

A tab that was opened on the newer release must be reloaded once: its files are not in the previous release.

If a run is cut between the switch and its record, the next `techi-deploy dashboard` reads the stored intent and goes on;
no file needs editing by hand.

## API releases and API rollbacks

The mounted dashboard is served whatever the API image contains. So:

- an API release with a changed dashboard: deploy the bundle of the same commit right after it;
- an API rollback: roll the dashboard back too, or an older API may miss what the page asks for. An API image built before
  2026-12-21 reads `dist` once at start, so with such an image restart the API after a dashboard switch.

## First installation (once, class C)

The mount hides the dashboard inside the image, so the order matters:

1. Install the new `deploy/techi_ops/deploy.py` and `compose.onprem.dashboard.yaml` on the host
   (`host-tooling-install.md`). Keep the previous files.
2. Seed the directory: deploy the bundle built from the SAME commit as the API image that will run (section Deploy).
3. In the approved API release, add the overlay: `techi-deploy apply --label <label> --api-image sha256:<id>
   --add-overlay compose.onprem.dashboard.yaml --execute`. It refuses when the directory holds no verified release. This
   recreates the API once.
4. Check that the page loads, that `index.html` answers `Cache-Control: no-cache` and `/assets/*` answers `immutable`.

`/srv/techi/dashboard` must exist before the API container starts (`create_host_path: false`). After a host restore,
create it and seed it again (steps 1 and 2) before starting the API, or remove the overlay from the stack file.

To leave this mode, remove the overlay from the stack file and recreate the API: it serves its image's dashboard again.
