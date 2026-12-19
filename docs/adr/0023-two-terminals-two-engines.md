# ADR-0023: Two MT5 terminals, one per engine, no failover

- **Status:** Accepted (operator decision OD-47, 2026-12-19). It approves development only. Deployment, activation, credential changes and
  every broker order stay separate decisions.
- **Extends:** ADR-0022 (multi-terminal execution). **Replaces:** every proposal of a third terminal.

## Decision

| | *****361, terminal `primary` | *****870, terminal `ea-scalping` |
|---|---|---|
| Account type | Standard | Raw Spread |
| Engine | Intraday PAPER, with the AI analysis, the scheduler, S0 and the Fusion 2 copies | Scalping Experimental PAPER |
| Prices | its own monitor | its own monitor |
| Charts and older candles | its own | its own |
| Costs | the spread of a Standard account | the Raw spread and a commission of 7 USD per lot and round trip (provisional) |
| Broker orders | locked (authority A) | locked; the Gold Bot EA (authority B) is not authorized |

1. **A source is a terminal, a broker server, an account type and an account.** Both accounts are on one server and quote different spreads,
   so a server name alone never identifies a price.
2. **No failover.** Without its terminal an engine opens nothing and closes nothing, and says so. It never asks the other terminal.
3. **Two portfolios.** Balance, positions, limits and results are never added together.
4. **The source of a running experiment never changes.** Another source is another protocol and needs a new activation.
5. **No third terminal, no third account, no larger server for one.**

## The scalping protocols

| | Protocol 1 | Protocol 2 |
|---|---|---|
| Key | `SQ-XAU-SCALP-PAPER-01` | `SQ-XAU-SCALP-PAPER-02` |
| sha256 | `aebd7f10…` | `74fc0184…` |
| Terminal | `primary` | `ea-scalping` |
| Quote measurement before an activation | S0 | `feed_hour`, measured on this terminal |
| Can be activated by the release with protocol 2 | no | yes |

Limits, signals, sizing, fills, exits and evidence rules are the same in both. An experiment that runs under protocol 1 continues under it, on
`primary`, after the release with protocol 2 is deployed. The virtual balance goes on from one experiment to the next; results are always
reported per experiment.

**Before the first activation of protocol 2** the new measurement needs at least 20 good session hours on two days, so about two to three
trading days after the deployment.

## The Gold Bot shares the terminal, not the authority

The Gold Bot EA stays assigned to *****870. Scalping PAPER only reads that terminal. They can share it under these rules:

1. **Reading needs no right to trade.** Quotes, bars and specifications also work in an investor session. The Quant side has no order route to
   this terminal, and its write locks stay.
2. **Only the EA may ever place an order there,** and only after its own written authorization. Scalping PAPER never sees the account's
   balance, positions or deals as its own: its account is virtual.
3. **Until the Gold Bot is authorized, the session should be the investor one** (AQ #25). A later change to a trading session is a login:
   prices are held while it runs, and a scalping position open at that moment becomes inconclusive.
4. **One change at a time.** No EA installation, terminal restart or account change while a scalping experiment runs, or its open results
   become inconclusive. The order is: stop the experiment, change the terminal, measure again, activate again.
5. **Attribution.** A deal of the EA carries its magic number. It belongs to the strategy whose delivered start was running when the position
   was opened; in doubt it belongs to nobody.

## Charts

A position keeps the market data source it was priced by. The Scalping page shows the candles of one terminal at a time and draws only the
positions and signals of that terminal: protocol 1 on *****361, protocol 2 on *****870. Positions of v03.26.x, stored without a terminal, take it
from the frozen protocol of their experiment. A position of another or an unknown source stays in the table with a warning and is never drawn on
these candles; when its own candles are unavailable the page says so.

## Consequences

- An outage of *****870 stops scalping only; an outage of *****361 stops Intraday only.
- Both engines still share one server, one network and one broker. This decision does not remove that risk.
- Turning the second price monitor on needs one setting, `MAQ_API_TERMINAL_MARKET_DATA=ea-scalping`, and the declared account types.
- An open scalping position has no protection while its terminal is silent. This was true before; it now depends on the second terminal,
  which the health check watches.
