# Protected hold-out: export, seal, register, store (OD-P5 procedure, v03.5.1)

Status: written and validated end to end with a SYNTHETIC sealed fixture only
(`packages/maq-api/tests/test_factory_promotion_decisions.py::test_od_p5_*`). Nobody has run it on real
data. The protected window starts **2026-08-11T01:30:00Z** (`factory.holdout.HOLDOUT_START`), and every bar
from that instant onwards is protected. No step below may run on a development machine, and no step may show
a price.

## Who may run it

- Only **the operator**: the dashboard admin account (password + TOTP) who also holds `sudo` on the on-prem
  host that runs the MT5 terminal and the `techi-api` container. Nobody else runs it, and no AI agent or
  automatic job does.
- The export needs the DEMO account of the **passing trial's broker server**. Evidence of one server never
  counts for another (IC-2a). The server's recorded D-SF-9 time-zone rule is in the version's
  `evidence_timezone` row (`maq-api factory status --version <id> --server <server>`); for
  ICMarketsSC-Demo it is `gmt2_gmt3_us_dst`.
- Never open the file in an editor, spreadsheet, chart, chat or AI tool. Never copy it into Git, onto the Mac
  development machine or into a backup that research can read. The commands below hash it, count its lines and
  read its `#` header; only the one-time evaluation reads its bars.

## Step 1: export (MT5 terminal on the host, DEMO account)

Run the script `tools/mt5/TechiFactoryExport.mq5`. It is read only, places no order and refuses a non-DEMO
account. Its inputs are in **server time**:

| Input | Value |
| --- | --- |
| `InpSymbol` | `XAUUSD` (the version's instrument) |
| `InpTimeframe` | `PERIOD_M5`. The sealed file is always M5; M15/H1 are derived from it only if OD-P2 allows them |
| `InpFrom` | 2026-08-11T01:30Z on the server clock by the recorded rule: `gmt2_gmt3_us_dst` (August = GMT+3) gives `D'2026.08.11 04:30'` |
| `InpTo` | the cut-off on the server clock, a time when the market is closed (e.g. a Saturday 00:00). The script never exports the forming bar |
| `InpFile` | `techi_holdout_XAUUSD_M5_<server>_<cutoff yyyymmdd>.csv` |

The script writes the header (`# server=`, `# account_kind=demo`, `# first_bar=`, `# last_bar=`,
`# exported_gmt=`, `# terminal_build=`...) and the closed bars to `<terminal data folder>/MQL5/Files/`.

## Step 2: move into sealed storage on the host

```sh
NAME=techi_holdout_XAUUSD_M5_<server>_<yyyymmdd>
sudo install -d -m 0700 -o root -g root /var/lib/techi/holdout/$NAME
sudo install -m 0400 -o root -g root "<MQL5/Files>/$NAME.csv" /var/lib/techi/holdout/$NAME/sealed.csv
sudo sh -c "cd /var/lib/techi/holdout/$NAME && sha256sum sealed.csv > SHA256SUMS && chmod 0400 SHA256SUMS"
rm "<MQL5/Files>/$NAME.csv"          # no second copy stays in the terminal's folder
```

Storage rules:
- The directory is 0700 and every file 0400, owned by root.
- `/var/lib/techi/holdout/` is never mounted into a container and never part of the research backup.
- The only second copy goes on removable encrypted storage held by the operator. Which encryption tool to use
  is still open: `age` is not an approved host tool yet.

## Step 3: seal (the descriptor) without reading a bar

Copy the file into the api container's tmpfs `/tmp`. It is created 0400 and owned by the api user; it is not
on disk and it disappears with the container:

```sh
sudo sh -c "docker exec -i techi-api-1 sh -c 'umask 0277; mkdir -p /tmp/holdout && cat > /tmp/holdout/sealed.csv' \
  < /var/lib/techi/holdout/$NAME/sealed.csv"
sudo docker exec techi-api-1 maq-api factory holdout-seal --file /tmp/holdout/sealed.csv \
  --rule gmt2_gmt3_us_dst --exported-by <operator> --sealed-by <operator> --note "<cut-off, reason>" \
  --out /tmp/holdout/descriptor.json
sudo sh -c "docker exec techi-api-1 cat /tmp/holdout/descriptor.json > /var/lib/techi/holdout/$NAME/descriptor.json \
  && chmod 0444 /var/lib/techi/holdout/$NAME/descriptor.json"
```

What `holdout-seal` (`holdout_dataset.seal`) does:
- Streams the bytes once into sha256 and the size, and **counts** the data lines. It never parses a bar.
- Reads only the `#` header, and refuses when the export:
  - is not `techi-mt5-export/1`,
  - is not from a DEMO account,
  - is not M5,
  - names a server that is not on the DEMO allowlist (`MAQ_MT5_DEMO_SERVERS`),
  - lacks first bar, last bar or export time,
  - has a first bar (converted to UTC by `--rule`) before 2026-08-11T01:30Z,
  - has a last bar in the future.

It writes the descriptor (`techi-holdout-dataset/1`, mode 0444, never overwritten) and prints its dataset id.
The `data_sha256` it prints must equal the `SHA256SUMS` line of step 2.

## Step 4: register (verify without reading bars)

```sh
sudo docker exec techi-api-1 maq-api factory holdout-register --descriptor /tmp/holdout/descriptor.json \
  --file /tmp/holdout/sealed.csv                                     # dry run
sudo docker exec techi-api-1 maq-api factory holdout-register --descriptor /tmp/holdout/descriptor.json \
  --file /tmp/holdout/sealed.csv --execute --approve-sha256 <dataset id>
sudo docker exec techi-api-1 rm -rf /tmp/holdout
```

`holdout-register` reads the descriptor JSON only. It checks the closed format and the protected window, and
uses `os.stat` on the file for its size and its mode (read-only, nothing for others). It never opens the file:
the dry run reports `bars_read: 0`.
- `--execute` needs the exact dataset id.
- It writes one append-only `strategy_holdout_datasets` row and the audit event
  `factory.holdout_dataset_registered`.
- A synthetic descriptor is verified by the dry run but never registered by the host command.

## Step 5: the one evaluation (later, once per version)

Run it only after the operator decides to spend the version's one-time hold-out.
1. Copy the file in again as in step 3.
2. Run `maq-api factory holdout-evaluate --version <id> --dataset <dataset id> --file /tmp/holdout/sealed.csv`.
   This is a dry run: every guard and the recorded costs are checked, nothing is claimed and no bar is read.
3. If OD-P1 is decided "on", request and approve `evaluate_holdout` in the dashboard first.
4. Run
   `sudo docker exec -e MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<id> techi-api-1 maq-api factory holdout-evaluate ... --execute --confirm-version <id>`.
5. Remove `/tmp/holdout`.

The loader (`holdout_dataset.load`) is the only reader. It opens the file only after the version's claim is
committed and names this dataset, and it checks sha256 and size before parsing.

## Validation (synthetic only)

| Test | What it proves |
| --- | --- |
| `test_od_p5_seal_reads_the_header_only_and_refuses_what_is_not_the_protected_export` | sha256/size/rows/window come from the bytes and the header (bar parsing is forbidden by the test); off-allowlist, non-DEMO and pre-window exports are refused |
| `test_od_p5_the_procedure_end_to_end_with_a_synthetic_sealed_fixture` | seal, 0400 file, `holdout-register` dry run (stat only), registration, `holdout-status`, then exactly one read by the evaluation after the claim |
| `test_od_p5_the_seal_command_writes_a_read_only_descriptor_once` | the host command refuses a server that is not on the DEMO allowlist; writes 0444 and never overwrites |
