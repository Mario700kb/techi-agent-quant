# Crypto plan — phase 0: a separate Binance engine

- Status: **implemented 2026-11-22** (operator approved phases 0 and 1 the same day) on branch
  `techi/binance-3-4`; deploy only with the operator's approval.
- Source of the plan: the research report "Strategji crypto Binance BTC ETH" (kept outside the
  repository), phase table "0. Ndarja".
- Goal: changing a crypto setting never changes MT5; stopping crypto never stops MT5.

## What is separate now

| Part | MT5 | Binance Spot (crypto) |
|---|---|---|
| Fusion values | `config/fusion_config.yaml` (unchanged) | the same file **plus** `config/engines/binance_spot.yaml` → `fusion` (empty today: identical until data justify a change) |
| Risk values | `config/risk_config.yaml` (unchanged) | the same file **plus** `binance_spot.yaml` → `risk`: `account_level.max_open_risk: 0.02` (BTC and ETH are one exposure, correlation about 0.9) |
| PAPER settings | as before | `binance_spot.yaml` → `paper`: `max_position_fraction: 0.5` (no single coin takes more than half the ledger), `default_ttl_minutes: 240` |
| Schedule | `analysis_schedule` (original keys, MT5 instruments only) | `analysis_schedule_crypto` (own instruments, timeframe, interval, daily maximum, request prefix `schedc-`) |
| Kill switch | the global one | its own `kill_switch_binance_spot.json` next to the global file; the global one stops both |
| Ledger | MT5 PAPER | crypto PAPER (since 3.5) |

The merged crypto profile is validated with the same models as the shared files, so the hard
limits in code (`maq_core.config.limits`) cap it: a profile can tighten, never loosen. An invalid
profile refuses crypto analysis instead of falling back silently.

## Kill switches (both enforced on the API path)

- Before phase 0 the global kill switch was **shown** on the dashboard but **not checked** by
  the API's own analysis → PAPER path (only by the CLI loop and the engine pipeline). It is now
  enforced: no paid request, no scheduled run and no new PAPER position while it is engaged.
- `halt_new`: nothing new; open positions keep their stop loss, take profit and time limit.
  `flatten`: also closes the engine's open PAPER positions at the next fresh quote
  (reason `kill_switch`).
- `PUT /api/v1/config/crypto-halt` (admin): stopping needs no reauth (safety first), resuming
  needs password + TOTP. Audited (`config.crypto_halt` / `config.crypto_resume`) and recorded as
  a kill-switch event. The global switch is not changed from the dashboard.

## Dashboard

- Trading terminal → Binance · crypto: "Crypto engine" card (running / stopped, Stop crypto,
  Resume crypto with reauth).
- Settings → AI Providers: a second schedule card, "Scheduled analysis · Binance crypto".

## Tests

`packages/maq-api/tests/test_crypto_phase0.py`: profile merge, hard limits, unknown keys, missing
file, the 50 % position cap, engine vs global switch, flatten per ledger, refused paid crypto
requests while stopped, the halt route (free stop, reauth to resume, audit, events), separate
schedules (instruments per market, own prefix and daily count, skipped while stopped).
