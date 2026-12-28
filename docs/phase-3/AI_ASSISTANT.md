# The global AI assistant

Operator directive of 2026-12-28 ([OD-58](DECISIONS.md#od-58)); connection to Claude: [OD-59](DECISIONS.md#od-59). Status: installed on
2026-12-28 with v03.40.0-rc1 ([record](../evidence/deploy/V03400_RC1_DEPLOYMENT.json)). Signed in by the operator the same day. Next: [AI_CONTROL_CENTER.md](AI_CONTROL_CENTER.md) (audit and plan, not built).

## 1. What it is

One "AI" button on every page. It opens the chat as a drawer and closes it again; the chat is closed after every load and never opens by itself
(operator, 2026-12-28). The assistant reads the platform through typed tools, prepares work and never decides.

| Part | Where |
|---|---|
| Tools, and the only way in (`tools.invoke`) | `maq_api/assistant/tools.py` |
| The same tools as an MCP server (JSON-RPC), used by the runner | `assistant/mcp.py` |
| Tasks and approvals | `assistant/tasks.py` |
| Settings (`config_versions` kind `assistant_settings`) | `assistant/config.py` |
| Running answer, events, conversations | `assistant/service.py` |
| What a provider client must implement, and the two constants | `assistant/connection.py` |
| The client of the Claude Code container | `assistant/claude_code.py` |
| Routes `/api/v1/assistant/*` | `routes/assistant.py` |
| Tables (migration `0028_ai_assistant`) | conversations, messages, tasks |

Nothing was rebuilt: a tool calls a handler or service that already existed. Server switch: `MAQ_API_ASSISTANT` (`TECHI_ASSISTANT` on the host), off by
default. While it is off only `GET /assistant/state` answers and the dashboard shows no button. Installation and rollback:
[migration-0028.md](../../deploy/runbooks/migration-0028.md).

## 2. The connection to Claude (OD-59)

The operator decided on 2026-12-28: the official Claude Code program runs on the server, signed in with the operator's own subscription. No API key,
no paid API use, no dependence on another computer. Two constants in `assistant/connection.py`, changed only by a reviewed commit with a written
decision: `CONNECTION_RELEASED = True` and `API_BILLING_RELEASED = False`.

### How it runs

| Part | What |
|---|---|
| `docker/assistant/Dockerfile` | the program as published, one version, checked by SHA-256; never updates itself |
| `docker/assistant/runner.py` | starts the program for one answer, passes its events on, ends it; standard library only |
| `compose.assistant.yaml` | a Compose project of its own: user 10004, read-only, 1 CPU, 1 GiB, first to end when memory is short |
| `assistant/claude_code.py` | the api's side; `MAQ_API_ASSISTANT_URL` (`TECHI_ASSISTANT_URL` on the host), unset = no client |

- The api opens every connection. The container has no database, broker, terminal or gateway network, no Docker socket and no secret of the platform; it
  reads one shared token from one folder, read only.
- The program gets no built-in tool (no shell, file or web), no settings, plugins or MCP servers of its own: only the TECHI tools of the chat, by MCP on the
  container's loopback. Each call goes back over the open answer and runs in the api through `tools.invoke`, where the permissions are checked.
- The chats are stored by the api. The program continues its own session; if its session is gone, it gets the end of the chat as text.
- The api checks the sign-in every minute without a prompt, or every five minutes while it is connected. After a restart of either side the state
  is right again without a click.

### Signing in

On the host, by the operator only: `docker exec -it techi-assistant claude auth login`, then "Test connection" in the settings. Sign out: `claude auth
logout`. The program keeps the sign-in in its own volume; nothing of TECHI reads, copies, shows or backs it up. A sign-in ends on a date (about a month);
the settings page shows it. Runbook: [assistant-claude-code.md](../../deploy/runbooks/assistant-claude-code.md).

### What the provider's pages said on 2026-12-28 (read that day; not legal advice)

- [Claude Code, legal and compliance](https://code.claude.com/docs/en/legal-and-compliance): a user may sign in to the unmodified program with their own
  subscription, also where a platform hosts it. Nobody else may collect, store or pass on the credentials. Limits assume ordinary individual use.
- [Headless mode](https://code.claude.com/docs/en/headless): the non-interactive mode is a documented way to use the program.
- [Consumer Terms](https://www.anthropic.com/legal/consumer-terms), section 3: no reliance on the service to buy or sell securities, or to give or
  receive advice about securities, commodities or derivatives. XAUUSD is a commodity.

Reading: one operator using the program on an own server with an own subscription is covered. It would not be for other users: a second person needs the
official API and a new decision. The section 3 clause stays a **residual risk the operator carries**: the instructions refuse trading advice, no
answer can place an order, and an AI answer is never a reason for a trade. Research on XAUUSD strategies touches that clause most closely.

### Cost

The subscription only. The program starts for an answer only when it reports a personal plan and no API key. "Usage credits" are a paid addition in the
Claude account: an answer that would use them is stopped, but only after the provider says so. The operator keeps them switched off in the account.
Fable is not offered, because it can use credits without asking; the model is always
named (Opus unless another is chosen), never left to the account. No other model or paid use ever follows a limit.

## 3. Two kinds of chat

The hold-out rule decides this, not taste.

- **General:** reads the running engines, PAPER results, campaigns and verdicts. It can prepare a proposal, a cancellation or a PAPER candidate. It
  cannot write anything into research.
- **Research:** development evidence only. It can store a draft and propose a registration or a backtest. Its inputs and answers pass
  `research.firewall` as generator-facing: no date outside development, no gate, verdict or DSR.

The kind is chosen at "New chat" and never changes. Every answer in both kinds passes the licence rule for COMEX data, and is an allow-list
projection: no price level, login or address. A price inside a recorded text is replaced by `[price]`.

The operator's own message is checked before it is sent: COMEX data are refused in both kinds, a date outside development in a research chat.

## 4. Levels and permissions

| Level | What | Setting |
|---|---|---|
| Read | status, results, rules, lessons | Monitoring: off / allowed |
| Research | draft, feasibility | Drafts: off / allowed |
| Research | registration, backtest, cancellation | off / approval required |
| Operator | PAPER candidate: prepared only | off / approval required |
| Forbidden | orders, engines, risk, limits, permissions, shell, SQL, files, installation | no tool exists; not a setting |

The server reads the permission at every tool call and again at the approval. Values above these are refused by the validator of the document, so
saving, applying and rolling back all obey it. A stored document that today's rules refuse switches every permission off. Closing a permission never
needs a working connection.

## 5. Approval

A sentence in a chat is never an approval. A task holds the exact parameters and their SHA-256. The operator approves in the Tasks panel with a new
password and code (the five-minute window does not count). The server refuses another hash, an expired task (24 hours), a second decision, a
switched-off permission and a second research job above the limit. The work then runs through `research.campaigns` or the strategy registry with all
of their own checks; a refusal there rolls everything back and leaves the task open. Each step is an entry of the audit chain. The server writes a
research task's title and summary from the registered names; what the assistant wrote is shown as its own text.

A backtest is a counted trial of an existing campaign: development and robustness inputs, costs, gates and N are those of every other campaign.
The strategy may define indicators, entries and exits; risk, costs, execution, filters and conventions are copied from a registered template.

A PAPER candidate must have passed the gates. Its approval stays on the strategy's page (`factory/promotion.py`).

## 6. Limits

One answer at a time; 300 seconds; 25 tool calls; 30 messages an hour; 8000 characters a message; 48 kB a tool answer; 5 drafts a chat; 20
waiting tasks. When the subscription's limit is reached the answer ends as `limited`; no other model and no paid use follow. An answer runs in its
own thread and holds no database connection while it waits. A stopped answer stores nothing more; the program is ended at once, and the next answer waits
for that in its own thread. After a restart a running answer is marked as failed, never resumed.

Conversations are kept for the chosen time (7, 30, 90 or 365 days) and can be deleted; tasks and audit entries stay.

## 7. Not built

- The tools for a Claude program on another computer (method "MCP client"): it needs a protected transport and its own decision.
- Adaptive intelligence and the daily research review: they extend Learning v2 and need answers first.
- Code changes from the chat: a proposal can be written down, nothing more.
