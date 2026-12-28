# The global AI assistant

Operator directive of 2026-12-28 ([OD-58](DECISIONS.md#od-58)). Status: developed, not installed. The chat cannot answer yet: the connection to a
provider is closed in code until the operator chooses a route (section 2).

## 1. What it is

One "AI" button on every page. It opens the chat as a drawer and closes it again; the chat is closed after every load and never opens by itself
(operator, 2026-12-28). The assistant reads the platform through typed tools, prepares work and never decides.

| Part | Where |
|---|---|
| Tools, and the only way in (`tools.invoke`) | `maq_api/assistant/tools.py` |
| The same tools as an MCP server (JSON-RPC; no transport yet) | `assistant/mcp.py` |
| Tasks and approvals | `assistant/tasks.py` |
| Settings (`config_versions` kind `assistant_settings`) | `assistant/config.py` |
| Running answer, events, conversations | `assistant/service.py` |
| What a provider client must implement, and the two constants | `assistant/connection.py` |
| Routes `/api/v1/assistant/*` | `routes/assistant.py` |
| Tables (migration `0028_ai_assistant`) | conversations, messages, tasks |

Nothing was rebuilt: a tool calls a handler or service that already existed. Server switch: `MAQ_API_ASSISTANT` (`TECHI_ASSISTANT` on the host), off by
default. While it is off only `GET /assistant/state` answers and the dashboard shows no button. Installation and rollback:
[migration-0028.md](../../deploy/runbooks/migration-0028.md).

## 2. The connection to Claude: open decision

Two constants in `assistant/connection.py`, changed only by a reviewed commit with the operator's written decision:

- `CONNECTION_RELEASED = False`: no process, request or sign-in for the assistant exists.
- `API_BILLING_RELEASED = False`: no API key, no paid fallback, whatever the settings say.

What the provider's own pages said on 2026-12-28 (read that day; not legal advice):

- [Claude Code, legal and compliance](https://code.claude.com/docs/en/legal-and-compliance): a user may sign in to the unmodified program with their own
  subscription, also where a platform hosts it. Running it inside a product needs the Commercial Terms. Developers building products should use an API
  key. Nobody but the provider's client may collect, store or pass on the credentials. Plan limits assume ordinary individual use.
- [Consumer Terms](https://www.anthropic.com/legal/consumer-terms), section 3: no automated access except with an API key or where explicitly
  permitted, and no reliance on the service to buy or sell securities, or to give or receive advice about securities, commodities or derivatives.
  XAUUSD is a commodity.
- No page states how the non-interactive mode is billed on a subscription.

So the use of a personal subscription for this assistant is **not verified as allowed**.

| Route | What it needs | Cost |
|---|---|---|
| A. Subscription, official program in its own container | a written answer from Anthropic for this use, or Commercial Terms that cover it | the subscription |
| B. Claude Code or Desktop as the client of the TECHI tools | the same answer about commodities; a protected transport for `mcp.py` | the subscription |
| C. Official API | the operator's budget; a review of the usage policy for finance | per use |

Until then the assistant is complete except for its answers. The tests drive it with a fake client.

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
own thread and holds no database connection while it waits. A stopped answer stores nothing more, and the next one waits until its client has ended. After a restart a running answer is marked as failed, never resumed.

Conversations are kept for the chosen time (7, 30, 90 or 365 days) and can be deleted; tasks and audit entries stay.

## 7. Not built

- The provider client (section 2) and a transport for MCP.
- Adaptive intelligence and the daily research review: they extend Learning v2 and need answers first.
- Code changes from the chat: a proposal can be written down, nothing more.
