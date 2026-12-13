"""Strategy Factory Phase C: dynamic registration of AI-generated candidates and explicit evidence
inheritance (operator authorization of 2026-11-24).

Registration turns an ACCEPTED candidate of a campaign into an immutable
``factory_strategy_versions`` row without a bundled file or an image rebuild. It re-validates
everything first: the specification loads; its canonical hash is the recorded one (immutability);
the frozen template sections are byte-equal to the campaign's template; every indicator is in the
campaign's parity allow-list; the rule fingerprint is the recorded one; neither the same
specification (exact duplicate) nor the same rules (semantic duplicate) is registered under another
candidate. A repeated registration of the same candidate returns the existing row (idempotent);
two concurrent ones collide on the primary key and the lifecycle unique index. Registration never
grants trading eligibility.

Evidence inheritance writes ONE explicit ``evidence_inherited`` row per category, each naming its
source row (id, kind, row hash), the hashes it relied on and every applicability check with its
result; the row's verdict is INHERITED only when every check holds, else REFUSED. A PASS is never
inherited implicitly: ``evidence.status`` counts an inherited row only when it is INHERITED.

* dataset   (C-07 bid basis): the same server and dataset; the candidate's instrument/timeframe
* broker    (D-SF-9 time zone, C-18 costs): the same server; the campaign's rule; costs frozen
* cost      (C-16 spread profile): the same server, account type and the template's profile hash
* indicator (C-01/02/03): every indicator definition of the candidate verified on the dataset
* strategy  : never inherited: each candidate needs its own backtest trial (Phase D)
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryDataset,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.factory import candidates as cands
from maq_api.factory import evidence, generator, lifecycle
from maq_api.factory.spec import FORMAT as FORMAT_V1
from maq_api.factory.spec import FORMAT_V2, load

INHERITED = "evidence_inherited"
CATEGORIES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    # category: (source kind, source satisfying verdict, conventions covered)
    "dataset_bid_basis": ("evidence_bid_basis", "PASS", ("C-07",)),
    "broker_timezone": ("evidence_timezone", "RECORDED", ("D-SF-9",)),
    "broker_costs": ("evidence_broker_costs", "RECORDED", ("C-18",)),
    "cost_profile": ("evidence_spread_profile", "PASS", ("C-16",)),
    "indicators": ("evidence_indicators", "PASS", ("C-01", "C-02", "C-03")),
}


class RegistrationError(ValueError):
    pass


def source_file(campaign: FactoryCampaign, candidate: FactoryCandidate) -> str:
    return f"generated:{campaign.name}:{candidate.id}"[:128]


def _registered_fingerprints(session: Session, exclude: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for v in session.scalars(select(FactoryStrategyVersion)):
        if v.id == exclude:
            continue
        try:
            out[cands.rule_fingerprint(load(v.spec))] = v.id
        except (ValidationError, ValueError, KeyError):
            continue
    return out


def _require_market_integrity(session: Session, camp: FactoryCampaign) -> None:
    """SEC-01 (v03.4.6, review LOW-1): a contaminated market-research campaign (a call made without
    the market generator/context) registers nothing: its candidates never become versions."""
    bad = generator.incompatible_calls(session, camp)
    if bad:
        raise RegistrationError(f"the market-research campaign has calls made without the market "
                                f"generator/context (reservations {bad}): it is contaminated, "
                                "nothing is registered")  # fmt: skip


def register_candidate(
    session: Session, candidate_id: int, actor: str | None
) -> tuple[FactoryStrategyVersion, bool]:
    """(version, created). Idempotent for the same candidate; refuses everything else."""
    cand = session.get(FactoryCandidate, candidate_id)
    if cand is None:
        raise RegistrationError(f"unknown candidate {candidate_id}")
    camp = session.get(FactoryCampaign, cand.campaign_id)
    assert camp is not None
    current = lifecycle.state(session, cand.id)
    if current in ("registered", "evidence_checked", "backtested", "abandoned"):
        existing = session.get(FactoryStrategyVersion, cand.spec_sha256 or "")
        if existing is not None and existing.source_file == source_file(camp, cand):
            return existing, False  # idempotent
    if cand.status != "accepted" or current != "accepted":
        raise RegistrationError(
            f"candidate {cand.id} is {current or cand.status}: only an accepted candidate is registered"
        )
    if lifecycle.frozen(session, camp.id):
        raise RegistrationError("the campaign is frozen: nothing more is registered")
    _require_market_integrity(session, camp)
    problems: list[str] = []
    try:
        spec = load(cand.spec or {})
    except ValidationError as error:
        raise RegistrationError(
            f"the stored specification is invalid: {error.errors()[0]['msg']}"
        ) from None
    if spec.version_id() != cand.spec_sha256:
        problems.append(
            "the specification does not hash to its recorded canonical sha256 (changed)"
        )
    template = session.get(FactoryStrategyVersion, camp.template_version_id)
    assert template is not None
    tpl = load(template.spec).model_dump(mode="json", exclude_none=True)
    mine = spec.model_dump(mode="json", exclude_none=True)
    # v03.9.5 (techi-generator/6): the campaign's frozen research catalog replaces the parity allow-list, and a
    # candidate that uses a higher-timeframe indicator or a time window is techi-strategy/2 (a strict superset)
    catalog = generator.catalog_of(camp.preregistration)
    # WS-DE (techi-generator/8): a /3 candidate is techi-strategy/3 (a strict superset of /2, research engine only)
    upgraded = (catalog is not None and mine.get("format") in (FORMAT_V2, "techi-strategy/3", "techi-strategy/4")
                and tpl.get("format") == FORMAT_V1)  # fmt: skip
    drift = [k for k in cands.TEMPLATE_KEYS if mine.get(k) != tpl.get(k) and not (upgraded and k == "format")]
    if drift:
        problems.append(f"frozen sections differ from the campaign template: {drift}")
    parity = catalog if catalog is not None else camp.preregistration["parity_indicators"]
    word = "research-catalog" if catalog is not None else "parity-verified"
    for name, ind in mine["indicators"].items():
        if parity.get(name) != {**{"source": "close", "exclude_current": False}, **ind}:
            problems.append(f"indicator {name} is not a {word} definition")
    if cands.rule_fingerprint(spec) != cand.rule_fingerprint:
        problems.append("the rule fingerprint differs from the recorded one")
    if (
        not spec.strategy_id.startswith(f"{camp.program}-C{camp.id:02d}-")
        or spec.status != "RESEARCH"
    ):
        problems.append("the strategy id or status was not assigned by the campaign")
    existing = session.get(FactoryStrategyVersion, spec.version_id())
    if existing is not None:
        problems.append(
            f"exact duplicate of registered version {existing.id[:12]} ({existing.source_file})"
        )
    twin = _registered_fingerprints(session, exclude=spec.version_id()).get(
        cands.rule_fingerprint(spec)
    )
    if twin is not None:
        problems.append(f"semantically equivalent to registered version {twin[:12]} (same rules)")
    if problems:
        raise RegistrationError("; ".join(problems))
    row = FactoryStrategyVersion(id=spec.version_id(), strategy_id=spec.strategy_id, version_label=spec.version,
                                 status=spec.status, engine=spec.engine, instrument=spec.instrument,
                                 timeframe=spec.timeframe, spec=mine, source_file=source_file(camp, cand),
                                 registered_by=actor)  # fmt: skip
    try:
        with session.begin_nested():  # a concurrent registration collides on the primary key
            session.add(row)
            session.flush()
    except IntegrityError:
        session.expire_all()
        winner = session.get(FactoryStrategyVersion, spec.version_id())
        if winner is not None and winner.source_file == source_file(camp, cand):
            return winner, False
        raise RegistrationError(
            "a concurrent registration of another candidate holds this id or label"
        ) from None
    lifecycle.transition(
        session,
        cand,
        "registered",
        actor,
        {"version_id": row.id, "rule_fingerprint": cand.rule_fingerprint},
    )
    return row, True


def _template_rows(session: Session, camp: FactoryCampaign) -> dict[str, FactoryTrial | None]:
    """The template version's satisfying evidence row of each kind on the campaign's server."""
    st = evidence.status(session, camp.template_version_id, camp.server)
    by_kind: dict[str, FactoryTrial | None] = {}
    for kind in {k for k, _, _ in CATEGORIES.values()}:
        ids = [v["trial"] for v in st["satisfied"].values() if v["kind"] == kind]
        by_kind[kind] = session.get(FactoryTrial, ids[0]) if ids else None
    tz = st["timezone"].get("trial")
    by_kind["evidence_timezone"] = session.get(FactoryTrial, tz) if tz else None
    return by_kind


def inherit_evidence(session: Session, version_id: str, actor: str | None) -> dict[str, Any]:
    """One explicit row per category for a registered candidate version (INHERITED or REFUSED)."""
    version = session.get(FactoryStrategyVersion, version_id)
    if version is None or not (version.source_file or "").startswith("generated:"):
        raise RegistrationError("only a registered generated version inherits evidence")
    _, camp_name, cand_id = (version.source_file or "").split(":", 2)
    camp = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == camp_name)).first()
    cand = session.get(FactoryCandidate, int(cand_id))
    if camp is None or cand is None or cand.spec_sha256 != version.id:
        raise RegistrationError("the version's campaign or candidate record does not match")
    if lifecycle.state(session, cand.id) != "registered":
        raise RegistrationError(
            f"candidate {cand.id} is {lifecycle.state(session, cand.id)}: evidence is checked once, after registration"
        )
    spec = load(version.spec)
    sources = _template_rows(session, camp)
    pre = camp.preregistration
    template = session.get(FactoryStrategyVersion, camp.template_version_id)
    assert template is not None
    tpl = load(template.spec)
    results: dict[str, str] = {}
    for category, (kind, verdict, covers) in CATEGORIES.items():
        src = sources.get(kind)
        checks: dict[str, bool] = {"source_exists": src is not None}
        hashes: dict[str, Any] = {"candidate_spec_sha256": version.id, "template_version_id": camp.template_version_id,
                                  "dataset_sha256": camp.dataset_id}  # fmt: skip
        if src is not None:
            checks["source_of_template_version"] = (
                src.strategy_version_id == camp.template_version_id
            )
            checks["source_verdict_satisfies"] = src.verdict == verdict
            checks["same_server"] = evidence.trial_server(session, src) == camp.server
            hashes["source_row_hash"] = src.row_hash
            if category in ("dataset_bid_basis", "indicators", "broker_costs"):
                checks["same_dataset"] = src.dataset_id == camp.dataset_id
            if category == "dataset_bid_basis":
                ds = session.get(FactoryDataset, camp.dataset_id)
                if spec.timeframe == "M5" or ds is None:
                    checks["same_instrument_timeframe"] = ds is not None and (
                        ds.instrument,
                        ds.timeframe,
                    ) == (spec.instrument, spec.timeframe)
                else:  # v03.4.7: M15/H1 bars derived from this M5 dataset (techi-generator/4 campaigns)
                    checks["same_instrument"] = ds.instrument == spec.instrument
                    checks["derived_from_m5_dataset"] = (
                        ds.timeframe == "M5" and spec.timeframe in ("M15", "H1") and spec.timeframe == tpl.timeframe
                        and (pre.get("generator") or {}).get("bars_basis") == "derived_from_m5_not_broker_verified"
                    )  # fmt: skip
            if category == "broker_timezone":
                checks["same_rule"] = (src.settings or {}).get("rule") == pre["research_context"][
                    "rule"
                ]
            if category == "broker_costs":
                checks["costs_section_frozen"] = spec.costs == tpl.costs
            if category == "cost_profile":
                result = src.result or {}
                hashes["profile_sha256"] = result.get("profile_sha256")
                checks["same_account_type"] = (src.settings or {}).get("account_type") == pre[
                    "account_type"
                ]
                latest = evidence.latest_spread_profile(
                    session, camp.template_version_id, camp.server
                )
                checks["latest_template_profile"] = latest is not None and latest.id == src.id
                checks["execution_spread_frozen"] = (
                    spec.costs.execution_spread == tpl.costs.execution_spread
                )
            if category == "indicators":
                verified = src.result or {}
                for name, ind in spec.indicators.items():
                    definition = ind.model_dump(mode="json")
                    checks[f"{name}_definition_is_parity"] = (
                        pre["parity_indicators"].get(name) == definition
                    )
                    checks[f"{name}_verified_on_dataset"] = (verified.get(name) or {}).get(
                        "verdict"
                    ) in ("PASS", "DOCUMENTED")
        ok = all(checks.values())
        settings = {"category": category, "covers": list(covers), "source_kind": kind, "source_row": src.id if src else None,
                    "source_verdict": src.verdict if src else None, "server": camp.server, "checks": checks, "hashes": hashes,
                    "campaign": camp.name, "candidate": cand.id, "rule": (src.settings or {}).get("rule") if src else None,
                    "recorded_by": actor}  # fmt: skip
        evidence.append_trial(session, version_id=version.id, dataset_id=camp.dataset_id, kind=INHERITED,
                              settings=settings, result={"outcome": "INHERITED" if ok else "REFUSED"},
                              verdict="INHERITED" if ok else "REFUSED")  # fmt: skip
        results[category] = "INHERITED" if ok else "REFUSED"
    results["strategy"] = "NOT INHERITABLE: own backtest trial required"
    lifecycle.transition(session, cand, "evidence_checked", actor, {"outcomes": results})
    status = evidence.status(session, version.id, camp.server)
    return {"version_id": version.id, "outcomes": results, "backtest_ready": status["backtest_ready"],
            "open": status["open"], "server": camp.server}  # fmt: skip


def register_campaign(session: Session, campaign_name: str, actor: str | None,
                      only: list[int] | None = None) -> dict[str, Any]:  # fmt: skip
    """Register every accepted candidate of a campaign (or ``only`` these) and check its evidence.
    Each candidate is handled in its own savepoint: one refusal never blocks the others."""
    camp = session.scalars(
        select(FactoryCampaign).where(FactoryCampaign.name == campaign_name)
    ).first()
    if camp is None:
        raise RegistrationError(f"unknown campaign {campaign_name!r}")
    if lifecycle.frozen(session, camp.id):
        raise RegistrationError("the campaign is frozen: nothing more is registered")
    _require_market_integrity(session, camp)
    rows = session.scalars(select(FactoryCandidate).where(FactoryCandidate.campaign_id == camp.id,
                                                          FactoryCandidate.status == "accepted")
                           .order_by(FactoryCandidate.id)).all()  # fmt: skip
    out = []
    for cand in rows:
        if only is not None and cand.id not in only:
            continue
        entry: dict[str, Any] = {"candidate": cand.id, "strategy_id": cand.strategy_id}
        try:
            with session.begin_nested():
                version, created = register_candidate(session, cand.id, actor)
                entry.update(version_id=version.id, created=created)
                if lifecycle.state(session, cand.id) == "registered":
                    entry["evidence"] = inherit_evidence(session, version.id, actor)
        except (RegistrationError, lifecycle.LifecycleError) as error:
            entry["refused"] = str(error)
        entry["state"] = lifecycle.state(session, cand.id)
        out.append(entry)
    return {
        "campaign": camp.name,
        "candidates": out,
        "lifecycle": lifecycle.summary(session, camp.id),
    }
