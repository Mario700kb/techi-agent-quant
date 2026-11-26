"""The strategy lifecycle interface used by the EA mode rules (v03.5.0).

The lifecycle itself (states, transitions, its table) belongs to the strategy-lifecycle module, built
separately. This module only asks it one question: the current state of a strategy version.

Contract (for the integration):

* ``lifecycle_state(session, version_id) -> str`` returns the version's current lifecycle state;
* it returns ``"unknown"`` when no lifecycle exists yet (module missing, table missing, no row);
* ``qualified_paper`` assignments require exactly ``QUALIFIED_PAPER_ELIGIBLE``.

Resolution order: a provider registered with ``set_provider`` (tests, integration), else the
lifecycle module's ``lifecycle_state(version_id, session=None)`` (``maq_api.factory.lifecycle``,
integrated in v03.5.0), else ``"unknown"``. The table ``strategy_lifecycle_events`` is NOT read
directly: it holds only the operator transitions, the evidence states are derived by the module.
Any error (an ``UnknownVersionError`` included) is ``"unknown"`` (fail closed: "unknown" never grants
qualified PAPER).

``qualified_paper`` needs ``QUALIFIED_PAPER_ELIGIBLE`` to be assigned; a start of an existing
assignment also accepts ``PAPER_ACTIVE`` (the lifecycle moves an eligible version there when its
qualified PAPER starts), never anything else.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Final

from sqlalchemy.orm import Session

QUALIFIED_PAPER_ELIGIBLE: Final = "qualified_paper_eligible"
PAPER_ACTIVE: Final = "paper_active"
LIFECYCLE_MODULES: Final = ("maq_api.factory.lifecycle", "maq_api.services.strategy_lifecycle")
UNKNOWN: Final = "unknown"


Provider = Callable[[Session, str], str]
_provider: list[Provider] = []


def set_provider(provider: Provider | None) -> None:
    """Install (or with None remove) an explicit lifecycle provider."""
    _provider[:] = [provider] if provider is not None else []


def _module_provider() -> Provider | None:
    for name in LIFECYCLE_MODULES:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        found = getattr(module, "lifecycle_state", None)
        if callable(found):
            return lambda session, version_id: str(found(version_id, session=session))
    return None


def lifecycle_state(session: Session, version_id: str) -> str:
    provider = _provider[0] if _provider else _module_provider()
    try:
        if provider is None:
            return UNKNOWN
        state = provider(session, version_id)
    except Exception:  # an unreadable lifecycle never qualifies anything
        return UNKNOWN
    return str(state) if state else UNKNOWN
