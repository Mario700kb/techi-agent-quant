# maq-api — TECHI Agent Quant dashboard API

FastAPI service behind the TECHI Agent Quant dashboard. **Phase 1: monitoring only — trading execution is DISABLED.**

- Reads what the engine writes (`logs/cycles/*.json`, `logs/paper_state.json`, `logs/events.db`) and normalizes it into its own database (SQLite by default, PostgreSQL supported).
- Watches the MT5 demo account through the gateway with a read-only broker view (`maq_brokers.safety.ReadOnlyBroker`), so it has no submit, close, modify or cancel method to call.
- Never starts an analysis and never calls an AI provider. Opening the dashboard costs nothing.
- Has no order endpoint. The only non-GET routes are `PUT /api/v1/settings/preferences` (display preferences) and `POST /api/v1/ingest` (re-read local files). `tests/test_api_security.py` enforces both rules.

```bash
uv run maq-api serve                 # http://127.0.0.1:8000, docs at /api/v1/docs
uv run maq-api db upgrade            # alembic upgrade head (also done at start-up)
uv run maq-api ingest                # read logs/cycles and the paper state once
uv run maq-api fixtures seed|clear   # FIXTURE-labelled sample runs for UI work
```

PostgreSQL: `uv run --with "psycopg[binary]" maq-api serve` with
`MAQ_API_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/techi`.

Configuration is through environment variables (see `src/maq_api/settings.py`).
Endpoints, schema and status values are described in `docs/operations/dashboard.md`.
