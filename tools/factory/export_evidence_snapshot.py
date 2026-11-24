"""READ-ONLY evidence snapshot of one strategy version and one broker server (SF-2D input).

Run inside the api container (it only reads):
  docker exec -i -e V=<version id> -e S=<server> techi-api-1 python - < export_evidence_snapshot.py > snapshot.json
"""

import json
import os

from sqlalchemy import select

from maq_api.db.models import FactoryStrategyVersion, FactoryTrial
from maq_api.db.session import Database
from maq_api.factory import evidence
from maq_api.settings import ApiSettings

version, server = os.environ["V"], os.environ["S"]
with Database(ApiSettings.from_env().database_url).session() as s:
    row = s.get(FactoryStrategyVersion, version)
    status = evidence.status(s, version, server)
    trials = [
        t
        for t in s.scalars(
            select(FactoryTrial)
            .where(FactoryTrial.strategy_version_id == version)
            .order_by(FactoryTrial.id)
        )
        if evidence.trial_server(s, t) == server
    ]

    def latest(kind: str, verdicts: tuple[str, ...]) -> dict | None:
        found = [t for t in trials if t.kind == kind and t.verdict in verdicts]
        t = found[-1] if found else None
        return (
            None
            if t is None
            else {
                "trial": t.id,
                "verdict": t.verdict,
                "dataset": t.dataset_id,
                "settings": t.settings,
                "result": t.result,
                "row_hash": t.row_hash,
            }
        )

    snap = {
        "format": "techi-evidence-snapshot/1",
        "version_id": version,
        "server": server,
        "spec": row.spec if row else None,
        "status": status,
        "indicators": latest("evidence_indicators", ("PASS",)),
        "bid_basis": latest("evidence_bid_basis", ("PASS",)),
        "timezone": latest("evidence_timezone", ("RECORDED",)),
        "costs": latest("evidence_broker_costs", ("RECORDED",)),
        "spread_profile": latest("evidence_spread_profile", ("PASS",)),
        # N of the deflated Sharpe: every recorded backtest run of the strategy id (all versions,
        # all servers), read from each run's out_of_sample.daily_sharpe (fix 2026-11-24: the
        # earlier top-level key never existed, so the list was always empty)
        "prior_backtest_sharpes": evidence.prior_backtest_sharpes(s, row.strategy_id)
        if row
        else [],
    }
    s.rollback()
print(json.dumps(snap, sort_keys=True, default=str))
