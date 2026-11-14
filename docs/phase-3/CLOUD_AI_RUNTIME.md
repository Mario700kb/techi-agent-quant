# AI Runtime in the Cloud (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14); not implemented.** No inference call was made. Decision:
  [D-33](DECISIONS.md#d-33).
- Sources (fetched 2026-11-14): OpenAI Codex docs (`developers.openai.com/codex/auth`, which
  redirects to `learn.chatgpt.com/docs/auth`, plus the `ci-cd-auth` and `non-interactive-mode`
  pages); Claude Code docs (`code.claude.com/docs/en/authentication`, `/headless`,
  `/legal-and-compliance`, `/cli-reference`); Anthropic API model and pricing reference
  (cached 2026-11-03). The OpenAI pages arrived through a cross-host redirect and partly as an
  extracted summary, so **the OpenAI quotations below are paraphrases to re-check** before
  ADR-0015 is accepted.

---

## 1. What earlier testing established, and what it did not

Established (operator, Windows): Codex CLI signed in with a ChatGPT subscription and Claude
Code signed in with a Claude Max subscription both completed a standalone inference.

**Not** established: that those subscription sign-ins (a) are permitted by the vendors for an
unattended server that serves a web application, (b) survive token refresh on a headless
Linux container, (c) can be isolated per account, or (d) are billed against the subscription
rather than metered when run that way. No end-to-end run through the application has been
recorded (PROGRESS checkpoint 0053).

## 2. What the vendors document

| Topic | OpenAI Codex CLI | Anthropic Claude Code CLI |
|---|---|---|
| Auth modes | ChatGPT sign-in (subscription access) or API key (usage-based; "standard API pricing instead of included ChatGPT plan credits") | Claude subscription OAuth (Pro/Max/Ultra/Team/Enterprise), Console API key, Bedrock/Vertex/Foundry, `ANTHROPIC_AUTH_TOKEN`, `apiKeyHelper`, `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` |
| Recommended for automation | API key: "API keys are still the recommended default for automation"; the CI/CD page treats ChatGPT-managed auth as an advanced option "only when you specifically need to run as your Codex account" | Headless docs: `--bare` is "the recommended mode for scripted and SDK calls", and bare mode uses `ANTHROPIC_API_KEY`/`apiKeyHelper` and **never** reads OAuth credentials or the keychain. `setup-token` is documented "for CI pipelines and scripts" but only for non-bare runs |
| Headless subscription sign-in | device-code login (`codex login --device-auth`) is **beta** and must be enabled in ChatGPT security settings first; Codex access tokens exist for **Enterprise** workspaces, "intended for trusted scripts, schedulers, and private CI runners" | `claude setup-token` produces a one-year OAuth token tied to the subscription; it "can only make model requests" |
| Credential storage | `auth.json` under `CODEX_HOME`, or the OS keyring (`cli_auth_credentials_store`: `file`/`keyring`/`auto`/`ephemeral`) | Linux: `~/.claude/.credentials.json` (0600); macOS: Keychain; Windows: `%USERPROFILE%\.claude\.credentials.json`; relocated by `CLAUDE_CONFIG_DIR` |
| Copying credentials | "Treat `~/.codex/auth.json` like a password"; "Do not share the same file across concurrent jobs or multiple machines"; ChatGPT-managed auth only on "trusted private infrastructure" | "developers may not collect, store, or intermediate Claude.ai credentials or session tokens" |
| Terms for products/services | API-key usage follows the API organisation's settings; ChatGPT usage follows the workspace's settings | "OAuth authentication is intended exclusively for purchasers of … subscription plans and is designed to support ordinary use of Claude Code"; "Developers building products or services that interact with Claude's capabilities … should use API key authentication"; "Advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage" |
| Billing trap | an `OPENAI_API_KEY`/`CODEX_API_KEY` in the environment switches to API billing | "If you have an active Claude subscription but also have `ANTHROPIC_API_KEY` set … Claude Code uses the API key once you approve it"; in `-p` mode the key is always used when present |

Reading these together (an interpretation, not a vendor statement): a single operator using
their own subscription interactively is ordinary use. A 24/7 server that runs subscription
credentials for a dashboard is at best a grey area for Codex and is described as API-key
territory by Anthropic. Neither vendor documents unattended server use of a personal
subscription as a supported, stable path.

## 3. Options

| Criterion | A. Official APIs | B. Official CLIs (subscription) | C. Hybrid |
|---|---|---|---|
| Officially supported for servers | **Yes** (API keys are the documented default for automation) | Codex: advanced/beta paths (device auth beta; access tokens Enterprise-only). Claude: `setup-token` for scripts, but the legal page points products/services to API keys | Yes for the API part; B's caveats for the CLI part |
| Auth lifecycle | static key; operator rotates; revocable in the vendor console | OAuth refresh inside the CLI; `auth.json` must persist and must not be shared; one-year Claude token; device-auth re-login when expired | both |
| Headless Linux container | trivial (HTTPS client) | needs Node/Rust binaries, a writable home, persistent credential file, no keychain | both |
| Billing | metered per token to the key owner; budgets enforceable by TECHI | subscription limits, opaque to TECHI; risk of silent switch to API billing if a key is present | mixed; harder to reason about |
| Multiple accounts | one key per account, natural | one sign-in per `CODEX_HOME`/`CLAUDE_CONFIG_DIR`; isolation unproven (D-07) | — |
| Secret handling | key in the credential store, decrypted per call | **CLI-owned token files on the server** that TECHI must neither read nor copy, yet must persist | both |
| Timeout / cancellation | request timeout + cancel the HTTP call; no child process | process-tree kill (D-21); a killed CLI may already have consumed quota | both |
| Rate limiting | documented HTTP 429 with `retry-after`; per-key limits | plan limits surfaced as CLI error text (needs pattern mapping) | both |
| Observability | `usage` object per response (input/output/cached tokens), request ids | stdout/stderr parsing; usage not reliably reported | partial |
| Reliability | vendor SLA for the API | depends on CLI release cadence, login state and interactive prompts | — |
| Operational complexity | low | high | highest |
| Fits "no automatic paid retries" | yes: SDK `max_retries=0` (the Anthropic and OpenAI SDKs default to 2 retries and also retry timeouts, so 0 must be set explicitly) | yes, with the D-21 runner | yes |

**Unsuitable for the cloud (stated plainly):** subscription-authenticated CLI runtimes are
**not suitable as the cloud production runtime** for TECHI. The vendors do not document them
as supported for unattended server use (Anthropic explicitly directs products and services
to API keys). Their credentials cannot be provisioned without copying sign-in state, which
this design forbids. And TECHI could not meter or cap their spend.

## 4. Recommendation (D-33)

**Initial cloud AI runtime: Option A, official APIs with API keys.**

| Provider (agent id) | Cloud adapter | Status |
|---|---|---|
| Claude (`claude`) | Anthropic Messages API through the official `anthropic` Python SDK (new dependency, approval at 3.6 with the D-06 conditions) | new; default model `claude-opus-5-5`, with `claude-sonnet-5-5` as the cheaper alternative the operator may choose per account |
| Codex / OpenAI (`gpt`) | OpenAI API through the existing `openai` SDK (already locked) | new adapter; model choice and pricing to verify at 3.6 |
| DeepSeek (`deepseek`) | existing NVIDIA NIM adapter (`agents/deepseek_agent.py`) | exists; created disabled (D-20) |
| Gemini (`gemini`) | Gemini API (adapter TBD) | deferred, disabled |

- Codex/Claude **CLIs stay supported for local use** on Windows/macOS (D-07, D-21) and are
  not shipped in the cloud image.
- The subscription CLIs could become an **opt-in hybrid** later only if all of these hold:
  the vendor documents the use as permitted; the sign-in is performed by the operator on the
  server itself (never copied from another machine); the CLI runs in a dedicated, sandboxed
  container with its own volume; and the readiness and billing state can be shown honestly.
  This is open decision OD-1. It is not part of Phase 3.
- No browser-based OAuth flow for CLI subscriptions is invented, and the dashboard never
  collects ChatGPT/Claude passwords or tokens.

Planning cost is in LINODE_DEPLOYMENT_DESIGN §5 (one call
≈ 8k input tokens measured from the prompt size; Opus 5.5 ≈ $0.09 per call; Sonnet 5.5
≈ $0.05). Each confirmed run calls each enabled provider exactly once.

## 5. API adapter design (Phase 3.6)

A thin `ProviderClient` per vendor behind the existing agent interface (`BaseAgent.generate_signal`):

- **Prompt:** the existing system prompt + `build_prompt(snapshot, schema)`; engine-specific
  prompt for spot (D-11). Structured output is requested natively where the API supports it
  (Anthropic `output_config.format` with the output JSON schema; OpenAI structured outputs),
  and the result is still validated by `agents/schema_validator.py` (schema enforcement
  stays authoritative).
- **Thinking/effort (Anthropic):** adaptive thinking is always on for Opus 5.5; depth is set
  with `output_config.effort` (default `medium` on this model, so set it explicitly per
  account). The output budget covers thinking, so `max_tokens` is set per account (default
  16k, non-streaming).
- **Refusals (Anthropic):** check `stop_reason == "refusal"` before reading content and map it
  to provider status `refused` (no fallback model in Phase 3). A server-side fallback would
  be a second paid model call, so it stays **off**, consistent with "one call per agent".
- **No retries:** SDK `max_retries=0`; one timeout per call (`timeout=` on the client, plus
  the existing `_call_once` grace timer). A timeout is final for that run (status `timeout`).
- **Usage:** `usage.input_tokens`, `output_tokens` and cache fields are written to
  `agent_outputs.tokens_in/out`. `cost_usd` is computed from a versioned price table in
  config (prices change; the table records its source date). New money columns use
  `Numeric`, not `Float` (CLOUD_DATABASE_MIGRATION §3).
- **Errors:** typed SDK exceptions mapped to `auth_failed`, `rate_limited` (with
  `retry-after` shown, **not** acted on), `model_unavailable`, `invalid_request`,
  `server_error`, `timeout`, `refused`, `invalid_output`. Bodies are redacted before storing.
- **Egress allowlist:** `api.anthropic.com`, `api.openai.com`, `integrate.api.nvidia.com`
  (existing), enforced in the adapter configuration (no free-form base URL in the UI).
- **Keys:** stored by the credential store (`ai_api_key`), decrypted per call, passed to the
  SDK client constructor explicitly, never via env. `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` are
  never set in the container environment, so no SDK picks up an ambient key.

## 6. Accounting and budgets

Per `ai_accounts` row (DATABASE_DESIGN §3.4, extended): `daily_call_limit`,
`monthly_token_limit`, `monthly_cost_budget_usd`, `max_concurrency` (1–4, default 1). Before a
call the service checks the month-to-date sum from `agent_outputs` (real runs only) plus
`ai_account_tests`. It refuses the call (`budget_exceeded`) when the estimate would exceed the
budget. The estimate is computed from the prompt's token count and the configured
`max_tokens`. The confirmation dialog shows the estimate per provider (existing
`estimated_cost_usd`).

## 7. Process safety (cross-platform remediation of the CLI runner)

This applies wherever a CLI runs (local Windows/macOS today; a future sandboxed CLI container
if OD-1 is ever accepted). It implements D-21 and SECURITY_AND_RISK §5.1–5.2:

| Requirement | POSIX (Linux/macOS) | Windows |
|---|---|---|
| No shell | `subprocess.Popen(argv, shell=False)` | same; `.cmd` shims handled per D-21 (run the target directly or a strict arg allowlist) |
| Trusted executable | absolute path resolved once, SHA-256 + version recorded; refuse if changed | same (`.exe` preferred; `.ps1` refused) |
| Validated argv | fixed templates from `config/model_config.yaml`; `{model}` regex + allowlist; `{output_file}` generated under the private temp dir | same |
| Environment | explicit allowlist (SECURITY_AND_RISK §5.2); never `MAQ_*`, never vendor API keys for a subscription CLI | same |
| Process-tree cancel | `start_new_session=True`; on timeout `os.killpg(pgid, SIGTERM)`, then `SIGKILL` after 5 s; `communicate(timeout=…)` always bounded. In a container, `init: true` reaps orphans | Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, `TerminateJobObject` on timeout; `taskkill /T /F` fallback |
| Hard timeout | wall-clock from spawn to reap; reported as `timeout` with the kill result | same |
| Retries | bounded at **zero** for paid calls; free probes may retry once | same |
| Logs | exit code + last 2 KB stderr, redacted | same |
| Concurrency | per-account semaphore (1–4) and a global cap | same |
| Usage accounting | per account; CLI usage marked `unmetered` when the CLI does not report tokens | same |

**Tests.** Linux/macOS (CI `ubuntu-latest` + local macOS): a fake CLI script that forks a
grandchild and sleeps. Assert that both are gone within timeout + 6 s
(`os.kill(pid, 0)` raises), that no `MAQ_*` reaches the child (the fake prints its env), that
shell metacharacters in `{model}` are refused before spawn, and that a changed executable hash
blocks the run (T-CLI-*). Windows (CI `windows-latest` + host check 7): the same fake as a
`.exe` built from Python via a tiny launcher and as a `.cmd` shim. Assert Job Object
termination of the grandchild, no `cmd.exe` in the process tree for `.exe` targets, and that
the `.cmd` argument allowlist rejects `& | % ^`. Containers: the same POSIX tests run inside
the api image in CI (T-IMG-04), so the runner is proven where it would run.

## 8. What the operator must decide

- OD-1: whether a subscription CLI runtime is ever wanted in the cloud (recommendation: no
  for Phase 3).
- The default Claude model per account (Opus 5.5 vs Sonnet 5.5) and the monthly budget.
- Whether OpenAI API access is wanted at 3.6, given that the Codex subscription cannot be
  reused there.
