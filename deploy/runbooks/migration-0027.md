# Migration 0027: account types and live magic numbers

Adds `broker_accounts.account_type` and replaces the unique index on EA magic numbers by a trigger. No existing row changes. Running it in
production needs its own operator approval.

## Forward

Both directions wait at most 5 seconds for a lock (`canceling statement due to lock timeout`): a long read of `broker_accounts` or
`ea_assignments` then stops the migration and not the readers. Nothing has changed in that case; run the step again in the weekend closure.

1. Take a verified backup.
2. Start the release; its migrate step runs `maq-api db upgrade` as the schema owner. The earlier API image refuses the new schema.
3. In Settings, MT5 accounts: declare \*\*\*\*\*361 as Standard and \*\*\*\*\*870 as Raw Spread. Nothing is guessed, and until this is done every
   `feed_hour` record names no source and counts for nothing.
4. Set `TECHI_TERMINAL_MARKET_DATA=ea-scalping` with `techi-deploy apply --set`. The terminal must be in the terminal gateway file: otherwise the
   API does not start, Intraday included; take the setting out again.

## Back

Do the steps in this order. The earlier image starts only on schema `0026_scalping_paper`.

1. If protocol 2 runs: emergency stop in the dashboard, then wait until no scalping position is open. The downgrade refuses otherwise, and nothing
   overrides that: the earlier release would price such a position with `primary`. Without a current quote of \*\*\*\*\*870 a position cannot
   close; bring the terminal back first.
2. Stop the api (`docker compose … stop api`): nothing may write while the schema goes back.
3. Run `maq-api db downgrade --to 0026_scalping_paper` with the new image. It asks for two confirmations when they apply:

| Message | Confirmation | What is lost |
|---|---|---|
| account types are declared | `MAQ_ALLOW_DROP_ACCOUNT_TYPES=<count>` | the declarations; note them first |
| magic numbers were assigned more than once | `MAQ_ALLOW_SHARED_EA_MAGICS=<count>` | nothing; the index comes back without its uniqueness |

4. Remove `TECHI_TERMINAL_MARKET_DATA` and deploy the earlier image. If the downgrade was refused, recreate the api with
   `docker compose … up -d --no-deps --wait api`, never with `start`: that also runs the migrate job again.

The host script of the release (`host_steps_e2.sh`, kept outside Git with the release) does these steps in this order.

`feed_hour` records stay in `fusion2_events`; the earlier release ignores them.
