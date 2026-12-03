"""A6 alternative historical tick acquisition (third-party feeds; ``docs/phase-3/A6_HISTORICAL_DATA.md`` §9).

Acquisition is separate from validation and from the network-isolated validator: this package downloads ORIGINAL
source files into an acquisition store (monthly partitions, resumable, SHA256 per file, append-only event log),
assesses tick quality and derives M1 bid bars (``techi-thirdparty-bars/1``) that the existing dataset register
(``maq-api research-data inspect|register``) can take. It never registers, classifies, validates or backtests on its
own, and a third-party feed is never a broker account's execution cost.

* ``sources``: the evaluated sources (Dukascopy BLOCKED, HistData available) and their readers;
* ``ticks``: one streaming pass: tick quality report + M1 bars + the derived bar file;
* ``downloader``: plan (hold-out refused before any request), store, run (retries, rate-limit stop, storage limits,
  duplicate detection), status and the storage estimate.
"""
