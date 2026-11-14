"""Import the MetaTrader5 package where it exists; elsewhere, fail on first *use*, not on import.

The official package only ships for Windows. Legacy modules (``tools.mt5_tools``,
the executor, ...) import it at module level, which used to make the whole
analysis stack -- fusion, risk guards, agents -- unimportable on macOS even
though none of that needs a terminal. With :func:`load_mt5` the modules
import anywhere; touching any MT5 function or constant on a machine without
the package raises ``RuntimeError`` (which callers already treat as "MT5
unavailable" and fail closed on).
"""

from __future__ import annotations

from typing import Any

MISSING_MESSAGE = "the MetaTrader5 package is not installed (it only exists for Windows)"


class MissingMetaTrader5:
    """Stands in for the package; every attribute access raises ``RuntimeError``."""

    __name__ = "MetaTrader5"
    available = False

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        raise RuntimeError(f"MetaTrader5.{name}: {MISSING_MESSAGE}")

    def __repr__(self) -> str:
        return "<MetaTrader5: not installed>"


def load_mt5() -> Any:
    try:
        import MetaTrader5  # type: ignore[import-not-found]
    except ImportError:
        return MissingMetaTrader5()
    return MetaTrader5
