"""The TECHI EA bridge on the Agent Quant side (v03.5.0; work/specs/TECHI_EA_PROTOCOL_V1.md §7).

* ``compile``   manifest / command / AI-context **bodies** (the gateway numbers and signs them);
* ``gateway``   the HTTP client for the gateway's EA routes (admin token writes, read token reads);
* ``service``   portfolios, assignments, control actions and the mode rules;
* ``importer``  telemetry and closed virtual trades from the gateway into the database;
* ``lifecycle`` the interface to the strategy lifecycle (another module owns its table).

The api never holds the HMAC key and has no order path: EA PAPER runs in the EA's virtual ledger.
"""
