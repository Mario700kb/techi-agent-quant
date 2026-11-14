# ADR-0009: Phase 1 dashboard: React + Vite SPA served by FastAPI (amends ADR-0003)

- Status: Accepted (2026-11-14, TECHI Agent Quant Phase 1)
- Date: 2026-11-14

## Context

ADR-0003 chose Next.js + shadcn/ui for the eventual control room, with Streamlit as a stopgap. TECHI Agent Quant Phase 1 needs a professional, read-only monitoring dashboard now, with these constraints:

- it must run on macOS without MetaTrader 5;
- it adds no infrastructure (no Node server in production, no Redis or Celery);
- it can never place an order.

## Options

1. **Next.js + shadcn/ui** (ADR-0003): SSR and server actions add a second server and a second place where write logic could live.
2. **React + TypeScript + Vite SPA + Tailwind**, built to static files and served by the FastAPI backend (`maq-api`).
3. Streamlit / NiceGUI: Python only, but a lower ceiling for a professional UI and harder to keep read-only by construction.

## Decision

Option 2. The dashboard is a static single-page app (`dashboard/`). The API serves `dashboard/dist` and owns every rule; the browser only reads it. The stack: TanStack Query for data, React Router for pages, a small in-house component set (status pills, data-origin badges, tables, empty/error states) and a dependency-free SVG line chart instead of a charting library.

The backend is a new workspace package, `maq-api` (FastAPI, SQLAlchemy 2, Alembic). It uses SQLite by default and PostgreSQL in deployment. Live updates use Server-Sent Events with a polling fallback, not WebSockets.

## Consequences

- One process serves both the API and the UI; in development, Vite proxies `/api` to it.
- The UI cannot have server-side write paths. The only writes are UI preferences and a local-file ingest, and tests enforce that list.
- A move to Next.js later (ADR-0003's full control room) can reuse the typed API client and the components.
- TradingView Lightweight Charts is not used yet, so no attribution is needed. Revisit for candlestick charts in Phase 2.
