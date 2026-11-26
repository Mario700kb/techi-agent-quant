"""Scheduler modes, the deterministic market scanner and the AI market context (v03.5.0, local).

Nothing in this package calls an AI provider or reaches a broker write path:

* ``settings``       the scheduler mode (FIXED_INTERVAL default, EVENT_DRIVEN, ADAPTIVE_HYBRID) and
                     its controls (cooldown, deduplication, max cycles per hour, retry budget).
* ``scanner``        deterministic events from closed bars and quotes (no AI calls).
* ``gate``           the pure decision whether a scanner event may start an AI analysis.
* ``context``        the ``techi-ai-context/1`` object (TECHI EA protocol v1, section 8).
* ``trading_modes``  the backend checks for HYBRID and the qualification separation.
* ``units``          XAUUSD price / point / pip conversions.
* ``hold_analytics`` why the ensemble says HOLD (read-only statistics).
* ``runtime``        wires the above into ``services.analysis_schedule.AnalysisScheduler``.
"""
