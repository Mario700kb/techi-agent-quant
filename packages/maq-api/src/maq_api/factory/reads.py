"""The rows one display request needs more than once, read once (AQ #16).

``GET /factory/research`` read every version and every backtest trial again for each research program (3,573 statements, 56 s on
the production history). A request may hand this object to the functions below; they then work on these rows instead of selecting
them again. It lives as long as the request: nothing is kept between requests. Decisions (campaign creation, snapshots, gates,
host commands) pass none and read for themselves, as before."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryDataset,
    FactoryStrategyVersion,
    FactoryTrial,
    StrategyLifecycleEvent,
)


@dataclass(frozen=True)
class Reads:
    versions: list[FactoryStrategyVersion]  # by registration time
    trials: list[FactoryTrial]  # every kind, by id
    trials_of: dict[str, list[FactoryTrial]]
    events_of: dict[str, list[StrategyLifecycleEvent]]
    datasets: list[FactoryDataset]  # held so that ``session.get`` finds them in the session

    @classmethod
    def load(cls, session: Session) -> Reads:
        trials = list(session.scalars(select(FactoryTrial).order_by(FactoryTrial.id)))
        of: dict[str, list[FactoryTrial]] = defaultdict(list)
        for t in trials:
            of[t.strategy_version_id].append(t)
        events: dict[str, list[StrategyLifecycleEvent]] = defaultdict(list)
        for e in session.scalars(select(StrategyLifecycleEvent).order_by(StrategyLifecycleEvent.id)):
            events[e.strategy_version_id].append(e)
        versions = list(session.scalars(select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at)))
        return cls(versions, trials, dict(of), dict(events), list(session.scalars(select(FactoryDataset))))
