# Migration 0028: conversations and tasks of the AI assistant

Adds `assistant_conversations`, `assistant_messages` and `assistant_tasks`. No existing table or row changes. Running it in production needs its own
operator approval.

## Forward

1. Install the two reviewed files of the release: `compose.onprem.yaml` (the lines `MAQ_API_ASSISTANT` and `MAQ_API_ASSISTANT_URL`) and `deploy/techi_ops/deploy.py` (it knows
   `TECHI_ASSISTANT` and `TECHI_ASSISTANT_URL`). Both are harmless for the running release.
2. `techi-deploy apply --label <label> --api-image <digest> --migrate --set TECHI_ASSISTANT=1` (dry run first). It takes a verified backup, runs
   `maq-api db upgrade` as the schema owner and recreates only the api.
3. Install the dashboard bundle of the same commit.

`TECHI_ASSISTANT=0` hides the assistant again without a rollback: the button, its pages and its routes. The Claude
container is separate: [assistant-claude-code.md](assistant-claude-code.md).

## Back

The earlier image starts only on schema `0027_account_type_ea_magic`, so the schema goes back first.

1. Stop the api (`docker compose … stop api`): nothing may write while the schema goes back.
2. With the NEW image: `maq-api db downgrade --to 0027_account_type_ea_magic` (the `migrate` service). When tasks are recorded it asks for
   `MAQ_ALLOW_DROP_ASSISTANT_TASKS=<count>`. Lost are the conversations and the tasks; their decisions stay in the audit chain, and a campaign or a
   strategy that was approved stays where it was recorded.
3. Deploy the earlier image with `--set TECHI_ASSISTANT=0`, and the earlier dashboard.

If the downgrade was refused, nothing changed: recreate the api with `docker compose … up -d --no-deps --wait api`.
