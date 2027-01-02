"""ONE read-only look at the recorded runs and trades of strategy version 9eb2ce6a (operator approval 2027-01-02, written).
Reads rows that exist already: specification, recorded runs, recorded trades, the version's own line in campaign rc-0053. No quote, no bar,
no new calculation in production, nothing of other versions but counts, nothing of 2022-2023 or from 2026-08-10 on, nothing of OD-07.
Writes one JSON document to stdout. Runs in its own process, never in the api."""
import json, os, resource, sys, time
from datetime import UTC, datetime

from sqlalchemy import func, or_, and_, select, text

PREFIX, CAMPAIGN = "9eb2ce6a0069", "rc-0053"
#: the released development windows; a run outside them is counted, never read
ALLOWED = ((datetime(2018, 1, 1, tzinfo=UTC), datetime(2022, 1, 1, tzinfo=UTC)), (datetime(2024, 1, 1, tzinfo=UTC), datetime(2025, 9, 25, 10, tzinfo=UTC)))
RUN = ("evidence_id", "source", "engine_kind", "engine_sha256", "instrument", "timeframe", "dataset_sha256", "window_start", "window_end", "data_authorization",
       "trades", "net", "metrics", "eligibility_status", "engineering_verdict", "financial_verdict", "learning_eligible", "cost_model_sha256", "job_spec_sha256", "generated_at", "imported_at")
TRADE = ("seq", "side", "entry_time", "entry_price", "exit_time", "exit_price", "volume", "stop", "target", "entry_reason", "exit_reason", "gross", "commission", "swap", "net", "mfe", "mae")


def utc(v):
    return v if v.tzinfo else v.replace(tzinfo=UTC)


def own(node, version):
    """a copy without the parts that belong to another version"""
    if isinstance(node, dict):
        names = [node.get(k) for k in ("strategy_version", "version", "version_id") if isinstance(node.get(k), str) and len(node[k]) == 64]
        if any(n != version for n in names):
            return None
        out = {k: own(v, version) for k, v in node.items() if not (len(str(k)) == 64 and str(k) != version)}
        return {k: v for k, v in out.items() if v is not None}
    if isinstance(node, list):
        return [x for x in (own(v, version) for v in node) if x is not None]
    return None if isinstance(node, str) and len(node) > 4000 else node


def read(s):
    from maq_api.db.models import (ConfigVersion, EvolutionGeneration, EvolutionMember, FactoryStrategyVersion as V, FactoryTrial, ResearchEvidence as E,
                                   ResearchEvidenceTrade as T)
    ids = list(s.scalars(select(V.id).where(V.id.like(PREFIX + "%"))))
    assert len(ids) == 1, ("version not unique", len(ids))
    vid = ids[0]; v = s.get(V, vid)
    out = {"format": "techi-version-look/1", "version": vid, "strategy_id": v.strategy_id, "timeframe": v.timeframe, "spec": v.spec, "registered_at": v.registered_at}
    inside = or_(*[and_(E.window_start >= a, E.window_end <= b) for a, b in ALLOWED])
    out["runs_outside_the_released_windows"] = s.scalar(select(func.count()).select_from(E).where(E.strategy_version == vid, ~inside))
    out["runs"] = []
    for row in s.execute(select(*[getattr(E, c) for c in RUN]).where(E.strategy_version == vid, inside, E.data_authorization == "authorized_dev").order_by(E.window_start, E.cost_model_sha256)).all():
        run = dict(zip(RUN, row)); assert any(a <= utc(run["window_start"]) and utc(run["window_end"]) <= b for a, b in ALLOWED)
        run["trade_list"] = [dict(zip(TRADE, t)) for t in s.execute(select(*[getattr(T, c) for c in TRADE]).where(T.evidence_id == run["evidence_id"]).order_by(T.seq))]
        out["runs"].append(run)
    out["factory_trials_of_the_version"] = s.scalar(select(func.count()).select_from(FactoryTrial).where(FactoryTrial.strategy_version_id == vid))
    try:  # a part that cannot be read never costs the runs and trades above
        with s.begin_nested():
            M = EvolutionMember
            out["evolution"] = [{"campaign": m.campaign_key, "member": m.member_key, "generation": m.generation, "origin": m.origin, "niche": m.niche, "parents": len(m.parents or []), "status": m.status,
                                 "metrics": m.metrics, "objectives": m.objectives, "candidate": m.candidate} for m in s.scalars(select(M).where(M.version_id == vid).order_by(M.id))]
            out["members_in_campaign"] = s.scalar(select(func.count()).select_from(M).where(M.campaign_key == CAMPAIGN))
    except Exception as error:
        out.setdefault('unavailable', {})['evolution'] = type(error).__name__ + ': ' + str(error)[:300]
    try:  # a part that cannot be read never costs the runs and trades above
        with s.begin_nested():
            keys = {vid, *[m["member"] for m in out.get("evolution", [])]}
            out["finalists_and_selection"] = [{"kind": g.kind, "generation": g.generation, "number": len(g.population), "stats": own(g.stats, vid),
                                               "own": [p for p in g.population if p.get("id") in keys or p.get("version_id") in keys]}
                for g in s.scalars(select(EvolutionGeneration).where(EvolutionGeneration.campaign_key == CAMPAIGN, EvolutionGeneration.kind.in_(("finalists", "selection"))).order_by(EvolutionGeneration.id))]
    except Exception as error:
        out.setdefault('unavailable', {})['finalists'] = type(error).__name__ + ': ' + str(error)[:300]
    try:  # a part that cannot be read never costs the runs and trades above
        with s.begin_nested():
            doc = s.scalars(select(ConfigVersion).where(ConfigVersion.kind == "research_campaign", ConfigVersion.doc_key == CAMPAIGN).order_by(ConfigVersion.version.desc()).limit(1)).one()
            c = dict(doc.content); pop = c.pop("population", None) or {}
            out["campaign"] = {"keys": sorted(c), **{k: own(c[k], vid) for k in c if k not in ("requests", "events", "history", "retries")},
                               "population": {k: own(pop[k], vid) for k in ("config", "partition", "costs", "selection_rule", "outcome", "ledger", "features", "gap_policy") if k in pop}}
    except Exception as error:
        out.setdefault('unavailable', {})['campaign'] = type(error).__name__ + ': ' + str(error)[:300]
    return json.loads(json.dumps(out, default=lambda x: x.isoformat() if isinstance(x, datetime) else str(x)))


def main():
    from maq_api.db.session import Database
    from maq_api.settings import ApiSettings
    resource.setrlimit(resource.RLIMIT_DATA, (600 << 20, 600 << 20)); os.nice(19); start = time.time()
    with Database(ApiSettings.from_env().database_url).session() as s:
        s.execute(text("SET TRANSACTION READ ONLY")); assert s.execute(text("SHOW transaction_read_only")).scalar() == "on"
        s.execute(text("SET LOCAL statement_timeout = '120s'"))
        out = read(s); assert not s.new and not s.dirty and not s.deleted; s.rollback()
    out["seconds"] = round(time.time() - start, 1); out["read_at"] = datetime.now(UTC).isoformat()
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
