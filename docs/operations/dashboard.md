# TECHI Agent Quant dashboard: operator guide (Phase 1)

**Audience:** whoever runs the dashboard locally (macOS, Linux or Windows).
**Phase 1:** monitoring only. **Trading execution is DISABLED** and cannot be enabled from the dashboard, the API, config files or the CLI.

## 1. Start it on a Mac

Prerequisites: [uv](https://docs.astral.sh/uv/) (`brew install uv`) and Node.js 20+ (`brew install node`).

```bash
cd /Users/mario.lika/Techi-Multi-Agent-Quant/multi-agent-quant
git switch techi/development
uv sync                                   # Python 3.13 venv with every package

# Terminal 1 -- API on http://127.0.0.1:8000 (creates/migrates logs/techi_dashboard.db)
uv run maq-api serve

# Terminal 2 -- dashboard dev server on http://127.0.0.1:5173 (proxies /api to :8000)
cd dashboard && npm ci && npm run dev
```

Single-process alternative: build once, and the API serves the dashboard at http://127.0.0.1:8000.

```bash
cd dashboard && npm ci && npm run build && cd ..
uv run maq-api serve
```

No MT5 terminal is needed on the Mac. The broker shows `Not configured`, and market data, positions and account data show UNAVAILABLE.

### Data to look at

- **Real engine output:** run a cycle (it calls the AI providers, so it costs tokens; dry run, nothing is sent). Each cycle file in `logs/cycles/` is ingested within 30 s, or at once via *System Health → Re-read engine output*.
- **UI development without any engine output:** `uv run maq-api fixtures seed` adds 12 sample runs labelled **FIXTURE** everywhere. Remove them with `uv run maq-api fixtures clear`. Fixtures never include balances, quotes, positions or P&L.

## 2. Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `MAQ_API_DATABASE_URL` | `sqlite:///<project>/logs/techi_dashboard.db` | SQLAlchemy URL. PostgreSQL: `postgresql+psycopg://user:pass@host:5432/techi`; run with `uv run --with "psycopg[binary]" maq-api serve` |
| `MAQ_API_HOST` / `MAQ_API_PORT` | `127.0.0.1` / `8000` | The API has no authentication in Phase 1: keep it on localhost or a trusted network |
| `MAQ_API_CORS_ORIGINS` | the Vite dev server | Comma-separated |
| `MAQ_GATEWAY_URL` / `MAQ_GATEWAY_TOKEN` | unset | MT5 gateway (Windows). Unset → `not_configured` |
| `MAQ_API_INSTRUMENTS` | XAUUSD + 7 FX majors | Default instrument list (changeable in Settings) |
| `MAQ_API_MARKET_POLL_SECONDS` | 10 | Gateway poll interval |
| `MAQ_API_INGEST_POLL_SECONDS` | 30 | Cycle-file ingest interval |
| `MAQ_API_STALE_SECONDS` | 120 | Quotes older than this are STALE |
| `MAQ_API_EVENT_RETENTION` / `MAQ_API_SNAPSHOT_RETENTION` | 20000 / 50000 | Row limits for event and snapshot history |
| `MAQ_API_AUTO_MIGRATE` | 1 | Run `alembic upgrade head` at start-up |
| `MAQ_KILL_SWITCH_FILE` | `<project>/logs/kill_switch.json` | The one kill switch shared by the CLI, loops and API |

Database commands:

```bash
uv run maq-api db upgrade     # migrate to head
uv run maq-api db current     # show the revision
uv run maq-api ingest         # one ingest pass, prints a JSON report
```

## 3. Pages

| Page | Shows |
|---|---|
| Overview | System status, execution DISABLED, broker link, account type, AI agents, latest fusion signal, signals today, risk status, paper P&L and equity curve (only when recorded), service health, recent activity |
| AI Agents | Each agent's provider, model, enabled/configured state, last analysis, latency, success rate, tokens and cost (only when recorded), recent outputs and errors; analysis-run results |
| Signals & Fusion | Signal history with every agent's vote, fusion outcome, confidence, risk decision, lifecycle and warnings; filters by instrument, agent, outcome, risk and date; fusion history |
| Risk Center | Execution authorization and its rules, kill switch, enforcement, configured and hard limits, exposure, daily loss, sizing, risk decisions, safety events |
| Trading Monitor | Quotes with freshness, broker link, DEMO account metadata, open positions, 7-day closed trades, paper results |
| System Health | Backend, database, gateway, configuration, AI provider configuration (never key values), last analysis, errors, service events, engine event log, version |
| Settings | Display preferences (theme, up/down colours, time zone, refresh, instruments); everything else read-only |

## 4. Status vocabulary

| Value | Meaning |
|---|---|
| `connected` | The gateway answered on the last poll |
| `disconnected` | Configured, but not reachable; positions become *unknown* and kept quotes STALE |
| `stale` | Connected, but every quote is older than `MAQ_API_STALE_SECONDS` (market closed or feed stalled) |
| `error` | Reachable but refusing (for example a wrong token) |
| `not_configured` | No gateway URL/token |
| `ok` / `degraded` / `down` | Service state |
| Agent `ok` / `error` / `timeout` / `unavailable` / `disabled` / `never_run` | Last recorded result; `unavailable` = provider not configured (CLI missing or API key variable not set) |
| Run `completed` / `partial` / `failed` | All agents answered / some failed / no fusion decision |
| Risk `approved` / `rejected` / `not_applicable` | The risk layer let BUY/SELL through / turned it into HOLD / the ensemble said HOLD |

Data-origin badges: **DEMO** (a broker account that reports itself as demo), **REAL · READ-ONLY**, **CONTEST**, **PAPER** (simulated locally), **FIXTURE** (sample data), **SOURCE UNKNOWN** (older cycle files without an account type) and **UNAVAILABLE**.

## 5. What the dashboard can and cannot change

- **Can:** display preferences (`PUT /api/v1/settings/preferences`), and re-reading local engine output (`POST /api/v1/ingest`).
- **Cannot:** place, close, modify or cancel orders; enable execution; change risk limits; engage or release the kill switch (use `uv run maq kill-switch …`); start an AI analysis.

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| "The API is not reachable" in the browser | Start `uv run maq-api serve`; the dev server proxies to 127.0.0.1:8000 (`TECHI_API_URL` overrides) |
| Schema-not-at-head notice | `uv run maq-api db upgrade` |
| Configuration `degraded` | `uv run maq config validate` lists the problems |
| No analysis runs | No cycle files yet in `logs/cycles/`, or *Re-read engine output* |
| Agents `unavailable` | The CLI is not on PATH, or `NVIDIA_API_KEY` is not set in the API's environment |
