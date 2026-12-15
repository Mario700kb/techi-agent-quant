"""v03.22.0: the DISPLAY cache of the global trial ledger (decisions never read it)."""

from __future__ import annotations

import contextlib
import time
from typing import Any

from maq_api.research import ledger_cache


def test_fresh_values_are_reused_and_stale_ones_refresh_in_the_background() -> None:
    calls: list[int] = []

    def build(_session: Any) -> dict[str, Any]:
        calls.append(1)
        return {"n_sel": len(calls)}

    ledger_cache.clear(force=True)
    try:
        first = ledger_cache.get(None, build=build)  # type: ignore[arg-type]
        assert first["n_sel"] == 1 and first["cache"]["stale"] is False
        assert ledger_cache.get(None, build=build)["n_sel"] == 1 and len(calls) == 1  # type: ignore[arg-type]
        ledger_cache._state["at"] -= ledger_cache.FRESH + 1  # age the value
        stale = ledger_cache.get(None, sessions=contextlib.nullcontext, build=build)  # type: ignore[arg-type]
        assert (
            stale["n_sel"] == 1 and stale["cache"]["stale"] is True
        )  # served once more, never blocking
        for _ in range(50):
            if len(calls) == 2:
                break
            time.sleep(0.02)
        assert ledger_cache.get(None, build=build)["n_sel"] == 2  # type: ignore[arg-type]
    finally:
        ledger_cache.clear()


def test_under_pytest_the_cache_is_off_by_default_and_decisions_never_use_it() -> None:
    ledger_cache.clear()
    n = iter(range(10))
    assert ledger_cache.get(None, build=lambda _s: {"v": next(n)})["v"] == 0  # type: ignore[arg-type]
    assert ledger_cache.get(None, build=lambda _s: {"v": next(n)})["v"] == 1  # type: ignore[arg-type]
    import inspect

    from maq_api.research import confirmatory_exec, trial_ledger

    assert "ledger_cache" not in inspect.getsource(confirmatory_exec.authorize)
    assert "ledger_cache" not in inspect.getsource(trial_ledger)
