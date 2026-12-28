# The assistant's Claude Code container

OD-59; design and limits: [AI_ASSISTANT.md, section 2](../../docs/phase-3/AI_ASSISTANT.md). It is a Compose project of its own, `techi-assistant`: none of
these steps restarts the api, an engine or a terminal, except step 3 of the installation. Installing it needs the operator's approval.

## Install

Needs the release with migration 0028 running with `TECHI_ASSISTANT=1` ([migration-0028.md](migration-0028.md)).

1. Load the verified image. Put `compose.assistant.yaml` into the release folder and `TECHI_ASSISTANT_IMAGE=<sha256 image id>` into
   `/etc/techi/assistant.env`.
2. The api makes the link token at its first start with an address. Install both together: the same `techi-deploy apply` that migrates takes
   `--set TECHI_ASSISTANT_URL=http://techi-assistant:8790`.
3. If the api already runs without the address, setting it is one more restart of the api.
4. `docker compose -p techi-assistant --env-file /etc/techi/assistant.env -f <release folder>/compose.assistant.yaml up -d --wait`
5. In the dashboard, Settings, AI Assistant shows "Nobody is signed in to Claude on the server."

## Sign in (the operator, personally)

1. In the Claude account: switch usage credits off (Settings, Usage) and, if wanted, the use of chats for training (Settings, Privacy).
2. On the host: `docker exec -it techi-assistant claude auth login`. Open the address it shows, sign in with the subscription, paste the code.
3. In the dashboard: "Test connection". It must show the plan and the date the sign-in ends. Then switch the global chat on.

Never copy a sign-in from another computer, never set an API key or a token variable in this container.

## Renew, sign out

The settings page shows when the sign-in ends. Repeat the sign-in before that date; chats and settings stay. Sign out: `docker exec -it techi-assistant claude
auth logout`.

## When it does not answer

| The page says | Do |
|---|---|
| The container does not answer | `docker ps`, `docker logs techi-assistant`; step 4 again |
| Nobody is signed in, or the sign-in is no longer accepted | sign in again |
| The subscription is refused | check the plan in the Claude account |
| The limit is reached | wait for the time shown; nothing is billed and no other model is used |
| The account would use paid credits | switch usage credits off in the Claude account |

## Update

A new image is built from new reviewed sums, loaded, written into `assistant.env`, and step 4 repeated. The sign-in stays.

## Remove, or go back

`docker compose -p techi-assistant --env-file /etc/techi/assistant.env -f <release folder>/compose.assistant.yaml down`. The api goes on; the chat says "not connected".
To forget the sign-in as well: sign out first, then remove the volume `techi_assistant_claude`.

## Rollback from the AI Control Center to v03.40.0-rc1

No migration is involved, so nothing has to be downgraded. Two things the older release cannot read:

- **Settings:** it refuses the newer settings document and reads every permission as off. The operator saves the settings again if the assistant is to be used.
- **Tasks:** its task list fails on a task of a new kind (brief, recommendation, review, register and test, campaign action).

Set `TECHI_ASSISTANT=0` with the rollback. The engines, the research pages and the stored tasks are not affected; a campaign that an approval started goes on and is
managed on the research page.
